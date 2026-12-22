"""What get_stock_info and get_stock_analysis hand to the model."""

import asyncio
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from mcp_server.handlers import stock_analysis, stock_info
from mcp_server.handlers.base import ToolContext


def _run(monkeypatch, module, handler, ticker, stock):
    async def fake_get_ticker(_):
        return stock

    monkeypatch.setattr(module, "get_ticker", fake_get_ticker)
    ctx = ToolContext(ticker=ticker, arguments={"ticker": ticker}, executor=None)
    return json.loads(asyncio.run(handler.execute(ctx))[0].text)


@pytest.mark.parametrize("ticker", ["GC=F", "EURUSD=X", "BTC-USD"])
def test_price_is_returned_when_yahoo_has_no_current_price(monkeypatch, ticker):
    """Yahoo gives currentPrice for stocks only; without another price the model
    reports the previous close as today's price."""
    stock = SimpleNamespace(info={
        "symbol": ticker, "regularMarketPrice": 3611.3, "regularMarketPreviousClose": 3635.9})
    out = _run(monkeypatch, stock_info, stock_info.GetStockInfoHandler(), ticker, stock)
    assert out["regularMarketPrice"] == 3611.3


def _ratings(n):
    days = pd.date_range("2012-01-01", periods=n, freq="5D", name="GradeDate")
    return pd.DataFrame({
        "Firm": [f"Firm {i}" for i in range(n)], "ToGrade": "Buy", "FromGrade": "Hold", "Action": "up",
        "priceTargetAction": "Raises", "currentPriceTarget": 650.0, "priorPriceTarget": 630.0}, index=days)


def _analysis(monkeypatch, ratings):
    stock = SimpleNamespace(
        recommendations=pd.DataFrame({"period": ["0m"], "buy": [41]}),
        recommendations_summary=pd.DataFrame({"period": ["0m"], "buy": [41]}),
        upgrades_downgrades=ratings, analyst_price_targets={"mean": 634.1})
    return _run(monkeypatch, stock_analysis, stock_analysis.GetStockAnalysisHandler(), "MSFT", stock)


def test_analysis_keeps_only_the_newest_rating_changes(monkeypatch):
    out = _analysis(monkeypatch, _ratings(956))
    changes = out["upgrades_downgrades"]
    assert changes["total_on_record"] == 956
    assert len(changes["newest_first"]) == 100
    assert changes["newest_first"][0]["Firm"] == "Firm 955"
    assert changes["newest_first"][0]["GradeDate"].startswith("2025-")
    assert changes["newest_first"][-1]["Firm"] == "Firm 856"
    assert out["analyst_price_targets"] == {"mean": 634.1}
    assert len(json.dumps(out, indent=2)) < 40_000


@pytest.mark.parametrize("ratings", [None, pd.DataFrame()])
def test_analysis_without_rating_changes(monkeypatch, ratings):
    assert _analysis(monkeypatch, ratings)["upgrades_downgrades"] == {}
