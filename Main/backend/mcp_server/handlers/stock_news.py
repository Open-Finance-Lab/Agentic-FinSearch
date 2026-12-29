"""Handler for get_stock_news tool."""

import json
import logging
from typing import List

import mcp.types as types

from mcp_server.handlers.base import ToolHandler, ToolContext
from mcp_server.handlers.stock_info import get_ticker
from mcp_server.executor import run_in_executor


logger = logging.getLogger(__name__)


def _slim(item):
    """The fields of one news item the model needs. Yahoo sends about 2,000 characters
    per story, mostly thumbnails and ids. An item in an unknown shape is returned
    unchanged, so a format change does not read as "no news"."""
    try:
        content = item["content"]
        # yfinance keeps the key and sets None when Yahoo sends no headline.
        if not content["title"]:
            return item
        finance = content.get("finance") or {}
        story = {
            "title": content["title"],
            # A link to an outside page (OUTLINK) has only a description.
            "summary": content.get("summary") or content.get("description"),
            "published": content.get("pubDate"),
            "publisher": (content.get("provider") or {}).get("displayName"),
            # Many headlines never name the company that was asked about.
            "tickers": ", ".join(t["symbol"] for t in finance.get("stockTickers") or []),
            # Yahoo's own copy first: many publishers' sites refuse automated readers.
            "url": (content.get("clickThroughUrl") or {}).get("url")
                   or (content.get("canonicalUrl") or {}).get("url"),
        }
        if content.get("contentType") not in (None, "STORY"):
            story["type"] = content["contentType"]
        if (finance.get("premiumFinance") or {}).get("isPremiumNews"):
            story["premium"] = True
    except (AttributeError, KeyError, TypeError):
        return item
    return {field: value for field, value in story.items() if value}


def _published(story):
    return str(story.get("published") or "") if isinstance(story, dict) else ""


class GetStockNewsHandler(ToolHandler):
    """Handler for get_stock_news tool."""

    async def execute(self, ctx: ToolContext) -> List[types.TextContent]:
        """Execute get_stock_news tool.

        Args:
            ctx: Tool execution context

        Returns:
            List containing news articles as JSON
        """
        stock = await get_ticker(ctx.ticker)
        news = await run_in_executor(lambda: stock.news)

        # yfinance returns an empty list when Yahoo's feed fails, too.
        if not news:
            logger.warning(f"Yahoo returned no stories for {ctx.ticker}")
            return [types.TextContent(
                type="text",
                text=f"Yahoo Finance returned no stories for {ctx.ticker}. "
                     "There may be no recent news, or the feed may be unavailable."
            )]

        stories = [_slim(item) for item in news]
        unknown = sum(story is item for story, item in zip(stories, news))
        if unknown:
            logger.warning(f"{unknown} of {len(news)} news items for {ctx.ticker} have an unknown shape")

        # Yahoo's own order is not always by date.
        stories.sort(key=_published, reverse=True)
        return [types.TextContent(type="text", text=json.dumps(stories, indent=2))]
