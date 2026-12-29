"""What get_stock_news hands to the model."""
import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from mcp_server import yahoo_finance_server
from mcp_server.handlers import stock_news
from mcp_server.handlers.base import ToolContext

# One item in the shape yfinance 1.8.0 returns (2026-12-29).
ITEM = {
    "id": "5f0c", "content": {
        "id": "5f0c", "contentType": "STORY", "title": "AI App Barred by Apple", "description": "",
        "summary": "The app's maker reached a $1 billion valuation.",
        "pubDate": "2026-12-29T01:26:23Z", "displayTime": "2026-12-29T03:00:00Z",
        "isHosted": True, "previewUrl": None,
        "thumbnail": {"originalUrl": "https://s.yimg.com/a.jpg", "originalWidth": 1200, "originalHeight": 800,
                      "resolutions": [{"url": "https://s.yimg.com/b.jpg", "width": 170, "height": 128, "tag": "170x128"}]},
        "provider": {"displayName": "Bloomberg", "url": "https://www.bloomberg.com/"},
        "canonicalUrl": {"url": "https://www.bloomberg.com/news/a"},
        "clickThroughUrl": {"url": "https://finance.yahoo.com/a.html"},
        "finance": {"premiumFinance": {"isPremiumNews": False}, "stockTickers": [{"symbol": "AAPL"}]},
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
    premium = {**ITEM["content"]["finance"], "premiumFinance": {"isPremiumNews": True}}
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


def test_a_passed_through_item_is_logged(monkeypatch, caplog):
    """Otherwise nobody learns that Yahoo changed its format."""
    _news(monkeypatch, [ITEM, {"id": "1", "content": None}])
    assert "1 of 2 news items" in caplog.text


def test_known_items_log_nothing(monkeypatch, caplog):
    _news(monkeypatch, [ITEM])
    assert caplog.text == ""


def test_stories_come_newest_first(monkeypatch):
    """Yahoo's order is not always by date. What has no date goes last."""
    dates = ["2026-12-28T22:50:00Z", None, "2026-12-29T10:13:00Z", "2026-12-28T21:16:00Z"]
    stories = json.loads(_news(monkeypatch, ["text", *(_item(pubDate=d) for d in dates)]))
    assert [s if s == "text" else s.get("published") for s in stories] == [
        "2026-12-29T10:13:00Z", "2026-12-28T22:50:00Z", "2026-12-28T21:16:00Z", "text", None]


@pytest.mark.parametrize("empty", [[], None])
def test_an_empty_feed_is_not_reported_as_no_news(monkeypatch, caplog, empty):
    """yfinance returns an empty list when Yahoo's feed fails, too."""
    text = _news(monkeypatch, empty)
    assert "AAPL" in text and "feed may be unavailable" in text
    assert "no stories" in caplog.text


def test_the_tool_description_explains_the_premium_mark():
    tools = asyncio.run(yahoo_finance_server.handle_list_tools())
    (news,) = [t for t in tools if t.name == "get_stock_news"]
    assert "premium" in news.description
