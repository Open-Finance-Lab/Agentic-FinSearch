"""What get_stock_news hands to the model."""
import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from mcp_server.handlers import stock_news
from mcp_server.handlers.base import ToolContext

# One yfinance 1.8.0 item, every field as Yahoo sends it (2026-12-29).
ITEM = {
    "id": "5f0c", "content": {
        "id": "5f0c", "contentType": "STORY", "title": "AI App Barred by Apple", "description": "",
        "summary": "The app's maker reached a $1 billion valuation.",
        "pubDate": "2026-12-29T01:26:23Z", "displayTime": "2026-12-29T03:00:00Z",
        "isHosted": True, "bypassModal": False, "previewUrl": None,
        "thumbnail": {"originalUrl": "https://s.yimg.com/a.jpg", "resolutions": [{"url": "https://s.yimg.com/b.jpg"}]},
        "provider": {"displayName": "Bloomberg", "url": "https://www.bloomberg.com/"},
        "canonicalUrl": {"url": "https://www.bloomberg.com/news/a", "site": "finance", "region": "US", "lang": "en-US"},
        "clickThroughUrl": {"url": "https://finance.yahoo.com/a.html", "site": "finance", "region": "US", "lang": "en-US"},
        "metadata": {"editorsPick": False},
        "finance": {"stockTickers": [{"symbol": "AAPL"}],
                    "premiumFinance": {"isPremiumNews": False, "isPremiumFreeNews": False}},
        "storyline": None,
    },
}
SLIM = {
    "title": "AI App Barred by Apple",
    "summary": "The app's maker reached a $1 billion valuation.",
    "published": "2026-12-29T01:26:23Z",
    "publisher": "Bloomberg",
    "tickers": "AAPL",
    "url": "https://finance.yahoo.com/a.html",
}


def _news(monkeypatch, items):
    async def fake_get_ticker(_):
        return SimpleNamespace(news=items)

    monkeypatch.setattr(stock_news, "get_ticker", fake_get_ticker)
    ctx = ToolContext(ticker="AAPL", arguments={"ticker": "AAPL"}, executor=None)
    return asyncio.run(stock_news.GetStockNewsHandler().execute(ctx))[0].text


def _item(**changes):
    item = copy.deepcopy(ITEM)
    item["content"].update(changes)
    return item


def test_a_story_keeps_what_the_model_needs_and_links_to_yahoos_copy(monkeypatch):
    assert json.loads(_news(monkeypatch, [ITEM])) == [SLIM]


@pytest.mark.parametrize("click", [None, {}, {"url": None}])
def test_without_a_yahoo_copy_the_link_is_the_publishers(monkeypatch, click):
    (story,) = json.loads(_news(monkeypatch, [_item(clickThroughUrl=click)]))
    assert story["url"] == "https://www.bloomberg.com/news/a"


def test_videos_and_premium_stories_are_marked(monkeypatch):
    premium = {**ITEM["content"]["finance"], "premiumFinance": {"isPremiumNews": True, "isPremiumFreeNews": False}}
    video, paid = json.loads(_news(monkeypatch, [_item(contentType="VIDEO"), _item(finance=premium)]))
    assert video == {**SLIM, "type": "VIDEO"}
    assert paid == {**SLIM, "premium": True}


def test_an_outside_link_keeps_its_text(monkeypatch):
    """yfinance gives an OUTLINK no summary: its text is in the description."""
    outlink = _item(contentType="OUTLINK", summary=None, description="What the linked page says.")
    (story,) = json.loads(_news(monkeypatch, [outlink]))
    assert story == {**SLIM, "summary": "What the linked page says.", "type": "OUTLINK"}


def test_a_story_lists_every_company_it_is_about(monkeypatch):
    """Many headlines never name the company that was asked about."""
    finance = {"stockTickers": [{"symbol": "DELL"}, {"symbol": "IBM"}]}
    (story,) = json.loads(_news(monkeypatch, [_item(finance=finance)]))
    assert story["tickers"] == "DELL, IBM"


def test_missing_fields_are_left_out(monkeypatch):
    bare = {"id": "1", "content": {"title": "Only a headline", "provider": None, "finance": None}}
    assert json.loads(_news(monkeypatch, [bare])) == [{"title": "Only a headline"}]


@pytest.mark.parametrize("unknown", [
    {"title": "Old yfinance shape", "link": "https://finance.yahoo.com/b.html"},
    {"id": "1", "content": None},
    {"id": "1", "content": {"heading": "Renamed field"}},
    # What yfinance 1.8.0 makes of a renamed headline: the key stays, without a value.
    {"id": "1", "content": {"title": None, "summary": "S", "pubDate": "2026-12-29T01:26:23Z"}},
    {"id": "1", "content": {"title": None, "summary": None, "pubDate": None}},
    {"id": "1", "content": {"title": "T", "finance": {"stockTickers": [{"ticker": "AAPL"}]}}},
    {"id": "1", "content": {"title": "T", "provider": "Bloomberg"}},
    "text",
])
def test_an_item_in_an_unknown_shape_is_passed_through(monkeypatch, unknown):
    """A Yahoo format change must not read as "no news"."""
    assert json.loads(_news(monkeypatch, [ITEM, unknown])) == [SLIM, unknown]


@pytest.mark.parametrize("empty", [[], None])
def test_no_news_is_still_reported_as_such(monkeypatch, empty):
    assert _news(monkeypatch, empty) == "No recent news found for AAPL"
