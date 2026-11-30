"""Agent run budgeting backed by the Django default cache.

In production the default cache is ``django.core.cache.backends.redis.RedisCache``
(see ``django_config/settings_prod.py``), which provides atomic ``incr``/``decr``
shared across every gunicorn worker. That atomicity is what turns the agent
concurrency and daily-run caps (added in the budget task that builds on this
module) into HARD limits rather than best-effort, racy counters.

This module exposes the atomic counter primitive ``_incr`` and the
concurrency / daily-budget context manager ``agent_run_slot`` (with its
``BudgetExceeded`` / ``ConcurrencyExceeded`` exceptions), both layered on the
default cache.

Three independent ceilings are enforced per run, in a fixed order so a
*rejected* run can never burn daily budget:

  1. concurrency  — in-flight runs across the whole community. Stored under
     ``_INFLIGHT_TTL`` and refreshed on every acquire, so the counter never
     expires mid-stream (which would reseed it at 0 and drift the cap); a
     release that is skipped (crash, missed finally) still self-heals within
     the TTL instead of wedging the slot for ~26h.
  2. per-identity — runs for one identity (``ip:<addr>`` today) for the day.
     Checked before the global counter so an over-budget identity never
     touches the shared ceiling.
  3. global daily — total runs community-wide for the current UTC day.
"""
import logging
import math
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from django.core.cache import cache

logger = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    """A daily run ceiling (per-identity or global) was reached.

    ``retry_after`` is the seconds until the counters that rejected the run
    roll over, measured from the same clock read that chose the day's key, so
    a rejection at 23:59:59 can't be told to wait a whole day.

    ``scope`` is ``"global"`` (community-wide ceiling: nothing this caller
    did) or ``"identity"`` (this caller's own daily budget), so the response
    doesn't blame a user for a site-wide cap."""

    def __init__(self, *args, retry_after=None, scope=None):
        super().__init__(*args)
        self.retry_after = retry_after
        self.scope = scope


class ConcurrencyExceeded(Exception):
    """Too many agent runs are in flight at once."""


class AgentsDisabled(BudgetExceeded):
    """Agent runs are switched off: a knob is 0 (kill switch) or malformed.

    Subclasses BudgetExceeded so every existing ``except`` still catches it,
    but views map it to its own response: unlike a daily cap it does not
    reset at midnight, so it must not say so."""


# Prod sets no AGENT_* env (verified 2026-11-29), so these defaults ARE the
# production limits. The global ceiling is the real spend cap: the coarse-gate
# bearer key ships in the public extension bundle, and a rotating proxy pool
# sidesteps the per-identity budget (seen in prod logs, 2026-11). Observed use
# is a handful of runs per week, so 200/day bounds a leaked-key bill with ample
# headroom. Raise per deploy via env for a known event; don't bump these.
#
# Accepted trade-offs (until per-user tokens replace the shared key):
#   * An abuser with the key and a few IPs can exhaust the global ceiling and
#     lock everyone out until 00:00 UTC. A capped outage beats an uncapped bill.
#   * The per-identity budget is per IP, so a group demo behind one NAT (lab
#     Wi-Fi, classroom) shares 30 runs: raise AGENT_DAILY_RUN_BUDGET for it.
#     The Discord Concierge calls over loopback with no client IP, so ALL its
#     users share one bucket too (observed: ~3 agent runs in 9 days, 2026-11).
#     Per-user tokens would give each caller its own identity.
DEFAULT_MAX_CONCURRENCY = 3
DEFAULT_DAILY_RUN_BUDGET = 30
DEFAULT_GLOBAL_DAILY_CEILING = 200


def _env_int(name: str, default: int):
    """Read a non-negative int knob from env.

    Unset or blank -> ``default``. An inline ``# comment`` and one pair of
    surrounding quotes are stripped, since ``--env-file`` passes both through
    verbatim. ``0`` is valid. Anything else malformed logs an ERROR and returns
    ``None``; ``_resolve_limits`` turns that into a fail-closed kill switch."""
    raw = os.getenv(name, "").split("#", 1)[0].strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    if not raw:
        return default
    try:
        value = int(raw)
        if value < 0:
            raise ValueError
        return value
    except ValueError:
        logger.error("%s=%r is not a non-negative integer; agent runs disabled", name, raw)
        return None


def _resolve_limits():
    """(concurrency, per-identity daily, global daily) from env.

    Any knob set to 0 is a kill switch (see ``agents_disabled``). A malformed
    value in ANY knob fails closed through the same switch (global ceiling ->
    0, other knobs keep their defaults): for a spend cap a typo must stop runs
    visibly, never silently keep billing at the default. (Raising at import
    would instead take down every worker, including non-agent endpoints.)"""
    concurrency = _env_int("AGENT_MAX_CONCURRENCY", DEFAULT_MAX_CONCURRENCY)
    per_identity = _env_int("AGENT_DAILY_RUN_BUDGET", DEFAULT_DAILY_RUN_BUDGET)
    global_daily = _env_int("AGENT_GLOBAL_DAILY_CEILING", DEFAULT_GLOBAL_DAILY_CEILING)
    malformed = None in (concurrency, per_identity, global_daily)
    return (
        DEFAULT_MAX_CONCURRENCY if concurrency is None else concurrency,
        DEFAULT_DAILY_RUN_BUDGET if per_identity is None else per_identity,
        0 if malformed else global_daily,
    )


# Read at module level so tests can monkeypatch the module attributes.
AGENT_MAX_CONCURRENCY, AGENT_DAILY_RUN_BUDGET, AGENT_GLOBAL_DAILY_CEILING = _resolve_limits()
logger.info(
    "agent budget limits: concurrency=%s per_identity_daily=%s global_daily=%s",
    AGENT_MAX_CONCURRENCY, AGENT_DAILY_RUN_BUDGET, AGENT_GLOBAL_DAILY_CEILING,
)

_INFLIGHT_KEY = "agent:inflight"
# Comfortably longer than any single agent run / SSE stream. Refreshed on every
# acquire (see agent_run_slot), so under load the in-flight counter never
# expires and reseeds mid-stream; a genuinely skipped release still self-heals
# within this window rather than wedging the slot for ~26h.
_INFLIGHT_TTL = 1800  # seconds (30 min)
_DAILY_TTL = 60 * 60 * 26  # ~26h, so a UTC-day counter outlives its day


def agents_disabled() -> bool:
    """True when any limit is 0: the kill switch, or a malformed knob."""
    return 0 in (AGENT_MAX_CONCURRENCY, AGENT_DAILY_RUN_BUDGET, AGENT_GLOBAL_DAILY_CEILING)


def _utc_date(now=None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")


def seconds_until_utc_reset(now=None) -> int:
    """Seconds from ``now`` (default: current time) to the next 00:00 UTC, min 1.

    Used as Retry-After on a BudgetExceeded rejection so well-behaved clients
    don't retry a daily cap every 30s. (Stock OpenAI SDKs ignore a Retry-After
    over 60s and still retry a 429 up to twice; those few extra hits only bump
    the caller's own identity counter, never the global ceiling.)"""
    if now is None:
        now = datetime.now(timezone.utc)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    # ceil: rounding down could point a client just before the rollover.
    return max(1, math.ceil((midnight - now).total_seconds()))


def _incr(key: str, ttl: int) -> int:
    """Atomically increment the integer counter at ``key`` and return the new value.

    First-touch semantics: ``cache.add`` seeds the counter at ``0`` with a
    ``ttl``-second expiry (and is a no-op if the key already exists), then
    ``cache.incr`` bumps it. Both operations are atomic on RedisCache (prod) and
    on LocMemCache (single-process tests), so concurrent callers never lose a
    tick and the first caller always observes ``1``.

    We deliberately do NOT reset the key to ``1`` on the ``add``/``incr`` path:
    ``add`` guarantees the key exists before ``incr`` runs, and a
    reset-on-ValueError fallback would silently drop concurrent increments,
    defeating the hard-limit guarantee. The narrow ``ValueError`` fallback below
    only re-seeds at ``0`` and re-increments (never ``set(key, 1)``) for the rare
    race where the key is evicted between ``add`` and ``incr`` — so an
    evicted/expired key resumes from a correct floor rather than crashing.
    """
    cache.add(key, 0, ttl)
    try:
        return cache.incr(key)
    except ValueError:
        cache.add(key, 0, ttl)
        return cache.incr(key)


def _safe_decr(key: str):
    """Atomically decrement ``key`` and return the new value, swallowing the
    ``ValueError`` ``cache.decr`` raises when the key has expired/been evicted.

    Returns ``None`` when the key was already gone (nothing to release). Used on
    EVERY release/rollback path so a vanished counter degrades to a clean no-op
    instead of a 500 — e.g. a stream that outlived ``_INFLIGHT_TTL``, or a daily
    counter evicted between increment and rollback."""
    try:
        return cache.decr(key)
    except ValueError:
        return None


@contextmanager
def agent_run_slot(identity: str):
    """Reserve one agent run slot for ``identity`` or raise.

    Order is load-bearing: read-only daily pre-checks first (steady-state
    rejections touch no counter), then concurrency, so a concurrency
    rejection never increments (burns) the daily counters. On any daily
    rejection the in-flight slot taken in step (1) is released before
    raising. The in-flight slot is always released on exit via ``finally``;
    the daily counters are NOT decremented on normal completion (they count
    runs/day, not in-flight work).
    """
    # (0) kill switch — before any counter is touched, so a disabled server
    # reports "disabled" rather than a transient busy or a midnight reset.
    if agents_disabled():
        raise AgentsDisabled("agent runs are disabled by configuration")

    now = datetime.now(timezone.utc)
    date = _utc_date(now)
    global_key = f"agent:runs:{date}"
    identity_key = f"agent:runs:{date}:{identity}"
    retry_after = seconds_until_utc_reset(now)

    def global_full(runs):
        logger.warning("agent_run_slot: global daily ceiling hit (%s, max %s)",
                       runs, AGENT_GLOBAL_DAILY_CEILING)
        return BudgetExceeded(
            f"global daily ceiling reached (max {AGENT_GLOBAL_DAILY_CEILING})",
            retry_after=retry_after, scope="global",
        )

    def identity_over(runs):
        logger.warning("agent_run_slot: daily budget hit for %s (%s, max %s)",
                       identity, runs, AGENT_DAILY_RUN_BUDGET)
        return BudgetExceeded(
            f"daily run budget reached for {identity} (max {AGENT_DAILY_RUN_BUDGET})",
            retry_after=retry_after, scope="identity",
        )

    # (pre) read-only daily checks: the steady-state rejection (a full global
    # ceiling, or an identity already at its budget) touches NO counter, not
    # even the in-flight one, so repeated rejected calls can't crowd real runs
    # into "busy" or blame a user for a full site. The atomic incr checks
    # below still decide races at the exact edge.
    global_now = cache.get(global_key) or 0
    if global_now >= AGENT_GLOBAL_DAILY_CEILING:
        raise global_full(global_now)
    identity_now = cache.get(identity_key) or 0
    if identity_now >= AGENT_DAILY_RUN_BUDGET:
        raise identity_over(identity_now)

    # (1) concurrency — checked before any daily counter is touched. Refresh
    # the key's TTL on every acquire so an active server never lets the
    # in-flight counter expire and reseed at 0 mid-stream (which would drift
    # the concurrency cap).
    inflight = _incr(_INFLIGHT_KEY, _INFLIGHT_TTL)
    cache.touch(_INFLIGHT_KEY, _INFLIGHT_TTL)
    if inflight > AGENT_MAX_CONCURRENCY:
        _safe_decr(_INFLIGHT_KEY)
        logger.warning(
            "agent_run_slot: concurrency limit hit (%s in flight, max %s)",
            inflight, AGENT_MAX_CONCURRENCY,
        )
        raise ConcurrencyExceeded(
            f"{inflight - 1} agent runs already in flight "
            f"(max {AGENT_MAX_CONCURRENCY})"
        )

    # (2) per-identity daily budget — BEFORE the global counter, so an
    # identity hammering past its own budget never touches the shared ceiling
    # (not even a transient incr/decr that could wrongly reject someone else
    # sitting right at the ceiling). Only a request that raced past the
    # read-only pre-check lands here; its tick is left in place (the counter
    # just records that the identity hit its budget).
    identity_runs = _incr(identity_key, _DAILY_TTL)
    if identity_runs > AGENT_DAILY_RUN_BUDGET:
        _safe_decr(_INFLIGHT_KEY)
        raise identity_over(identity_runs)

    # (3) global daily ceiling. Accepted edge race: between the identity incr
    # above and the rollback below, the identity counter reads one high, so a
    # concurrent request from the SAME identity at its own budget edge can be
    # rejected as "identity". Needs both caps at the edge at once; low impact.
    # On reject, roll back this run's global tick
    # (the counter sits AT the ceiling instead of inflating past it), its
    # identity tick (the run never happened, through no fault of the caller)
    # and its in-flight slot.
    global_runs = _incr(global_key, _DAILY_TTL)
    if global_runs > AGENT_GLOBAL_DAILY_CEILING:
        _safe_decr(global_key)
        _safe_decr(identity_key)
        _safe_decr(_INFLIGHT_KEY)
        raise global_full(global_runs)

    try:
        yield
    finally:
        # Release the in-flight slot. _safe_decr is a no-op if the key already
        # expired (a stream that outlived the TTL) — nothing to release then.
        _safe_decr(_INFLIGHT_KEY)
