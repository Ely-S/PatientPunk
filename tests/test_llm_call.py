"""llm_call is the one src/ call site that talks to cached_completion; unlike
every variable_extraction call site, it built its response from response_text()
without check_response() first. A thinking-only/empty 200-OK reply would
therefore return "" instead of raising -- and cached_completion caches any
string a call_fn returns, so that "" would be replayed forever.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from patientpunk._utils import LLMResponseError  # noqa: E402 -- loads .env with override=True first

# utilities/__init__.py validates LLM_PROVIDER at import time; pin it so this
# module can be collected regardless of the .env's provider setting (patientpunk's
# own dotenv load above runs with override=True, so this must come after it).
os.environ["LLM_PROVIDER"] = "anthropic"

from utilities import llm_call


class _FakeStream:
    def __init__(self, message):
        self._message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._message


def _client(message):
    stream = lambda **_: _FakeStream(message)
    return SimpleNamespace(messages=SimpleNamespace(stream=stream))


def _msg(*blocks, stop_reason="end_turn"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


@pytest.fixture(autouse=True)
def _cache_root(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path))
    from patientpunk import llm_cache
    llm_cache.set_cache_enabled(None)
    yield
    llm_cache.set_cache_enabled(None)


def test_thinking_only_reply_raises_instead_of_returning_empty():
    thinking = SimpleNamespace(type="thinking", thinking="...", text=None)
    client = _client(_msg(thinking))
    with pytest.raises(LLMResponseError, match="empty"):
        llm_call(client, "prompt")


def test_a_pinned_run_does_not_replay_an_unpinned_reply(monkeypatch):
    import utilities

    def reply(text):
        return _client(_msg(SimpleNamespace(type="text", text=text)))

    monkeypatch.setattr(utilities, "LLM_PROVIDER", "openrouter")
    assert llm_call(reply("unpinned"), "same prompt") == "unpinned"
    monkeypatch.setattr(utilities, "LLM_PROVIDER_ORDER", ["together"])
    assert llm_call(reply("pinned"), "same prompt") == "pinned"
    assert llm_call(reply("other"), "same prompt") == "pinned"  # pinned runs still share their cache
    monkeypatch.setattr(utilities, "LLM_PROVIDER_ORDER", [])
    assert llm_call(reply("other"), "same prompt") == "unpinned"  # and unpinned keys are unchanged


def test_empty_reply_is_not_cached(tmp_path):
    from patientpunk import llm_cache

    thinking = SimpleNamespace(type="thinking", thinking="...", text=None)
    client = _client(_msg(thinking))
    with pytest.raises(LLMResponseError):
        llm_call(client, "same prompt")

    good_text = SimpleNamespace(type="text", text="hello")
    client2 = _client(_msg(good_text))
    assert llm_call(client2, "same prompt") == "hello"


def test_truncated_reply_raises_instead_of_returning_partial_text():
    text = SimpleNamespace(type="text", text="[\"aspirin\", \"ibupr")
    client = _client(_msg(text, stop_reason="max_tokens"))
    with pytest.raises(LLMResponseError, match="max_tokens"):
        llm_call(client, "prompt")


def test_good_reply_passes_through():
    text = SimpleNamespace(type="text", text="hello")
    client = _client(_msg(text))
    assert llm_call(client, "prompt") == "hello"


def test_llm_call_sends_temperature_matching_cache_key(tmp_path, monkeypatch):
    """Cache key claims temperature=0.0; the API request must send the same value.

    Regression for Airwhale review on #63: kwargs previously omitted temperature,
    so the key asserted 0.0 while the provider default could differ.
    """
    from patientpunk import llm_cache
    from utilities import LLM_PROVIDER, MODEL_FAST, _request_options

    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path))
    llm_cache.set_cache_enabled(True)

    captured = {}

    def stream(**kwargs):
        captured.update(kwargs)
        return _FakeStream(_msg(SimpleNamespace(type="text", text="ok")))

    client = SimpleNamespace(messages=SimpleNamespace(stream=stream))
    assert llm_call(client, "prompt", model=MODEL_FAST, max_tokens=100) == "ok"

    assert "temperature" in captured
    assert captured["temperature"] == 0.0

    # The on-disk entry must be keyed with that same temperature — otherwise a
    # later run that actually sends 0.0 would miss this cache entry (or vice versa).
    key = llm_cache.make_key(
        provider=LLM_PROVIDER,
        model=MODEL_FAST,
        system=None,
        prompt="prompt",
        temperature=0.0,
        max_tokens=100,
        options=_request_options(),
    )
    path = llm_cache.cache_path(LLM_PROVIDER, MODEL_FAST, key)
    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["temperature"] == 0.0


def test_temperature_retries_do_not_replay_a_colder_cached_reply(monkeypatch):
    from patientpunk import llm_cache

    llm_cache.set_cache_enabled(True)
    temperatures = []

    def stream(*, temperature, **_):
        temperatures.append(temperature)
        text = "unreadable" if temperature == 0.0 else "readable"
        return _FakeStream(_msg(SimpleNamespace(text=text)))

    client = SimpleNamespace(messages=SimpleNamespace(stream=stream))
    assert llm_call(client, "same prompt") == "unreadable"
    assert llm_call(client, "same prompt", temperature=0.7) == "readable"
    assert llm_call(client, "same prompt", temperature=0.7) == "readable"
    assert temperatures == [0.0, 0.7]


def _text(text):
    return _msg(SimpleNamespace(type="text", text=text))


def _replying(*texts):
    """A client whose replies come from ``texts`` in order; ``sent`` counts the requests."""
    replies = iter(texts)
    client = SimpleNamespace(sent=0)

    def stream(**_):
        client.sent += 1
        return _FakeStream(_text(next(replies)))

    client.messages = SimpleNamespace(stream=stream)
    return client


def _must_be_json(text):
    json.loads(text)


def test_a_reply_that_fails_validation_is_raised_and_not_cached():
    client = _replying("not json", '{"ok": true}')

    with pytest.raises(json.JSONDecodeError):
        llm_call(client, "p", validate=_must_be_json)
    assert llm_call(client, "p", validate=_must_be_json) == '{"ok": true}'  # asked again, not replayed

    assert client.sent == 2
    assert llm_call(client, "p", validate=_must_be_json) == '{"ok": true}' and client.sent == 2  # now a hit


def test_a_cached_reply_that_fails_validation_is_asked_again():
    llm_call(_replying("not json"), "p")  # cached before any caller validated it
    client = _replying('{"ok": true}')

    assert llm_call(client, "p", validate=_must_be_json) == '{"ok": true}'
    assert client.sent == 1
