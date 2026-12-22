"""A self-hosted Granite server (vLLM's OpenAI-compatible API) as an AF model.

The entry exists only when GRANITE_BASE_URL is set, so a deployment that does
not set it neither lists nor accepts the model.
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import pytest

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


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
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
    from agents import Runner, set_tracing_disabled
    from mcp_client.agent import create_fin_agent
    set_tracing_disabled(True)
    url, seen = server

    async def run():
        async with create_fin_agent(model="Granite", allowed_tools=[]) as agent:
            return (await Runner.run(agent, "User: hello")).final_output

    env = {"GRANITE_API_KEY": key, "OPENAI_API_KEY": "must-not-be-sent"}
    with patch.dict(MODELS_CONFIG, self_hosted_models({"GRANITE_BASE_URL": url})), \
            patch.dict("os.environ", env):
        assert asyncio.run(run()) == "42"

    path, auth, body = seen[0]
    assert path == "/v1/chat/completions"
    assert auth == expected
    assert body["model"] == "ibm-granite/granite-4.1-30b"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["temperature"] == 0  # repeatable before/after comparison
