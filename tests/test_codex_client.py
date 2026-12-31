"""LLM_PROVIDER=codex: what the codex command is asked to do, and how its failures reach the pipeline."""
import json
import subprocess
from types import SimpleNamespace

import pytest

import utilities
from patientpunk import _utils
from patientpunk._utils import LLMContentFilteredError, LLMResponseError, is_transient_failure
from utilities import codex_client as cc

DONE = {"type": "turn.completed", "usage": {}}


def message(text):
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}}


def failed(reason):
    return {"type": "turn.failed", "error": {"message": reason}}


@pytest.fixture
def codex(monkeypatch):
    """Replace the subprocess; returns the recorded calls and a setter for the next replies' events."""
    state = SimpleNamespace(calls=[], events=[message("[]"), DONE], code=0)

    def run(command, **kwargs):
        instructions = next(a for a in command if a.startswith("model_instructions_file=")).split("=", 1)[1]
        state.calls.append(SimpleNamespace(command=command, system=open(json.loads(instructions)).read(), **kwargs))
        return SimpleNamespace(stdout="\n".join(map(json.dumps, state.events)), stderr="", returncode=state.code)

    monkeypatch.setattr(cc.subprocess, "run", run)
    monkeypatch.setattr(utilities, "LLM_PROVIDER", "codex")
    monkeypatch.setattr(_utils, "RETRY_DELAYS", (0,))
    monkeypatch.setenv("LLM_CACHE", "0")
    return state


def ask(**kwargs):
    return utilities.llm_call(cc.CodexClient("medium"), "the post", model="gpt-6-luna", system="the rules", **kwargs)


def test_call_names_provider_model_and_effort_and_turns_tools_off(codex, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    codex.events = [{"type": "item.completed", "item": {"type": "error", "message": "a warning"}}, message("[1]"), DONE]
    assert ask() == "[1]"
    call, = codex.calls
    command = " ".join(call.command)
    for part in ("--model gpt-6-luna", 'model_provider="openai"', 'model_reasoning_effort="medium"', "--ignore-user-config",
                 "--ephemeral", "--sandbox read-only", "--disable code_mode_host", "--disable shell_tool",
                 'web_search="disabled"', "--no-subagents"):
        assert part in command
    assert (call.input, call.system) == ("the post", "the rules")
    assert "the post" not in command  # not visible in the process list
    assert "OPENAI_API_KEY" not in call.env


def test_reply_that_used_a_tool_is_rejected(codex):
    codex.events = [{"type": "item.started", "item": {"type": "tool_call", "tool": "exec"}}, message("[]"), DONE]
    with pytest.raises(LLMResponseError, match="tried to use a tool"):
        ask()


@pytest.mark.parametrize("reason", ["You've hit your usage limit. Try again later.", "The model is not supported"])
def test_usage_limit_and_bad_requests_stop_the_run(codex, reason):
    codex.events, codex.code = [failed(reason)], 1
    with pytest.raises(cc.CodexError) as caught:
        ask()
    assert len(codex.calls) == 1
    assert not utilities.is_transient_or_truncated(caught.value)  # what the pipelines check before carrying on
    assert isinstance(caught.value, cc.CodexUsageLimitError) == ("usage limit" in reason)


def test_dropped_connection_is_retried(codex):
    codex.events, codex.code = [failed("stream disconnected before completion")], 1
    with pytest.raises(ConnectionError) as caught:
        ask()
    assert len(codex.calls) == 2 and is_transient_failure(caught.value)


def test_timeout_is_transient(codex, monkeypatch):
    def run(command, **_):
        raise subprocess.TimeoutExpired(command, 1)
    monkeypatch.setattr(cc.subprocess, "run", run)
    with pytest.raises(TimeoutError):
        ask()


def test_blocked_and_empty_replies(codex):
    codex.events, codex.code = [failed("This request was flagged")], 1
    with pytest.raises(LLMContentFilteredError):
        ask()
    codex.events, codex.code = [DONE], 0
    with pytest.raises(LLMResponseError, match="empty"):
        ask()


def test_reply_without_a_completed_turn_is_not_used(codex):
    codex.events = [message("[1")]
    with pytest.raises(cc.CodexError):
        ask()


def test_cache_is_kept_apart_by_effort(codex, monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_CACHE", "1")
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path))
    ask(), ask()
    assert len(codex.calls) == 1
    monkeypatch.setattr(utilities, "CODEX_EFFORT", "low")
    ask()
    assert len(codex.calls) == 2


@pytest.mark.parametrize(("status", "ok"), [("Logged in using ChatGPT", True), ("Logged in using an API key", False)])
def test_get_client_needs_a_chatgpt_login(monkeypatch, status, ok):
    monkeypatch.setattr(utilities, "LLM_PROVIDER", "codex")
    monkeypatch.setattr(cc.shutil, "which", lambda _: "/bin/codex")
    monkeypatch.setattr(cc.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="", stderr=status, returncode=0))
    if ok:
        assert isinstance(utilities.get_client(), cc.CodexClient)
    else:
        with pytest.raises(cc.CodexError, match="codex login"):
            utilities.get_client()


def test_variable_extraction_refuses_codex_instead_of_using_a_paid_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "codex")
    with pytest.raises(RuntimeError, match="only for the pipelines in src"):
        _utils.get_llm_client()
