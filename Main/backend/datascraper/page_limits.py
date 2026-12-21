"""How much of a fetched page reaches the model.

Both limits are counted in characters and read from the environment once, at
import. The defaults suit a hosted model billed per token. A self-hosted model
with a large context can raise them so pages arrive whole: compression keeps
the prose of a page but drops most of a table (see tests/test_page_limits.py).

Set PAGE_CONTENT_MAX_CHARS at least as high as PAGE_COMPRESS_MIN_CHARS, or
pages between the two are cut without being compressed.
"""
import logging
import os

logger = logging.getLogger(__name__)

DEFAULT_COMPRESS_MIN_CHARS = 4000
DEFAULT_CONTENT_MAX_CHARS = 10000


def _env_chars(name: str, default: int) -> int:
    """Read a positive character count from env, falling back to ``default``.

    Unset or blank -> ``default``. An inline ``# comment`` and one pair of
    surrounding quotes are stripped, since ``--env-file`` passes both through
    verbatim. Anything else that is not a positive integer logs an ERROR and
    returns ``default``: this module is imported by api.views, so raising here
    would take down every endpoint over a typo in one tuning knob."""
    raw = os.getenv(name, "").split("#", 1)[0].strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value <= 0:
        logger.error("%s=%r is not a positive integer; using %d", name, raw, default)
        return default
    return value


# A fetched page longer than this is rewritten by the utility model.
COMPRESS_MIN_CHARS = _env_chars("PAGE_COMPRESS_MIN_CHARS", DEFAULT_COMPRESS_MIN_CHARS)

# Page text that reaches the model (a scrape_url result, or page text kept in a
# conversation's context) is cut at this length.
CONTENT_MAX_CHARS = _env_chars("PAGE_CONTENT_MAX_CHARS", DEFAULT_CONTENT_MAX_CHARS)
