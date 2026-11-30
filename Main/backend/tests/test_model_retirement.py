from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent.parent
RETIRED = ("gpt-5-mini", "gpt-4o-mini", "gpt-5.4-nano", "o4-mini")


def _sources():
    for d in ("datascraper", "mcp_client", "api"):
        yield from (BACKEND / d).rglob("*.py")
    # sibling deployables, top-level source only (their tests pin old names on purpose)
    for d in (REPO / "Heartbeat", REPO / "Concierge" / "concierge"):
        if d.is_dir():
            yield from d.glob("*.py")


def test_no_retired_model_names_in_source():
    hits = [f"{p.relative_to(REPO)}: {name}"
            for p in _sources()
            for name in RETIRED
            if name in p.read_text(encoding="utf-8")]
    assert hits == []


def test_openai_models_are_responses_capable(monkeypatch):
    from datascraper import openai_search
    from datascraper.models_config import MODELS_CONFIG, UTILITY_MODEL
    monkeypatch.setattr(openai_search, "USE_RESPONSES_API", True)
    names = [c["model_name"] for c in MODELS_CONFIG.values()
             if c["provider"] == "openai"]
    for name in names + [UTILITY_MODEL]:
        assert openai_search.is_responses_api_available(name), name


def test_concierge_default_is_a_configured_model():
    import re
    import pytest
    from datascraper.models_config import MODELS_CONFIG
    cfg = REPO / "Concierge" / "concierge" / "config.py"
    if not cfg.exists():
        pytest.skip("Concierge is not in this checkout")
    m = re.search(r'default_model:\s*str\s*=\s*"([^"]+)"', cfg.read_text())
    assert m and m.group(1) in MODELS_CONFIG
