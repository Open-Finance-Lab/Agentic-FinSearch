"""Pins for gpt-6-luna swap decisions: each guards a choice that is easy to undo by accident."""
import asyncio
from unittest.mock import patch

import pytest


def test_light_model_is_not_user_only():
    # USER_ONLY_MODELS move the system prompt into the user message; FinGPT-Light must keep
    # a real system prompt
    from datascraper.models_config import MODELS_CONFIG
    from mcp_client.agent import USER_ONLY_MODELS

    assert MODELS_CONFIG["FinGPT-Light"]["model_name"] not in USER_ONLY_MODELS


def test_light_agent_carries_its_own_instructions():
    from mcp_client.agent import create_fin_agent

    async def run():
        env = {"OPENAI_API_KEY": "test-key", "GOOGLE_API_KEY": ""}
        with patch.dict("os.environ", env, clear=False), \
                patch("mcp_client.agent.get_global_mcp_manager", return_value=None):
            async with create_fin_agent(model="FinGPT-Light", allowed_tools=[]) as agent:
                assert agent.instructions
                assert not getattr(agent, "_foundation_instructions", "")

    asyncio.run(run())


class _FakeCompletions:
    def __init__(self, sentinel):
        self.calls = []
        self._sentinel = sentinel

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            raise RuntimeError("Unsupported value: 'temperature' does not support 0.0 with this model")
        return self._sentinel


class _FakeClient:
    def __init__(self, sentinel):
        self.chat = type("Chat", (), {})()
        self.completions = _FakeCompletions(sentinel)
        self.chat.completions = self.completions


def test_planner_retries_without_temperature(monkeypatch):
    from datascraper import research_engine

    sentinel = object()
    client = _FakeClient(sentinel)
    monkeypatch.setattr(research_engine, "_planner_client", client)

    result = asyncio.run(research_engine._call_planner([{"role": "user", "content": "hi"}]))

    assert result is sentinel
    calls = client.completions.calls
    assert len(calls) == 2
    assert calls[0]["temperature"] == 0.0
    assert "temperature" not in calls[1]


def test_planner_does_not_retry_unrelated_errors(monkeypatch):
    from datascraper import research_engine

    class Boom:
        calls = 0

        async def create(self, **kwargs):
            Boom.calls += 1
            raise RuntimeError("connection reset")

    client = type("C", (), {})()
    client.chat = type("Chat", (), {})()
    client.chat.completions = Boom()
    monkeypatch.setattr(research_engine, "_planner_client", client)

    with pytest.raises(RuntimeError):
        asyncio.run(research_engine._call_planner([{"role": "user", "content": "hi"}]))
    assert Boom.calls == 1


def test_site_skills_only_name_real_tools():
    # Luna follows prompts literally: a site skill that names a tool that is not registered
    # (e.g. the fictional search_filings) makes it call a tool that does not exist
    import re
    from pathlib import Path

    from planner.skills._catalog import READ_ONLY_DATA_TOOLS

    prompts = Path(__file__).resolve().parent.parent / "prompts"
    sites = sorted((prompts / "sites").glob("*.md"))
    assert sites
    sites.append(prompts / "default_site.md")  # same literal-follow risk on every no-skill domain
    pattern = re.compile(r"\b(?:get|search|analyze|lookup|validate|query)_[a-z0-9_]+\b")
    bad = [f"{p.name}: {tok}"
           for p in sites
           for tok in sorted(set(pattern.findall(p.read_text(encoding="utf-8"))))
           if tok not in READ_ONLY_DATA_TOOLS]
    assert bad == []


def test_default_site_does_not_gate_tools_on_opt_in():
    # gpt-5.4-nano and gpt-4o-mini ignored the old "only use MCP tools after the user opts in"
    # rule; luna obeys it and asks "Would you like me to use the finance tools?" on every
    # no-skill domain. Pin the softened rule: page first, then tools without asking.
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / "prompts" / "default_site.md").read_text(
        encoding="utf-8")
    assert "OPT-IN" not in text.upper()
    assert "agrees after being informed" not in text
    assert "Do not ask the user for permission" in text


def _msg_item(*parts):
    from types import SimpleNamespace as NS
    return NS(type="message", content=[NS(type=t, text=x) for t, x in parts])


def test_fallback_text_skips_reasoning_item():
    from types import SimpleNamespace as NS
    from datascraper.openai_search import _extract_response_text

    resp = NS(output_text="", output=[
        NS(type="reasoning", content=None),
        _msg_item(("output_text", "hello "), ("refusal", None), ("output_text", "world")),
    ])
    assert _extract_response_text(resp) == "hello world"


def test_fallback_text_reasoning_only_is_empty():
    from types import SimpleNamespace as NS
    from datascraper.openai_search import _extract_response_text

    resp = NS(output_text="", output=[NS(type="reasoning", content=None)])
    assert _extract_response_text(resp) == ""
