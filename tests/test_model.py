"""
guardrail/model.py behaviour, with a fake Groq client — no network, no key.

Covers the reasoning-model migration: llama-3.3-70b-versatile was retired by
Groq on 2026-08-16, the default is now openai/gpt-oss-120b, and a reasoning
model can return EMPTY content (budget spent on reasoning tokens, or the text
only in a separate `reasoning` field). That must be a typed failure, never a
fallback to raw chain-of-thought.
"""
import types

import pytest

from guardrail import model as model_mod


class _FakeCompletions:
    def __init__(self, message=None, raise_exc=None):
        self._message = message
        self._raise = raise_exc
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        if self._raise is not None:
            raise self._raise
        choice = types.SimpleNamespace(message=self._message)
        return types.SimpleNamespace(choices=[choice])


class _FakeClient:
    def __init__(self, message=None, raise_exc=None):
        self.completions = _FakeCompletions(message, raise_exc)
        self.chat = types.SimpleNamespace(completions=self.completions)


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")


def _install(monkeypatch, client):
    monkeypatch.setattr(model_mod, "_get_client", lambda: client)
    return client


def test_default_model_is_not_the_retired_one():
    assert model_mod.DEFAULT_MODEL == "openai/gpt-oss-120b"
    assert "llama-3.3-70b-versatile" not in model_mod.MODEL_NAME


def test_happy_path_returns_stripped_content(with_key, monkeypatch):
    client = _install(monkeypatch, _FakeClient(types.SimpleNamespace(content="  the answer  ")))
    result = model_mod.call_model("hello")
    assert result.ok is True
    assert result.text == "the answer"


def test_sends_a_completion_token_cap(with_key, monkeypatch):
    """A reasoning model with no cap can burn the whole budget thinking."""
    client = _install(monkeypatch, _FakeClient(types.SimpleNamespace(content="hi")))
    model_mod.call_model("hello")
    assert client.completions.last_kwargs["max_completion_tokens"] == model_mod.MAX_COMPLETION_TOKENS
    assert client.completions.last_kwargs["model"] == model_mod.MODEL_NAME


def test_reasoning_effort_omitted_unless_configured(with_key, monkeypatch):
    client = _install(monkeypatch, _FakeClient(types.SimpleNamespace(content="hi")))
    monkeypatch.setattr(model_mod, "REASONING_EFFORT", "")
    model_mod.call_model("hello")
    assert "reasoning_effort" not in client.completions.last_kwargs

    monkeypatch.setattr(model_mod, "REASONING_EFFORT", "low")
    model_mod.call_model("hello")
    assert client.completions.last_kwargs["reasoning_effort"] == "low"


@pytest.mark.parametrize("message", [
    types.SimpleNamespace(content=None, reasoning="internal chain of thought here"),
    types.SimpleNamespace(content="", reasoning="internal chain of thought here"),
    types.SimpleNamespace(content="   "),
])
def test_empty_content_is_a_failure_and_never_leaks_reasoning(with_key, monkeypatch, message):
    _install(monkeypatch, _FakeClient(message))
    result = model_mod.call_model("hello")
    assert result.ok is False
    assert "no answer content" in result.text
    assert "chain of thought" not in result.text


def test_retired_model_404_names_the_model(with_key, monkeypatch):
    from groq import NotFoundError

    exc = NotFoundError.__new__(NotFoundError)  # build without the SDK's httpx plumbing
    Exception.__init__(exc, "model_not_found")
    _install(monkeypatch, _FakeClient(raise_exc=exc))
    result = model_mod.call_model("hello")
    assert result.ok is False
    assert model_mod.MODEL_NAME in result.text


def test_empty_content_does_not_reach_the_user_as_an_answer(with_key, monkeypatch):
    """End-to-end: an empty reasoning response is ERROR, not a blank SAFE answer."""
    from guardrail import process_prompt

    _install(monkeypatch, _FakeClient(types.SimpleNamespace(content="", reasoning="cot")))
    result = process_prompt("what is the capital of France")
    assert result.decision == "ERROR"
    assert result.answer == ""
