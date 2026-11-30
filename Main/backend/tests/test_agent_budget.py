"""Tests for api.agent_budget — Redis-backed agent run budgeting (P0 Root C.2).

These run against Django's cache via @override_settings, swapping in
LocMemCache. fakeredis is NOT a dependency of this project, so we use
LocMemCache, whose incr/decr are lock-guarded (atomic within the process).
That faithfully exercises the contextmanager's ORDERING and SELF-HEALING
semantics — concurrency-before-daily, decrement-on-reject, release-on-exit,
and the add+incr (never set-to-1) counter discipline. The identical
cache.add / cache.incr / cache.decr calls are atomic server-side on
RedisCache in production, where true multi-worker atomicity is provided by
Redis.
"""
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from api import agent_budget


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "agent-budget-tests",
        }
    }
)
class AgentBudgetTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_exception_types(self):
        self.assertTrue(issubclass(agent_budget.BudgetExceeded, Exception))
        self.assertTrue(issubclass(agent_budget.ConcurrencyExceeded, Exception))

    def test_incr_self_heals_after_eviction(self):
        self.assertEqual(agent_budget._incr("agent:probe", 300), 1)
        self.assertEqual(agent_budget._incr("agent:probe", 300), 2)
        # Simulate a MAX_ENTRIES / TTL eviction of a live counter.
        cache.delete("agent:probe")
        # Re-adds at 0 then incrs (never set-to-1); resumes cleanly.
        self.assertEqual(agent_budget._incr("agent:probe", 300), 1)

    def test_concurrency_reject_does_not_burn_daily_and_releases_inflight(self):
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=1,
            AGENT_DAILY_RUN_BUDGET=100,
            AGENT_GLOBAL_DAILY_CEILING=2000,
        ):
            ident = "ip:1.2.3.4"
            with agent_budget.agent_run_slot(ident):
                date = agent_budget._utc_date()
                gkey = f"agent:runs:{date}"
                ikey = f"agent:runs:{date}:{ident}"
                self.assertEqual(cache.get("agent:inflight"), 1)
                self.assertEqual(cache.get(gkey), 1)
                self.assertEqual(cache.get(ikey), 1)
                # A second concurrent run is rejected on concurrency FIRST.
                with self.assertRaises(agent_budget.ConcurrencyExceeded):
                    with agent_budget.agent_run_slot(ident):
                        pass
                # The rejected run did NOT touch the daily counters...
                self.assertEqual(cache.get(gkey), 1)
                self.assertEqual(cache.get(ikey), 1)
                # ...and decremented inflight back to the slot we still hold.
                self.assertEqual(cache.get("agent:inflight"), 1)
            # Slot released on normal exit.
            self.assertEqual(cache.get("agent:inflight"), 0)

    def test_per_identity_budget_exceeded_releases_inflight(self):
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=2,
            AGENT_GLOBAL_DAILY_CEILING=2000,
        ):
            ident = "ip:5.6.7.8"
            for _ in range(2):
                with agent_budget.agent_run_slot(ident):
                    pass
            date = agent_budget._utc_date()
            ikey = f"agent:runs:{date}:{ident}"
            self.assertEqual(cache.get(ikey), 2)
            self.assertEqual(cache.get("agent:inflight"), 0)
            with self.assertRaises(agent_budget.BudgetExceeded):
                with agent_budget.agent_run_slot(ident):
                    pass
            # Inflight slot released even though the daily run was rejected.
            self.assertEqual(cache.get("agent:inflight"), 0)
            # Steady-state rejection is read-only: the counter is not bumped
            # (and never reset).
            self.assertEqual(cache.get(ikey), 2)

    def test_global_reject_rolls_back_identity_tick(self):
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=100,
            AGENT_GLOBAL_DAILY_CEILING=2,
        ):
            for ident in ("ip:1.1.1.1", "ip:2.2.2.2"):
                with agent_budget.agent_run_slot(ident):
                    pass
            date = agent_budget._utc_date()
            gkey = f"agent:runs:{date}"
            self.assertEqual(cache.get(gkey), 2)
            fresh = "ip:9.9.9.9"
            fresh_key = f"agent:runs:{date}:{fresh}"
            with self.assertRaises(agent_budget.BudgetExceeded):
                with agent_budget.agent_run_slot(fresh):
                    pass
            # A full ceiling is caught by the read-only pre-check: no counter
            # (identity, global or in-flight) is touched.
            self.assertIsNone(cache.get(fresh_key))
            self.assertEqual(cache.get(gkey), 2)
            self.assertEqual(cache.get("agent:inflight"), 0)

    def test_release_on_exit_and_never_reset_to_one(self):
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=100,
            AGENT_GLOBAL_DAILY_CEILING=2000,
        ):
            ident = "ip:4.4.4.4"
            date = agent_budget._utc_date()
            gkey = f"agent:runs:{date}"
            ikey = f"agent:runs:{date}:{ident}"
            # Pre-seed accumulated usage a healthy counter already carries.
            cache.set(gkey, 50, 60 * 60 * 26)
            cache.set(ikey, 7, 60 * 60 * 26)
            with agent_budget.agent_run_slot(ident):
                # Existing counters INCREMENT; they are never reset to 1.
                self.assertEqual(cache.get(gkey), 51)
                self.assertEqual(cache.get(ikey), 8)
                self.assertEqual(cache.get("agent:inflight"), 1)
            self.assertEqual(cache.get("agent:inflight"), 0)
            # A second run keeps accumulating.
            with agent_budget.agent_run_slot(ident):
                self.assertEqual(cache.get(gkey), 52)
                self.assertEqual(cache.get(ikey), 9)
            self.assertEqual(cache.get("agent:inflight"), 0)

    # ------------------------------------------------------------------ #
    # bug_006: a bare cache.decr on an evicted key raises ValueError,
    # which would surface as a 500 on the rejection path instead of the
    # intended 429/503. Every decr must be guarded.
    # ------------------------------------------------------------------ #
    def test_safe_decr_swallows_missing_key(self):
        # Must not raise even though the key was never set.
        try:
            result = agent_budget._safe_decr("agent:never-set")
        except ValueError:
            self.fail("_safe_decr must not raise ValueError on a missing key")
        self.assertIsNone(result)

    def test_safe_decr_returns_new_value_for_live_key(self):
        cache.set("agent:live", 3, 300)
        self.assertEqual(agent_budget._safe_decr("agent:live"), 2)

    def test_release_on_evicted_inflight_key_does_not_raise(self):
        # bug_006 at the REAL call site (not just the helper): a stream that
        # outlives _INFLIGHT_TTL leaves the finally release decrementing a
        # vanished key. It must be a clean no-op, not a ValueError escaping
        # agent_run_slot (which would surface as a 500 instead of a normal exit).
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=100,
            AGENT_GLOBAL_DAILY_CEILING=2000,
        ):
            with agent_budget.agent_run_slot("ip:6.6.6.6"):
                # Simulate the in-flight key expiring / being evicted mid-stream.
                cache.delete("agent:inflight")
            # Exiting the with-block without an exception escaping the finally
            # IS the assertion; a bare cache.decr here would raise ValueError.
            self.assertIsNone(cache.get("agent:inflight"))

    # ------------------------------------------------------------------ #
    # bug_001: a per-identity daily-budget rejection used to leave the
    # GLOBAL counter incremented, so one identity (capped at its own
    # daily budget) could burn the community-wide ceiling via rejected
    # attempts -> community DoS. A rejected run must roll back the global
    # tick it took in step (2); the identity counter still reflects the
    # attempt (it is the offending identity's own budget).
    # ------------------------------------------------------------------ #
    def test_per_identity_reject_rolls_back_global_not_identity(self):
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=1,
            AGENT_GLOBAL_DAILY_CEILING=2000,
        ):
            ident = "ip:7.7.7.7"
            with agent_budget.agent_run_slot(ident):  # admits run #1
                pass
            date = agent_budget._utc_date()
            gkey = f"agent:runs:{date}"
            ikey = f"agent:runs:{date}:{ident}"
            self.assertEqual(cache.get(gkey), 1)
            self.assertEqual(cache.get(ikey), 1)
            # Run #2 exceeds the per-identity budget (1) -> rejected.
            with self.assertRaises(agent_budget.BudgetExceeded):
                with agent_budget.agent_run_slot(ident):
                    pass
            # A rejected run must not burn the shared ceiling, and the
            # steady-state rejection (read-only pre-check) touches nothing.
            self.assertEqual(cache.get(gkey), 1)
            self.assertEqual(cache.get(ikey), 1)
            self.assertEqual(cache.get("agent:inflight"), 0)

    def test_rejected_identity_runs_do_not_advance_global_ceiling(self):
        # Security regression guard: many rejected attempts from ONE identity
        # must not consume the global ceiling and starve other identities.
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=1,
            AGENT_GLOBAL_DAILY_CEILING=5,
        ):
            ident = "ip:8.8.8.8"
            with agent_budget.agent_run_slot(ident):  # 1 admitted
                pass
            date = agent_budget._utc_date()
            gkey = f"agent:runs:{date}"
            for _ in range(20):
                with self.assertRaises(agent_budget.BudgetExceeded):
                    with agent_budget.agent_run_slot(ident):
                        pass
            # Global stays at the single admitted run -> headroom preserved.
            self.assertEqual(cache.get(gkey), 1)

    def test_over_budget_identity_never_touches_global_counter(self):
        # The identity check runs first, so an over-budget caller can't even
        # transiently bump the global counter past the ceiling and get a
        # legitimate run at the edge rejected.
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=1,
            AGENT_GLOBAL_DAILY_CEILING=5,
        ):
            ident = "ip:6.6.6.6"
            with agent_budget.agent_run_slot(ident):
                pass
            with mock.patch.object(agent_budget, "_incr",
                                   wraps=agent_budget._incr) as m_incr:
                with self.assertRaises(agent_budget.BudgetExceeded):
                    with agent_budget.agent_run_slot(ident):
                        pass
            touched = [c.args[0] for c in m_incr.call_args_list]
            self.assertNotIn(f"agent:runs:{agent_budget._utc_date()}", touched)
            # The read-only pre-check catches it before the in-flight slot.
            self.assertNotIn(agent_budget._INFLIGHT_KEY, touched)

    def test_identity_racing_past_precheck_never_touches_global(self):
        # Edge race: the pre-check passes but the atomic identity incr goes
        # over. The global counter must still be untouched.
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=1,
            AGENT_GLOBAL_DAILY_CEILING=5,
        ):
            ident = "ip:5.5.5.5"
            date = agent_budget._utc_date()
            ikey = f"agent:runs:{date}:{ident}"
            real_get = cache.get
            # Simulate a concurrent request: pre-check reads 0, but the
            # counter is already at the budget when we increment.
            cache.set(ikey, 1, 60)
            with mock.patch.object(agent_budget.cache, "get",
                                   side_effect=lambda k, *a, **kw: 0 if k == ikey else real_get(k, *a, **kw)):
                with self.assertRaises(agent_budget.BudgetExceeded) as ctx:
                    with agent_budget.agent_run_slot(ident):
                        pass
            self.assertEqual(ctx.exception.scope, "identity")
            self.assertIsNone(cache.get(f"agent:runs:{date}"))
            self.assertEqual(cache.get(agent_budget._INFLIGHT_KEY), 0)

    def test_global_ceiling_reject_rolls_back_global_tick(self):
        # A run rejected AT the global ceiling must also roll its own tick
        # back, so the counter sits exactly at the ceiling rather than
        # inflating past it on every rejected attempt.
        with mock.patch.multiple(
            agent_budget,
            AGENT_MAX_CONCURRENCY=3,
            AGENT_DAILY_RUN_BUDGET=100,
            AGENT_GLOBAL_DAILY_CEILING=1,
        ):
            with agent_budget.agent_run_slot("ip:1.1.1.1"):  # global -> 1 (== ceiling)
                pass
            date = agent_budget._utc_date()
            gkey = f"agent:runs:{date}"
            self.assertEqual(cache.get(gkey), 1)
            with self.assertRaises(agent_budget.BudgetExceeded):
                with agent_budget.agent_run_slot("ip:2.2.2.2"):
                    pass
            self.assertEqual(cache.get(gkey), 1)

    # ------------------------------------------------------------------ #
    # bug_003: a 300s in-flight TTL that is never refreshed lets a long
    # SSE stream outlive the key; the next acquire reseeds the counter at
    # 0 and the concurrency cap silently drifts. The TTL must be well
    # above a single request AND refreshed on every acquire.
    # ------------------------------------------------------------------ #
    def test_inflight_ttl_is_well_above_a_single_request(self):
        self.assertGreater(agent_budget._INFLIGHT_TTL, 300)

    def test_inflight_ttl_refreshed_on_acquire(self):
        with mock.patch.object(
            agent_budget.cache, "touch", wraps=agent_budget.cache.touch
        ) as m_touch:
            with mock.patch.multiple(
                agent_budget,
                AGENT_MAX_CONCURRENCY=3,
                AGENT_DAILY_RUN_BUDGET=100,
                AGENT_GLOBAL_DAILY_CEILING=2000,
            ):
                with agent_budget.agent_run_slot("ip:3.3.3.3"):
                    pass
        m_touch.assert_any_call(agent_budget._INFLIGHT_KEY, agent_budget._INFLIGHT_TTL)


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "agent-budget-defaults-tests",
        }
    }
)
class AgentBudgetDefaultsTests(SimpleTestCase):
    """The shipped defaults ARE the prod limits (prod sets no AGENT_* env).

    The extension bakes the coarse-gate bearer key into its public bundle, so
    anyone who installs it holds the key, and a rotating proxy pool sidesteps
    the per-identity budget. The global daily ceiling is therefore the real
    spend cap; keep it near observed use, not 1000x above it. Raise it per
    deploy via env (e.g. a demo day), never by bumping the default.
    """

    def test_global_daily_ceiling_default_is_conservative(self):
        self.assertLessEqual(agent_budget.DEFAULT_GLOBAL_DAILY_CEILING, 200)

    def test_per_identity_budget_default_is_below_global(self):
        self.assertLess(agent_budget.DEFAULT_DAILY_RUN_BUDGET,
                        agent_budget.DEFAULT_GLOBAL_DAILY_CEILING)

    # _env_int is tested directly rather than via importlib.reload: a reload
    # would mint new BudgetExceeded/ConcurrencyExceeded classes that views'
    # `except` clauses (bound at import) would no longer catch.
    def test_env_int_unset_or_blank_uses_default(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(agent_budget._env_int("AGENT_X", 7), 7)
        with mock.patch.dict("os.environ", {"AGENT_X": "  "}):
            self.assertEqual(agent_budget._env_int("AGENT_X", 7), 7)

    def test_env_int_reads_valid_value_including_zero_kill_switch(self):
        with mock.patch.dict("os.environ", {"AGENT_X": "500"}):
            self.assertEqual(agent_budget._env_int("AGENT_X", 7), 500)
        with mock.patch.dict("os.environ", {"AGENT_X": "0"}):
            self.assertEqual(agent_budget._env_int("AGENT_X", 7), 0)

    def test_env_int_strips_inline_comment_and_quotes(self):
        # --env-file passes comments and quotes through verbatim.
        for raw, want in (("0  # kill", 0), ('"500"', 500), ("'500'", 500)):
            with self.subTest(raw=raw), \
                    mock.patch.dict("os.environ", {"AGENT_X": raw}):
                self.assertEqual(agent_budget._env_int("AGENT_X", 7), want)

    def test_env_int_malformed_returns_none_with_error_log(self):
        for bad in ("200/day", "-5", "off", "0.", '"3x"'):
            with self.subTest(bad=bad), \
                    mock.patch.dict("os.environ", {"AGENT_X": bad}), \
                    self.assertLogs("api.agent_budget", level="ERROR"):
                self.assertIsNone(agent_budget._env_int("AGENT_X", 7))

    def test_resolve_limits_defaults_when_env_unset(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(agent_budget._resolve_limits(), (
                agent_budget.DEFAULT_MAX_CONCURRENCY,
                agent_budget.DEFAULT_DAILY_RUN_BUDGET,
                agent_budget.DEFAULT_GLOBAL_DAILY_CEILING,
            ))

    def test_resolve_limits_malformed_knob_fails_closed_via_global_ceiling(self):
        # A typo in ANY knob (concurrency included) zeroes the global ceiling,
        # which trips the kill switch: agent_run_slot raises AgentsDisabled
        # (503 agents_disabled), never a transient 503 "busy".
        for name in ("AGENT_MAX_CONCURRENCY", "AGENT_DAILY_RUN_BUDGET",
                     "AGENT_GLOBAL_DAILY_CEILING"):
            with self.subTest(name=name), \
                    mock.patch.dict("os.environ", {name: "3x"}, clear=True), \
                    self.assertLogs("api.agent_budget", level="ERROR"):
                self.assertEqual(agent_budget._resolve_limits(), (
                    agent_budget.DEFAULT_MAX_CONCURRENCY,
                    agent_budget.DEFAULT_DAILY_RUN_BUDGET,
                    0,
                ))

    def test_env_example_matches_code_defaults(self):
        # The commented knobs in .env.production.example must not drift from
        # the code: an operator uncommenting a stale "default" would silently
        # change the cap.
        import re
        from pathlib import Path
        example = Path(__file__).resolve().parents[1] / ".env.production.example"
        if not example.exists():
            self.skipTest(".env.production.example not present")
        found = dict(re.findall(r"^#\s*(AGENT_[A-Z_]+)=(\d+)\s*$",
                                example.read_text(), re.M))
        self.assertEqual(found, {
            "AGENT_MAX_CONCURRENCY": str(agent_budget.DEFAULT_MAX_CONCURRENCY),
            "AGENT_DAILY_RUN_BUDGET": str(agent_budget.DEFAULT_DAILY_RUN_BUDGET),
            "AGENT_GLOBAL_DAILY_CEILING": str(agent_budget.DEFAULT_GLOBAL_DAILY_CEILING),
        })

    def test_budget_rejection_retry_after_uses_the_slot_clock(self):
        # The rejection carries Retry-After from the same clock read that
        # picked the day's counter key, so a cap hit at 23:59:30 says 30s
        # even if the response is built after midnight.
        from datetime import datetime, timezone
        fixed = datetime(2026, 11, 29, 23, 59, 30, tzinfo=timezone.utc)
        cache.clear()
        with mock.patch.object(agent_budget, "datetime") as m_dt, \
                mock.patch.multiple(agent_budget, AGENT_MAX_CONCURRENCY=3,
                                    AGENT_DAILY_RUN_BUDGET=100,
                                    AGENT_GLOBAL_DAILY_CEILING=1):
            m_dt.now.return_value = fixed
            with agent_budget.agent_run_slot("ip:9.9.9.9"):
                pass
            with self.assertRaises(agent_budget.BudgetExceeded) as ctx:
                with agent_budget.agent_run_slot("ip:9.9.9.9"):
                    pass
        cache.clear()
        self.assertEqual(ctx.exception.retry_after, 30)
        self.assertEqual(ctx.exception.scope, "global")

    def test_identity_budget_rejection_has_identity_scope(self):
        cache.clear()
        with mock.patch.multiple(agent_budget, AGENT_MAX_CONCURRENCY=3,
                                 AGENT_DAILY_RUN_BUDGET=1,
                                 AGENT_GLOBAL_DAILY_CEILING=100):
            with agent_budget.agent_run_slot("ip:8.8.8.8"):
                pass
            with self.assertRaises(agent_budget.BudgetExceeded) as ctx:
                with agent_budget.agent_run_slot("ip:8.8.8.8"):
                    pass
        cache.clear()
        self.assertEqual(ctx.exception.scope, "identity")

    def test_any_zero_knob_disables_without_touching_counters(self):
        for name in ("AGENT_MAX_CONCURRENCY", "AGENT_DAILY_RUN_BUDGET",
                     "AGENT_GLOBAL_DAILY_CEILING"):
            cache.clear()
            with self.subTest(name=name), mock.patch.object(agent_budget, name, 0):
                with self.assertRaises(agent_budget.AgentsDisabled):
                    with agent_budget.agent_run_slot("ip:9.9.9.9"):
                        pass
                self.assertIsNone(cache.get(agent_budget._INFLIGHT_KEY))
                self.assertIsNone(cache.get(f"agent:runs:{agent_budget._utc_date()}"))
        cache.clear()

    def test_seconds_until_utc_reset_rounds_up(self):
        from datetime import datetime, timezone
        now = datetime(2026, 11, 29, 23, 59, 30, 600000, tzinfo=timezone.utc)
        self.assertEqual(agent_budget.seconds_until_utc_reset(now), 30)

    def test_seconds_until_utc_reset_points_at_next_midnight(self):
        from datetime import datetime, timezone
        fixed = datetime(2026, 11, 29, 23, 59, 30, tzinfo=timezone.utc)
        with mock.patch.object(agent_budget, "datetime") as m_dt:
            m_dt.now.return_value = fixed
            self.assertEqual(agent_budget.seconds_until_utc_reset(), 30)
