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
