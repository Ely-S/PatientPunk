"""Send the pipeline's prompts through `codex exec` on a ChatGPT subscription (LLM_PROVIDER=codex).

Codex is a coding agent, not a completion API, so each call is stripped down to one: no user config
(whose default provider may be another service), no tools, an empty working directory, and the
pipeline's system prompt in place of Codex's own. It still adds about 5,000 input tokens a call.
It accepts no temperature and no output limit, so both are ignored.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

TIMEOUT_SECONDS = 900
# A feature name this Codex version doesn't know is an error, so a renamed one stops the run.
# code_mode_host is what executes tool calls: without it every one fails.
DISABLED_FEATURES = ("code_mode_host", "shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "memories",
                     "image_generation", "browser_use", "browser_use_external", "computer_use", "hooks", "goals")
# Not the API keys: with one set, Codex could bill the API instead of the subscription.
PASSED_ENV = ("PATH", "HOME", "CODEX_HOME", "TMPDIR", "LANG", "USER", "SSL_CERT_FILE", "HTTPS_PROXY")
TEXT_ITEMS = {"agent_message", "reasoning"}
USAGE_LIMIT = re.compile(r"usage limit|out of credits|insufficient credits|quota", re.IGNORECASE)
BLOCKED = re.compile(r"flagged|content filter|content policy|usage policy", re.IGNORECASE)
TRANSIENT = re.compile(r"stream (?:disconnected|error|closed)|connection|timed? ?out|overloaded|at capacity|"
                       r"too many requests|\b(?:429|50[0234])\b", re.IGNORECASE)


class CodexError(RuntimeError):
    """Codex could not run the request, and asking again won't help. Stops the run."""


class CodexUsageLimitError(CodexError):
    """The subscription's allowance is used up. Rerun after it resets; finished replies are cached."""


def _env() -> dict[str, str]:
    return {name: os.environ[name] for name in PASSED_ENV if name in os.environ}


def _command(model: str, effort: str, workdir: str, instructions: Path) -> list[str]:
    settings = {
        "model_provider": "openai",
        "model_reasoning_effort": effort,
        "model_instructions_file": str(instructions),
        "approval_policy": "never",
        "web_search": "disabled",
    }
    return [
        "codex", "exec", "--model", model, "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules",
        "--no-subagents", "--skip-git-repo-check", "--sandbox", "read-only", "--cd", workdir,
        *(arg for name in DISABLED_FEATURES for arg in ("--disable", name)),
        *(arg for key, value in settings.items() for arg in ("--config", f"{key}={json.dumps(value)}")),
        "-",
    ]


def _read_events(stdout: str) -> tuple[str, str | None, bool]:
    """(the final message, why the turn failed, whether the turn completed)."""
    text, failure, completed = "", None, False
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind, item = event.get("type"), event.get("item") or {}
        if kind == "turn.completed":
            completed = True
        elif kind == "turn.failed":
            failure = str((event.get("error") or {}).get("message") or "turn failed")
        elif kind == "item.completed" and item.get("type") == "agent_message":
            text = item.get("text") or ""
        elif kind in ("item.started", "item.completed") and item.get("type") not in TEXT_ITEMS | {"error"}:
            # A post may have talked the model into it. "error" items are Codex's own warnings.
            from patientpunk._utils import LLMResponseError
            raise LLMResponseError(f"codex: the model tried to use a tool ({item.get('type')}); reply rejected")
    return text, failure, completed


def _reply(text: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason)


class _CodexStream:
    """One call, in the shape of the Anthropic SDK's stream so llm_call needs no special case."""

    def __init__(self, effort: str, model: str, messages: list[dict], system: str | None) -> None:
        self._effort, self._model, self._system = effort, model, system
        self._prompt = "\n\n".join(m["content"] for m in messages)

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def get_final_message(self) -> SimpleNamespace:
        with tempfile.TemporaryDirectory(prefix="codex-call-") as tmp:
            instructions, workdir = Path(tmp) / "instructions.md", Path(tmp) / "empty"
            instructions.write_text(self._system or "Reply with only what the message asks for.", encoding="utf-8")
            workdir.mkdir()
            try:
                done = subprocess.run(_command(self._model, self._effort, str(workdir), instructions),
                                      input=self._prompt, capture_output=True, text=True, encoding="utf-8",
                                      env=_env(), timeout=TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                raise TimeoutError(f"codex: no reply in {TIMEOUT_SECONDS}s") from None
        text, failure, completed = _read_events(done.stdout)
        if completed and not failure and done.returncode == 0:
            return _reply(text)
        reason = (failure or done.stderr.strip()[-300:] or f"exit code {done.returncode}")[:300]
        if USAGE_LIMIT.search(reason):
            raise CodexUsageLimitError(f"codex: {reason}")
        if BLOCKED.search(reason):
            return _reply("", "refusal")
        if TRANSIENT.search(reason):
            raise ConnectionError(f"codex: {reason}")
        raise CodexError(f"codex: {reason}")


class CodexClient:
    def __init__(self, effort: str) -> None:
        self._effort = effort
        self.messages = self

    def stream(self, *, model, messages, system=None, **_ignored) -> _CodexStream:
        return _CodexStream(self._effort, model, messages, system)


def codex_client(effort: str) -> tuple[CodexClient, str]:
    """A client and the Codex version, or CodexError unless Codex is signed in with ChatGPT."""
    if not shutil.which("codex"):
        raise CodexError("LLM_PROVIDER=codex needs the codex command on PATH")

    def ask(*args: str) -> str:
        done = subprocess.run(["codex", *args], capture_output=True, text=True, env=_env(), timeout=60)
        return (done.stdout + done.stderr).strip()

    if "using ChatGPT" not in ask("login", "status"):
        raise CodexError("Codex is not signed in with a ChatGPT account. Run: codex login")
    return CodexClient(effort), ask("--version")
