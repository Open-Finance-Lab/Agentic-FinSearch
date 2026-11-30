"""Pins for gpt-6-luna swap decisions: each guards a choice that is easy to undo by accident."""
import asyncio
import re
from pathlib import Path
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
    # a model outside the known reasoning families that still rejects temperature=0.0
    from datascraper import research_engine

    sentinel = object()
    client = _FakeClient(sentinel)
    monkeypatch.setattr(research_engine, "_planner_client", client)

    result = asyncio.run(research_engine._call_planner(
        [{"role": "user", "content": "hi"}], model="new-reasoning-model"))

    assert result is sentinel
    calls = client.completions.calls
    assert len(calls) == 2
    assert calls[0]["temperature"] == 0.0
    assert "temperature" not in calls[1]


class _RecordingCompletions:
    def __init__(self):
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return object()


@pytest.mark.parametrize("model", ["gpt-6-luna", "gpt-5.4-mini", "o3"])
def test_reasoning_models_get_no_temperature_up_front(monkeypatch, model):
    # luna rejects any non-default temperature; sending one costs a 400 and a retry per call
    from datascraper import research_engine

    completions = _RecordingCompletions()
    client = type("C", (), {})()
    client.chat = type("Chat", (), {})()
    client.chat.completions = completions
    monkeypatch.setattr(research_engine, "_planner_client", client)
    msgs = [{"role": "user", "content": "hi"}]

    asyncio.run(research_engine._call_planner(msgs, model=model))
    asyncio.run(research_engine._call_synthesis(msgs, model))
    asyncio.run(research_engine._call_synthesis_streaming(msgs, model))

    assert len(completions.calls) == 3
    assert all("temperature" not in c for c in completions.calls)


def test_non_reasoning_models_keep_their_temperature(monkeypatch):
    from datascraper import research_engine

    completions = _RecordingCompletions()
    client = type("C", (), {})()
    client.chat = type("Chat", (), {})()
    client.chat.completions = completions
    monkeypatch.setattr(research_engine, "_planner_client", client)
    msgs = [{"role": "user", "content": "hi"}]

    asyncio.run(research_engine._call_planner(msgs, model="gpt-4.1"))
    asyncio.run(research_engine._call_synthesis(msgs, "gpt-4.1"))

    assert [c["temperature"] for c in completions.calls] == [0.0, 0.2]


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


_PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
# snake_case identifiers: a tool name with any verb (fetch_quote, list_filings), not
# just the get_/search_ prefixes
_IDENT = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
# snake_case words a site prompt may use that are not tool names
_NON_TOOL_WORDS: set[str] = set()


def _site_prompts():
    # gitignored CLAUDE*.md notes (claude-mem) live beside the prompts; they are not prompts
    files = sorted(p for d in ("sites", "channels") for p in (_PROMPTS / d).glob("*.md")
                   if not p.name.startswith("CLAUDE"))
    assert len(files) >= 4, files
    return files + [_PROMPTS / "default_site.md"]  # same literal-follow risk on no-skill domains


def _named(path):
    return set(_IDENT.findall(path.read_text(encoding="utf-8")))


def test_site_prompts_only_name_real_tools():
    # Luna follows prompts literally: a site prompt that names a tool that is not registered
    # (e.g. the fictional search_filings) makes it call a tool that does not exist
    from planner.skills._catalog import READ_ONLY_DATA_TOOLS

    bad = [f"{p.name}: {tok}"
           for p in _site_prompts()
           for tok in sorted(_named(p))
           if tok not in READ_ONLY_DATA_TOOLS and tok not in _NON_TOOL_WORDS]
    assert bad == []


def test_site_prompts_only_name_tools_every_skill_attaches():
    # The planner attaches a per-skill subset (technical_analysis: TradingView tools and
    # calculate only). A site prompt that names a tool outside that subset makes luna call a
    # tool that is not attached, and openai-agents aborts the run with ModelBehaviorError.
    # Site prompts point at the per-request AVAILABLE TOOLS list instead.
    from planner.skills._catalog import READ_ONLY_DATA_TOOLS
    from planner.skills.registry import SkillRegistry

    attached = [set(s.tools_allowed) for s in SkillRegistry().skills if s.tools_allowed]
    always = set.intersection(*attached)
    bad = [f"{p.name}: {tok}"
           for p in _site_prompts()
           for tok in sorted(_named(p) & set(READ_ONLY_DATA_TOOLS))
           if tok not in always]
    assert bad == []


def test_tool_scope_overrides_tools_named_elsewhere():
    # core.md names tools in its general rules (e.g. get_stock_history); TOOL SCOPE must tell
    # the model not to call one that this request did not attach
    from mcp_client.agent import create_fin_agent

    async def run():
        env = {"OPENAI_API_KEY": "test-key", "GOOGLE_API_KEY": ""}
        with patch.dict("os.environ", env, clear=False), \
                patch("mcp_client.agent.get_global_mcp_manager", return_value=None):
            async with create_fin_agent(model="FinGPT-Light", allowed_tools=["calculate"]) as agent:
                return agent.instructions

    instructions = asyncio.run(run())
    scope = instructions[instructions.index("TOOL SCOPE:"):]
    assert "calculate" in scope
    assert "names a tool that is not in this list, do not call it" in scope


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
