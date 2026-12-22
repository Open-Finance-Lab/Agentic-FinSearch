"""A self-hosted Granite server (vLLM's OpenAI-compatible API) as an AF model.

The entry exists only when GRANITE_BASE_URL is set, so a deployment that does
not set it neither lists nor accepts the model.
"""
import asyncio
import json
import threading
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

import pytest

import datascraper.datascraper as ds
from datascraper.models_config import MODELS_CONFIG, self_hosted_models


def test_no_entry_without_a_server_address():
    assert self_hosted_models({}) == {}
    assert self_hosted_models({"GRANITE_BASE_URL": "  "}) == {}


def test_entry_points_at_the_configured_server():
    entry = self_hosted_models({"GRANITE_BASE_URL": " https://pod.example/v1 "})["Granite"]
    assert entry["base_url"] == "https://pod.example/v1"
    assert entry["model_name"] == "ibm-granite/granite-4.1-30b"
    assert entry["provider"] == "self_hosted"
    # traces are uploaded to a third party; prompts to our own server stay there
    assert entry["tracing"] is False


def test_model_name_can_be_overridden():
    # the fine-tuned model is served under its own name
    env = {"GRANITE_BASE_URL": "https://pod.example/v1", "GRANITE_MODEL_NAME": "granite-af"}
    assert self_hosted_models(env)["Granite"]["model_name"] == "granite-af"


def test_entry_has_every_field_the_other_agent_models_have():
    entry = self_hosted_models({"GRANITE_BASE_URL": "https://pod.example/v1"})["Granite"]
    assert set(MODELS_CONFIG["FinGPT-Light"]) <= set(entry)


# Everything the OpenAI SDK reads from the environment and puts in a header.
OPENAI_ACCOUNT_ENV = {
    "OPENAI_API_KEY": "must-not-be-sent",
    "OPENAI_ORG_ID": "must-not-be-sent",
    "OPENAI_PROJECT_ID": "must-not-be-sent",
    "OPENAI_CUSTOM_HEADERS": "X-Gateway: must-not-be-sent\nAuthorization: must-not-be-sent",
}


def assert_no_openai_account_details(headers):
    assert "must-not-be-sent" not in headers.values()


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, dict(self.headers), body))
            reply = json.dumps({
                "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "42"}}],
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/v1", seen
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.parametrize("key,expected", [("secret", "Bearer secret"), ("", "Bearer EMPTY")])
def test_agent_run_reaches_the_server(server, key, expected):
    from agents import RunConfig, Runner
    from mcp_client.agent import create_fin_agent
    url, seen = server

    async def run():
        async with create_fin_agent(model="Granite", allowed_tools=[]) as agent:
            run_config = RunConfig(tracing_disabled=True)
            return (await Runner.run(agent, "User: hello", run_config=run_config)).final_output

    env = {"GRANITE_API_KEY": key, **OPENAI_ACCOUNT_ENV}
    with patch.dict(MODELS_CONFIG, self_hosted_models({"GRANITE_BASE_URL": url})), \
            patch.dict("os.environ", env):
        assert asyncio.run(run()) == "42"

    path, headers, body = seen[0]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == expected
    assert_no_openai_account_details(headers)
    assert body["model"] == "ibm-granite/granite-4.1-30b"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["temperature"] == 0  # repeatable before/after comparison


@pytest.fixture
def granite():
    """The Granite entry, at an address nothing listens on."""
    entry = self_hosted_models({"GRANITE_BASE_URL": "http://127.0.0.1:9/v1"})
    with patch.dict(MODELS_CONFIG, entry):
        yield


@pytest.mark.parametrize("key,expected", [("secret", "Bearer secret"), ("", "Bearer EMPTY")])
def test_direct_response_reaches_the_server(server, key, expected):
    """create_response is what a failed agent run falls back to."""
    url, seen = server
    with patch.dict(MODELS_CONFIG, self_hosted_models({"GRANITE_BASE_URL": url})), \
            patch.dict("os.environ", {"GRANITE_API_KEY": key, **OPENAI_ACCOUNT_ENV}):
        assert ds.create_response("hello", [], "Granite") == "42"

    path, headers, body = seen[0]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == expected
    assert_no_openai_account_details(headers)
    assert body["temperature"] == 0


def test_failed_agent_run_falls_back_to_the_same_server(server):
    url, seen = server
    with patch.dict(MODELS_CONFIG, self_hosted_models({"GRANITE_BASE_URL": url})), \
            patch.object(ds, "_create_agent_response_async", side_effect=RuntimeError("tool call rejected")):
        assert ds.create_agent_response("hello", [], "Granite") == ("42", [])
    assert len(seen) == 1


# Research mode runs on OpenAI's web search. Granite cannot, so it answers with
# its own agent; swapping in an OpenAI model would send the prompt to OpenAI.
# The question is numerical, so the MCP-first path would run without the reroute.
QUESTION = "What is the current price of AAPL?"


@pytest.fixture
def no_openai_research(granite):
    with patch.object(ds, "_prepare_advanced_search_inputs", side_effect=AssertionError("reached OpenAI research")), \
            patch.object(ds, "_try_mcp_for_numerical_query", side_effect=AssertionError("reached MCP-first")):
        yield


def test_research_mode_stays_on_the_agent(no_openai_research):
    tool_source = [{"type": "tool", "tool_name": "get_stock_info"}]
    with patch.object(ds, "create_agent_response", return_value=("answer", tool_source)) as agent:
        # tool calls are not web sources, so none are reported
        assert ds.create_advanced_response(QUESTION, [], "Granite") == ("answer", [])
    assert agent.call_args.kwargs["model"] == "Granite"


@pytest.mark.parametrize("entry_point", ["create_advanced_response", "create_advanced_response_streaming"])
def test_streamed_research_mode_stays_on_the_agent(no_openai_research, entry_point):
    state = {"final_output": ""}

    async def agent_stream():
        yield "ans"
        yield "wer"
        state["final_output"] = "answer"

    async def collect(stream):
        return [item async for item in stream]

    with patch.object(ds, "create_agent_response_stream", return_value=(agent_stream(), state)) as agent:
        if entry_point == "create_advanced_response":
            stream = ds.create_advanced_response(QUESTION, [], "Granite", stream=True)
        else:
            stream, returned = ds.create_advanced_response_streaming(QUESTION, [], "Granite")
        assert asyncio.run(collect(stream)) == [("ans", []), ("wer", [])]
    assert agent.call_args.kwargs["model"] == "Granite"
    if entry_point == "create_advanced_response_streaming":
        assert returned == {"final_output": "answer", "used_urls": [], "used_sources": []}


@pytest.mark.parametrize("model,env_tracing,disabled", [
    ("Granite", None, True),
    ("Granite", "true", True),  # traces go to OpenAI, so the override must not apply
    ("FinGPT", None, True),
    ("FinGPT", "true", False),
    ("FinGPT-Light", None, False),
    ("FinGPT-Light", "false", True),
])
@pytest.mark.parametrize("path", ["sync", "stream", "stream_single"])
def test_tracing_is_set_per_run(granite, monkeypatch, path, model, env_tracing, disabled):
    """A process-wide switch would let a concurrent request turn tracing back on."""
    if env_tracing is None:
        monkeypatch.delenv("AGENT_TRACING", raising=False)
    else:
        monkeypatch.setenv("AGENT_TRACING", env_tracing)
    monkeypatch.setenv("AGENT_STREAMING", "true" if path == "stream" else "false")
    run_configs = []
    result = MagicMock(final_output="ok", raw_responses=[])

    async def no_events():
        return
        yield

    result.stream_events = no_events

    @asynccontextmanager
    async def fake_agent(**kwargs):
        yield MagicMock(_foundation_instructions="", instructions="")

    async def fake_run(agent, prompt, **kwargs):
        run_configs.append(kwargs.get("run_config"))
        return result

    def fake_run_streamed(agent, prompt, **kwargs):
        run_configs.append(kwargs.get("run_config"))
        return result

    async def run():
        if path == "sync":
            await ds._create_agent_response_async("hi", [], model)
        else:
            stream, _state = ds.create_agent_response_stream("hi", [], model)
            async for _chunk in stream:
                pass

    with patch("mcp_client.agent.create_fin_agent", fake_agent), \
            patch.object(ds, "create_fin_agent", fake_agent), \
            patch("agents.Runner.run", fake_run), \
            patch("agents.Runner.run_streamed", fake_run_streamed), \
            patch("agents.set_tracing_disabled") as global_switch:
        asyncio.run(run())

    assert [c and c.tracing_disabled for c in run_configs] == [disabled]
    global_switch.assert_not_called()
