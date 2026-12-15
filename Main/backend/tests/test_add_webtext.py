"""input_webtext/ must accept real page text (#471).

The other tests of this endpoint send an empty body, which 400s before the
session work. That is how a call to a removed method stayed unnoticed.
"""
import json

from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings

from datascraper.unified_context_manager import get_context_manager
from tests.shared_settings import HERMETIC_REQUEST_SETTINGS


@override_settings(
    **HERMETIC_REQUEST_SETTINGS,
    RATELIMIT_ENABLE=False,
    FINGPT_API_KEY="",
    REQUIRE_FINGPT_API_KEY=False,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "add-webtext-tests",
        }
    },
)
class AddWebtextTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_stores_the_text_and_returns_stats_for_the_same_session(self):
        url = "https://example.com/article"
        resp = Client().post(
            "/input_webtext/",
            data=json.dumps({"textContent": "Revenue rose 12%.", "currentUrl": url}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(
            set(body["context_stats"]),
            {"message_count", "token_count", "js_scraping_count"},
        )
        self.assertEqual(body["context_stats"]["js_scraping_count"], 1)
        self.assertEqual(
            get_context_manager().get_scraped_urls(body["session_id"]), [url]
        )
