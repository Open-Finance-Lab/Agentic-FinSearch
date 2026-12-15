"""input_webtext/ must accept real page text (#471).

The other tests of this endpoint send an empty body, which 400s before the
session work. That is how a call to a removed method stayed unnoticed.
"""
import json

from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings

from datascraper.session_key import CONV_ID_KEY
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

    def _post(self, client, url="https://example.com/article", **extra):
        resp = client.post(
            "/input_webtext/",
            data=json.dumps(
                {"textContent": "Revenue rose 12%.", "currentUrl": url, **extra}
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def test_stores_the_text_and_returns_its_stats(self):
        url = "https://example.com/article"
        client = Client()
        body = self._post(client, url)
        self.assertEqual(body["status"], "success")
        self.assertEqual(
            set(body["context_stats"]),
            {"message_count", "token_count", "js_scraping_count"},
        )
        self.assertEqual(body["context_stats"]["js_scraping_count"], 1)
        self.assertEqual(
            get_context_manager().get_scraped_urls(client.session[CONV_ID_KEY]), [url]
        )

    def test_returned_session_id_leads_back_to_the_same_conversation(self):
        # The extension stores the returned id and sends it on its next request.
        # Returning the server's "root:sub" key would be prefixed again there.
        client = Client()
        first = self._post(client, session_id="tab-1")
        self.assertEqual(first["session_id"], "tab-1")
        second = self._post(
            client, "https://example.com/two", session_id=first["session_id"]
        )
        self.assertEqual(second["context_stats"]["js_scraping_count"], 2)

    def test_no_session_id_is_returned_when_none_was_sent(self):
        # The cookie alone names this conversation; any id sent back would
        # select a different one.
        client = Client()
        self.assertIsNone(self._post(client)["session_id"])
        second = self._post(client, "https://example.com/two")
        self.assertEqual(second["context_stats"]["js_scraping_count"], 2)
