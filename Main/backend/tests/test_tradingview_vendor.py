"""tradingview-screener is vendored because upstream deleted it from PyPI (2026-12).

While it was a PyPI requirement, every lockfile update failed to resolve, so Dependabot
could not deliver any backend security fix. The name can also be re-registered by anyone,
so it must not come back as a requirement.
"""

import tomllib
from pathlib import Path

import pytest

from mcp_server.tradingview import scanner_api

BACKEND = Path(__file__).resolve().parent.parent


def test_screener_is_the_vendored_copy():
    assert scanner_api.Query.__module__.startswith("mcp_server.tradingview._vendor.")
    assert scanner_api.col.__module__.startswith("mcp_server.tradingview._vendor.")


def test_pypi_package_is_not_a_dependency():
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((BACKEND / "uv.lock").read_text(encoding="utf-8"))
    required = project["project"]["dependencies"]
    assert not [d for d in required if d.lower().replace("_", "-").startswith("tradingview-screener")]
    assert "tradingview-screener" not in {p["name"] for p in lock["package"]}


@pytest.mark.parametrize("list_type,order", [("gainers", "desc"), ("losers", "asc")])
def test_top_movers_request_and_parsing(monkeypatch, list_type, order):
    sent = {}

    class Response:
        ok = True

        @staticmethod
        def json():
            row = {"s": "NASDAQ:ACME", "d": ["ACME", "Acme Inc", 10.0, 2.5, 1000]}
            return {"totalCount": 1, "data": [row]}

    def fake_post(url, json, **kwargs):
        sent.update(url=url, json=json, timeout=kwargs.get("timeout"))
        return Response()

    monkeypatch.setattr("requests.post", fake_post)
    result = scanner_api.get_top_movers("nasdaq", list_type, limit=3, timeframe="1h")

    assert sent["url"] == "https://scanner.tradingview.com/america/scan"
    assert sent["timeout"] == 20
    body = sent["json"]
    assert body["columns"] == ["name", "description", "close|60", "change|60", "volume|60"]
    assert body["filter"] == [
        {"left": "exchange", "operation": "equal", "right": "NASDAQ"},
        {"left": "change|60", "operation": "nempty", "right": None},
    ]
    assert body["sort"] == {"sortBy": "change|60", "sortOrder": order, "nullsFirst": False}
    assert body["range"] == [0, 3]
    assert result == [{
        "symbol": "ACME", "name": "Acme Inc", "close": 10.0,
        "change_percent": 2.5, "volume": 1000,
    }]
