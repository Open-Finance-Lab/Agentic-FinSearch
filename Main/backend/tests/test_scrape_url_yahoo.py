"""When scrape_url tells the model to report a failed API call."""
import asyncio
import json

import pytest

from datascraper import url_tools


def _scrape(monkeypatch, url):
    page = json.dumps({"url": url, "content": "Page text", "method": "requests", "length": 9})
    monkeypatch.setattr(url_tools, "_scrape_url_impl", lambda _: page)
    return json.loads(asyncio.run(url_tools.scrape_url.on_invoke_tool(None, json.dumps({"url": url}))))


@pytest.mark.parametrize("path", [
    "markets/stocks/articles/apple-stock-344-china-hits-125039131.html",
    "markets/article/stocks-slip-204555033.html",
    "news/apple-stock-344-125039131.html",
    "video/apple-outlook-130150263.html",
])
def test_a_yahoo_story_is_not_a_failed_api_call(monkeypatch, path):
    """get_stock_news links here, and no API returns a story's full text."""
    result = _scrape(monkeypatch, f"https://finance.yahoo.com/{path}")
    assert result["content"] == "Page text"
    assert "fallback_scrape" not in result


@pytest.mark.parametrize("path", [
    "", "quote/AAPL/", "quote/AAPL/news/", "quote/AAPL/key-statistics/", "news/", "markets/stocks/",
])
def test_other_yahoo_pages_still_ask_for_the_disclosure(monkeypatch, path):
    result = _scrape(monkeypatch, f"https://finance.yahoo.com/{path}")
    assert "you MUST disclose" in result["content"]
    assert result["fallback_scrape"] is True


def test_the_tool_description_sends_the_model_here_for_a_story():
    assert "news story" in url_tools.scrape_url.description
