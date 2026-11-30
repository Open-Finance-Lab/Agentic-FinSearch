"""Retired OpenAI model names must not survive in live source.

Module scope is stdlib-only on purpose: Heartbeat/tests and Concierge/tests load
this file by path, because backend CI runs only on Main/backend/** changes and a
Heartbeat- or Concierge-only PR would otherwise never meet the scan.
"""
import importlib.util
import os
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent.parent
RETIRED = ("gpt-5-mini", "gpt-4o-mini", "gpt-5.4-nano", "o4-mini")


_SKIP_DIRS = {"tests", ".venv", "venv", "site-packages", "__pycache__",
              "staticfiles", "node_modules"}


def _walk(root, suffix):
    # prune during the walk so .venv's site-packages is never visited
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for name in filenames:
            # gitignored CLAUDE*.md notes (claude-mem) record this very work and
            # name retired models; they are not source
            if name.endswith(suffix) and not name.startswith("CLAUDE"):
                yield Path(dirpath) / name


def _env_examples(d):
    yield from d.glob("*.env*.example")
    yield from d.glob(".env*.example")


def sibling_sources(name):
    """Top-level source and env examples of a sibling deployable ("Heartbeat"
    or "Concierge"); their tests pin old names on purpose."""
    root = REPO / name
    code = root / "concierge" if name == "Concierge" else root
    if not root.is_dir():
        return []
    return sorted(set(code.glob("*.py")) | set(_env_examples(root)))


def _sources():
    # all backend source (tests pin old names on purpose), prompts and env examples
    yield from _walk(BACKEND, ".py")
    yield from _walk(BACKEND / "prompts", ".md")
    yield from _env_examples(BACKEND)
    for name in ("Heartbeat", "Concierge"):
        yield from sibling_sources(name)


def retired_hits(files):
    return [f"{p.relative_to(REPO)}: {name}"
            for p in files
            for name in RETIRED
            if name in p.read_text(encoding="utf-8", errors="replace")]


def models_config():
    """MODELS_CONFIG loaded by path: models_config.py has no imports, and
    importing the datascraper package would pull in the backend's deps."""
    spec = importlib.util.spec_from_file_location(
        "_models_config_by_path", BACKEND / "datascraper" / "models_config.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MODELS_CONFIG


def concierge_default_model():
    """Concierge's default model name, or None when Concierge is absent."""
    cfg = REPO / "Concierge" / "concierge" / "config.py"
    if not cfg.exists():
        return None
    m = re.search(r'default_model:\s*str\s*=\s*"([^"]+)"', cfg.read_text(encoding="utf-8"))
    return m.group(1) if m else ""


def test_no_retired_model_names_in_source():
    files = sorted(set(_sources()))
    # a path bug must not make the scan vacuous
    assert len(files) > 50, len(files)
    assert any(p.suffix == ".md" for p in files)
    assert any(p.name.endswith(".example") for p in files)
    assert not any(".venv" in p.parts or p.name.startswith("CLAUDE") for p in files)
    assert retired_hits(files) == []


def test_openai_models_are_responses_capable(monkeypatch):
    from datascraper import openai_search
    from datascraper.models_config import MODELS_CONFIG, UTILITY_MODEL
    monkeypatch.setattr(openai_search, "USE_RESPONSES_API", True)
    names = [c["model_name"] for c in MODELS_CONFIG.values()
             if c["provider"] == "openai"]
    for name in names + [UTILITY_MODEL]:
        assert openai_search.is_responses_api_available(name), name


def test_concierge_default_is_a_configured_model():
    import pytest
    default = concierge_default_model()
    if default is None:
        pytest.skip("Concierge is not in this checkout")
    assert default in models_config()
