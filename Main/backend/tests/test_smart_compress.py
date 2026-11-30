"""_smart_compress: utility model, probe-decided request shape, and the
empty / cut-off reply guards (a reasoning model can spend the whole token cap
on reasoning and return "" with finish_reason="length" and no exception)."""
from types import SimpleNamespace

import pytest

from datascraper import url_tools

TEXT = "x" * 100
URL = "https://example.com"


class _FakeCompletions:
    def __init__(self, content, finish_reason):
        self._content = content
        self._finish_reason = finish_reason
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason=self._finish_reason,
            message=SimpleNamespace(content=self._content),
        )])


@pytest.fixture
def fake_client(monkeypatch):
    def _install(content, finish_reason):
        completions = _FakeCompletions(content, finish_reason)
        monkeypatch.setattr(
            url_tools, "client",
            SimpleNamespace(chat=SimpleNamespace(completions=completions)),
        )
        return completions
    return _install


def test_compression_uses_utility_model(fake_client):
    from datascraper.models_config import UTILITY_MODEL
    completions = fake_client("ok", "stop")

    result = url_tools._smart_compress(TEXT, URL)

    assert result == "ok"
    assert len(completions.calls) == 1
    kw = completions.calls[0]
    assert kw["model"] == UTILITY_MODEL
    # Probe P2 decisions: luna rejects max_tokens and any non-default
    # temperature; compression keeps the model's default reasoning effort.
    # "none" dropped most of a dense 10-K's numbers (url_tools comment).
    assert kw["max_completion_tokens"] == 6000
    assert "max_tokens" not in kw
    assert "temperature" not in kw
    assert "reasoning_effort" not in kw


def test_empty_reply_falls_back_to_truncation(fake_client):
    fake_client("", "length")

    result = url_tools._smart_compress(TEXT, URL)

    assert result.startswith(TEXT)
    assert "[Compression failed" in result


def test_none_reply_falls_back_to_truncation(fake_client):
    fake_client(None, "stop")

    result = url_tools._smart_compress(TEXT, URL)

    assert result.startswith(TEXT)
    assert "[Compression failed" in result


def test_cut_off_reply_is_kept_and_marked(fake_client):
    fake_client("partial summary", "length")

    result = url_tools._smart_compress(TEXT, URL)

    assert result.startswith("partial summary")
    assert "[Compression cut at token cap]" in result
