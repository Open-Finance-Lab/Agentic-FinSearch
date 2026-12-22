"""sec-edgar-mcp 1.0.8 was written for edgartools 5; mcp_server.sec_edgar_server
bridges the two edgartools 6 API changes that break its tools."""

import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from edgar.company_reports import CurrentReport
from edgar.financials import Financials
from sec_edgar_mcp.tools import filings
from sec_edgar_mcp.tools.filings import FilingsTools

from mcp_server.sec_edgar_server import apply_edgartools_compat

CONFIG_PATH = Path(__file__).resolve().parent.parent / "mcp_server_config.json"


@pytest.fixture(autouse=True)
def compat():
    apply_edgartools_compat()


def _eightk(period):
    report = CurrentReport.__new__(CurrentReport)
    report._filing = SimpleNamespace(header=SimpleNamespace(period_of_report=period))
    return report


def test_cashflow_statement_reaches_the_renamed_method(monkeypatch):
    monkeypatch.setattr(Financials, "cash_flow_statement", lambda self: "cash flow")
    assert Financials.__new__(Financials).cashflow_statement() == "cash flow"


def test_edgartools_still_sees_a_date():
    # edgartools formats this value itself (str(report)), so it must stay a date.
    report = _eightk("2026-11-05")
    report._filing.company, report._filing.form = "Apple Inc.", "8-K"
    assert report.date_of_report == date(2026, 11, 5)
    assert str(report) == "Apple Inc. 8-K November 05, 2026"


def test_date_strings_still_parse():
    parsed = filings.datetime.strptime("November 05, 2026", "%B %d, %Y")
    assert parsed == datetime(2026, 11, 5)


def test_analyze_8k_succeeds(monkeypatch):
    report = _eightk("2026-11-05")
    monkeypatch.setattr(CurrentReport, "items", ["Item 8.01"])
    monkeypatch.setattr(CurrentReport, "has_item", lambda self, code: code == "8.01", raising=False)
    monkeypatch.setattr(CurrentReport, "has_press_release", False)
    filing = SimpleNamespace(accession_number="0001-26-000001", obj=lambda: report)
    company = SimpleNamespace(get_filings=lambda form: [filing])
    tools = FilingsTools.__new__(FilingsTools)
    tools.client = SimpleNamespace(get_company=lambda identifier: company)

    result = tools.analyze_8k("AAPL", "0001-26-000001")

    assert result["success"] is True, result
    assert result["analysis"]["date_of_report"] == "2026-11-05T00:00:00"
    assert list(result["analysis"]["events"]) == ["8.01"]


def test_shipped_config_launches_the_compat_server():
    servers = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["sec-edgar"]["args"] == ["-m", "mcp_server.sec_edgar_server"]
