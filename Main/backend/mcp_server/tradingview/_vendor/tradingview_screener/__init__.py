"""Vendored subset of tradingview-screener 3.2.2 (MIT, see LICENSE).

Upstream deleted both the PyPI project and its GitHub repo in 2026-12. That made every
`uv lock` fail, and left the name open for anyone to re-register, so do not switch back to
the PyPI package.

Copied from tradingview_screener-3.2.2-py3-none-any.whl, sha256
e2e46332c1c4102ea2eb986538b0e3a901731804b5084be091c9af317fb2d9f6. The only edits: imports
between these modules are relative, and the unused screeners.py and util.py are left out.
"""

from .column import Column, col
from .query import And, Or, Query

__all__ = ["And", "Column", "Or", "Query", "col"]
