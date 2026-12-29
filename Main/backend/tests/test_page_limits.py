"""How much page text reaches the model is a setting, not a fixed number.

Two limits stand between a fetched page and the model: pages longer than
PAGE_COMPRESS_MIN_CHARS are rewritten by the utility model, and the result is
cut at PAGE_CONTENT_MAX_CHARS. The defaults (4,000 and 10,000) suit a hosted
model billed per token. On Yahoo Finance the first one costs data: a price
history page kept 35 of its 2,037 numbers (probe of 2026-12-21). A self-hosted
model with a large context can take such pages whole.
"""
import importlib
import json
from types import SimpleNamespace
from unittest import mock

import pytest
from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings

from datascraper import page_limits, url_tools
from datascraper.session_key import CONV_ID_KEY
from datascraper.unified_context_manager import get_context_manager
from tests.shared_settings import HERMETIC_REQUEST_SETTINGS

SENTENCE = "Revenue rose 12 percent. "  # 25 characters


def _article(sentences):
    """The text of a page with this many sentences, as the scraper extracts it."""
    return (SENTENCE * sentences).strip()


@pytest.fixture
def scrape(monkeypatch):
    """Run the real scrape on a canned page; report what was compressed.

    The limits start at their defaults whatever backend/.env sets (settings.py
    loads it before this module is imported); a test may raise them after."""
    monkeypatch.setattr(page_limits, "COMPRESS_MIN_CHARS", page_limits.DEFAULT_COMPRESS_MIN_CHARS)
    monkeypatch.setattr(page_limits, "CONTENT_MAX_CHARS", page_limits.DEFAULT_CONTENT_MAX_CHARS)
    compressed = []

    def _compress(text, url):
        compressed.append(text)
        return "SUMMARY"

    def _run(sentences):
        html = f"<html><body><article>{SENTENCE * sentences}</article></body></html>"
        monkeypatch.setattr(url_tools.ssrf_guard, "validate_fetch_url", lambda url: url)
        monkeypatch.setattr(
            url_tools.ssrf_guard, "safe_get",
            lambda url, **kw: SimpleNamespace(text=html, url=url, raise_for_status=lambda: None),
        )
        monkeypatch.setattr(url_tools, "_smart_compress", _compress)
        result = json.loads(url_tools._scrape_url_impl("https://example.com/page"))
        return result["content"], compressed

    return _run


def test_by_default_a_page_over_4000_characters_is_compressed(scrape):
    content, compressed = scrape(sentences=180)  # 4,499 characters
    assert content == "SUMMARY"
    assert compressed == [_article(180)]


def test_by_default_a_page_of_4000_characters_or_less_arrives_whole(scrape):
    content, compressed = scrape(sentences=160)  # 3,999 characters
    assert content == _article(160)
    assert compressed == []


def test_a_raised_threshold_lets_a_long_page_arrive_whole(scrape, monkeypatch):
    monkeypatch.setattr(page_limits, "COMPRESS_MIN_CHARS", 40000)
    content, compressed = scrape(sentences=360)  # 8,999 characters
    assert content == _article(360)
    assert compressed == []


def test_a_page_over_the_raised_threshold_is_still_compressed(scrape, monkeypatch):
    monkeypatch.setattr(page_limits, "COMPRESS_MIN_CHARS", 5000)
    content, compressed = scrape(sentences=360)  # 8,999 characters
    assert content == "SUMMARY"
    assert compressed == [_article(360)]


def test_an_uncompressed_page_over_the_cap_is_cut_there(scrape, monkeypatch):
    monkeypatch.setattr(page_limits, "COMPRESS_MIN_CHARS", 40000)
    monkeypatch.setattr(page_limits, "CONTENT_MAX_CHARS", 5000)
    content, compressed = scrape(sentences=360)  # 8,999 characters
    assert content == _article(360)[:5000] + "... (truncated)"
    assert compressed == []


@pytest.fixture
def reloaded_limits(monkeypatch):
    """Re-read the environment, and put the module back afterwards."""
    yield lambda: importlib.reload(page_limits)
    monkeypatch.undo()
    importlib.reload(page_limits)


def test_both_limits_are_read_from_the_environment(monkeypatch, reloaded_limits):
    monkeypatch.setenv("PAGE_COMPRESS_MIN_CHARS", "40000")
    monkeypatch.setenv("PAGE_CONTENT_MAX_CHARS", "50000")
    limits = reloaded_limits()
    assert limits.COMPRESS_MIN_CHARS == 40000
    assert limits.CONTENT_MAX_CHARS == 50000


def test_unset_limits_are_4000_and_10000(monkeypatch, reloaded_limits):
    monkeypatch.delenv("PAGE_COMPRESS_MIN_CHARS", raising=False)
    monkeypatch.delenv("PAGE_CONTENT_MAX_CHARS", raising=False)
    limits = reloaded_limits()
    assert limits.COMPRESS_MIN_CHARS == 4000
    assert limits.CONTENT_MAX_CHARS == 10000


@pytest.mark.parametrize("raw, expected", [
    ("40000  # self-hosted", 40000),
    ('"40000"', 40000),
    ("'40000'", 40000),
    ("", 4000),
    ("   ", 4000),
    ("40,000", 4000),
    ("forty", 4000),
    ("0", 4000),
    ("-1", 4000),
])
def test_a_malformed_limit_falls_back_instead_of_failing_import(
    monkeypatch, reloaded_limits, raw, expected
):
    monkeypatch.setenv("PAGE_COMPRESS_MIN_CHARS", raw)
    assert reloaded_limits().COMPRESS_MIN_CHARS == expected


@override_settings(
    **HERMETIC_REQUEST_SETTINGS,
    RATELIMIT_ENABLE=False,
    FINGPT_API_KEY="",
    REQUIRE_FINGPT_API_KEY=False,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "page-limit-tests",
        }
    },
)
class StoredPageLengthTests(SimpleTestCase):
    """What input_webtext/ keeps of a 15,000-character page."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        # Start from the default cap whatever backend/.env sets.
        pin = mock.patch.object(
            page_limits, "CONTENT_MAX_CHARS", page_limits.DEFAULT_CONTENT_MAX_CHARS
        )
        pin.start()
        self.addCleanup(pin.stop)

    def _stored(self, text):
        client = Client()
        resp = client.post(
            "/input_webtext/",
            data=json.dumps({"textContent": text, "currentUrl": "https://example.com/a"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        context = get_context_manager().get_full_context(client.session[CONV_ID_KEY])
        (item,) = context["fetched_context"]["js_scraping"]
        return item["content"]

    def test_by_default_the_page_is_cut_at_10000_characters(self):
        stored = self._stored(_article(600))  # 14,999 characters
        self.assertEqual(stored, _article(600)[:10000] + "... (truncated)")

    def test_a_raised_cap_keeps_the_whole_page(self):
        with mock.patch.object(page_limits, "CONTENT_MAX_CHARS", 40000):
            stored = self._stored(_article(600))
        self.assertEqual(stored, _article(600))

    def test_a_page_over_the_raised_cap_is_cut_there(self):
        with mock.patch.object(page_limits, "CONTENT_MAX_CHARS", 12000):
            stored = self._stored(_article(600))
        self.assertEqual(stored, _article(600)[:12000] + "... (truncated)")
