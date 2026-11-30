"""Retired OpenAI model names must not come back in Concierge, and its default
model must be one the backend serves.

The scan and its RETIRED list live in Main/backend/tests/test_model_retirement.py
(stdlib-only at module scope). Backend CI runs only on Main/backend/** changes,
so this suite loads that file by path to cover Concierge-only PRs.
"""
import importlib.util
from pathlib import Path

import pytest

SCAN = (Path(__file__).resolve().parents[2]
        / "Main" / "backend" / "tests" / "test_model_retirement.py")

pytestmark = pytest.mark.skipif(not SCAN.exists(),
                                reason="Main/backend is not in this checkout")


@pytest.fixture(scope="module")
def scan():
    spec = importlib.util.spec_from_file_location("_backend_retirement", SCAN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_concierge_names_no_retired_model(scan):
    files = scan.sibling_sources("Concierge")
    # a path bug must not make the scan vacuous
    assert "config.py" in [p.name for p in files]
    assert any(p.name.endswith(".example") for p in files)
    assert scan.retired_hits(files) == []


def test_default_model_is_a_configured_model(scan):
    assert scan.concierge_default_model() in scan.models_config()
