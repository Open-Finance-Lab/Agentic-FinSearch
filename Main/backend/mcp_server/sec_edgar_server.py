"""Launch sec-edgar-mcp on edgartools 6.

sec-edgar-mcp 1.0.8 was written for edgartools 5, but edgartools 5 depends on orjson,
which has unpatched memory-safety and key-confusion bugs (GHSA-x24x-6cph-g679,
GHSA-8w9h-qcf8-jg86). edgartools 6 changed two APIs that sec-edgar-mcp calls. Without
this bridge get_financials loses its cash flow statement and analyze_8k always fails.

Delete this module, and point mcp_server_config.json back at sec_edgar_mcp.server, once
sec-edgar-mcp supports edgartools 6 itself.
"""

from datetime import date, datetime

from edgar.financials import Financials
from sec_edgar_mcp.tools import filings


def _cashflow_statement(self, *args, **kwargs):
    return self.cash_flow_statement(*args, **kwargs)


class _DateTolerantDatetime(datetime):
    @classmethod
    def strptime(cls, value, fmt):
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        return datetime.strptime(value, fmt)


def apply_edgartools_compat() -> None:
    # Renamed to cash_flow_statement in edgartools 6.
    Financials.cashflow_statement = _cashflow_statement
    # date_of_report is a date in edgartools 6, but analyze_8k still parses it as a
    # string. Adapt the caller: edgartools relies on the date itself.
    filings.datetime = _DateTolerantDatetime


if __name__ == "__main__":
    apply_edgartools_compat()

    from sec_edgar_mcp.server import main

    main()
