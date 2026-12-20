"""Sandboxed Grok Build CLI transport behind `client._make_sdk()`.

When `XAI_API_KEY` is unset, `client.py` falls back to this transport so summaries,
judges, and the optimizer run through the signed-in local `grok` CLI.

Safety: `grok` is a coding agent and prompts contain untrusted agent transcripts. Every
call runs inside macOS `sandbox-exec` (never unsandboxed) with an empty working directory,
an empty `HOME`, a minimal environment (`PATH`, `HOME`, `GROK_HOME` only), all built-in
tools denied, `--max-turns 1`, and a process-group timeout.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import tempfile
import uuid
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SUPPORTED_MODEL = "grok-4.7"
DEFAULT_TIMEOUT_S = 75.0
MAX_CONVERSATIONS = 64
SANDBOX_EXEC_DEFAULT = Path("/usr/bin/sandbox-exec")

DENIED_TOOLS: tuple[str, ...] = (
    "Read",
    "Read(**)",
    "Bash",
    "Edit",
    "Write",
    "Grep",
    "Glob",
    "MCPTool",
)

_AUTH_ERROR_MARKERS = (
    "not logged in",
    "not signed in",
    "login required",
    "please sign in",
    "please log in",
    "grok login",
    "unauthenticated",
    "unauthorized",
    "authentication",
    "no credentials",
)

_FENCE_RE = re.compile(r"```(?:json)?\s*\r?\n(.*?)\r?\n?\s*```", re.DOTALL | re.IGNORECASE)


def _truthy(value: str | None) -> bool:
    return bool(value and value.strip().lower() in {"1", "true", "yes", "on"})


def find_grok_binary() -> Path | None:
    """Locate the `grok` CLI executable, checking PATH and ~/.local/bin.

    Disabled during pytest unless `GROK_CLI_BIN` is explicitly set, so unit tests never
    launch the real `grok` binary on a developer laptop.
    """
    if _truthy(os.environ.get("GROK_CLI_DISABLE")):
        return None
    override = os.environ.get("GROK_CLI_BIN")
    if override is not None:
        if not override.strip():
            return None
        candidate = Path(override).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
        found = shutil.which(override)
        return Path(found).resolve() if found else None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    found = shutil.which("grok")
    if found:
        return Path(found).resolve()
    local_bin = Path.home() / ".local" / "bin" / "grok"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return local_bin.resolve()
    return None


def find_sandbox_exec(override: Path | None = None) -> Path:
    """Return the macOS `sandbox-exec` binary, or raise RuntimeError if unavailable."""
    if override is not None:
        if override.is_file() and os.access(override, os.X_OK):
            return override
        raise RuntimeError(
            f"sandbox-exec not found at {override}; refusing to run the Grok CLI without a sandbox"
        )
    if SANDBOX_EXEC_DEFAULT.is_file() and os.access(SANDBOX_EXEC_DEFAULT, os.X_OK):
        return SANDBOX_EXEC_DEFAULT
    found = shutil.which("sandbox-exec")
    if found:
        return Path(found)
    raise RuntimeError(
        "sandbox-exec is not available on this host; refusing to run the Grok CLI without a sandbox"
    )


def _scheme_quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_sandbox_profile(real_home: Path) -> str:
    """Seatbelt profile: block reads/writes under $HOME except ~/.grok and read-only ~/.local."""
    home = _scheme_quote(str(real_home.resolve()))
    return (
        "(version 1)\n"
        "(allow default)\n"
        f'(deny file-read-data (subpath "{home}"))\n'
        f'(deny file-write* (subpath "{home}"))\n'
        f'(allow file-read-data file-write* (subpath "{home}/.grok"))\n'
        f'(allow file-read-data (subpath "{home}/.local"))\n'
    )


def _render_input(input_value: str | list[dict[str, Any]]) -> str:
    if isinstance(input_value, str):
        return input_value
    parts: list[str] = []
    for item in input_value:
        if not isinstance(item, dict):
            parts.append(str(item))
            continue
        if item.get("type") == "function_call_output":
            call_id = item.get("call_id", "")
            output = item.get("output", "")
            parts.append(f"Tool result (call_id={call_id}):\n{output}")
        elif "role" in item and "content" in item:
            parts.append(f"{item['role']}: {item['content']}")
        else:
            parts.append(json.dumps(item, ensure_ascii=False))
    return "\n\n".join(parts)


def _iter_json_values(raw: str) -> list[tuple[Any, str]]:
    """Yield candidate `(parsed, slice_text)` pairs from raw text, fenced blocks, or embedded JSON."""
    stripped = raw.strip()
    if not stripped:
        return []
    found: list[tuple[Any, str]] = []
    try:
        found.append((json.loads(stripped), stripped))
        return found
    except json.JSONDecodeError:
        pass
    for match in _FENCE_RE.finditer(stripped):
        candidate = match.group(1).strip()
        with contextlib.suppress(json.JSONDecodeError):
            found.append((json.loads(candidate), candidate))
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(stripped):
        ch = stripped[idx]
        if ch in "{[":
            try:
                value, end = decoder.raw_decode(stripped, idx)
                found.append((value, stripped[idx:end]))
                idx = end
                continue
            except json.JSONDecodeError:
                pass
        idx += 1
    return found


def _extract_json_text(raw: str, *, require_object: bool = True) -> str:
    """Strip markdown fences and extract a JSON object if surrounded by prose."""
    stripped = raw.strip()
    if not stripped:
        return ""
    for value, text in _iter_json_values(stripped):
        if not require_object or isinstance(value, dict):
            return text
    return stripped


def _parse_tool_calls(raw: str, allowed_names: set[str]) -> list[SimpleNamespace]:
    """Parse one or more `{"name": ..., "arguments": ...}` tool calls from CLI text."""
    for parsed, _ in _iter_json_values(raw):
        items = parsed if isinstance(parsed, list) else [parsed]
        calls: list[SimpleNamespace] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or name not in allowed_names:
                continue
            arguments = item.get("arguments", {})
            if isinstance(arguments, str):
                args_str = arguments
            elif isinstance(arguments, dict):
                args_str = json.dumps(arguments, ensure_ascii=False)
            else:
                continue
            calls.append(
                SimpleNamespace(
                    type="function_call",
                    call_id=f"cli_call_{uuid.uuid4().hex[:12]}",
                    name=name,
                    arguments=args_str,
                )
            )
        if calls:
            return calls
    return []


def _extract_error_message(stdout: str, stderr: str, returncode: int) -> str:
    for stream in (stdout, stderr):
        text = stream.strip()
        if not text:
            continue
        for line in reversed(text.splitlines()):
            with contextlib.suppress(json.JSONDecodeError):
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("message"):
                    return str(obj["message"])
    combined = (stderr.strip() or stdout.strip() or f"exit code {returncode}")[:400]
    return combined


def _format_cli_error(message: str, returncode: int | None = None) -> str:
    lower = message.lower()
    if any(marker in lower for marker in _AUTH_ERROR_MARKERS):
        return f"Grok CLI is not signed in (run `grok login`): {message}"
    suffix = f" (exit {returncode})" if returncode is not None else ""
    return f"Grok CLI failed{suffix}: {message}"


def _build_prompt(
    *,
    instructions: str | None,
    history: list[tuple[str, str]],
    current_input: str,
    json_schema: dict[str, Any] | None,
    tools: list[dict[str, Any]] | None,
) -> str:
    sections: list[str] = []
    if instructions:
        sections.append(instructions.strip())

    if tools:
        tool_spec = json.dumps(tools, indent=2, ensure_ascii=False)
        sections.append(
            "TOOL DISPATCH PROTOCOL:\n"
            "Do NOT call any built-in CLI tools (Read, Bash, Edit, Write, Grep, Glob, etc.); "
            "they are disabled.\n"
            "You MUST choose ONE of the custom tools below and reply ONLY with a single raw JSON "
            'object of the form {"name": "<tool_name>", "arguments": { ... }}.\n'
            "No markdown code fences, no commentary before or after the JSON.\n\n"
            f"AVAILABLE TOOLS:\n{tool_spec}"
        )
    elif json_schema is not None:
        schema_str = json.dumps(json_schema, indent=2, ensure_ascii=False)
        sections.append(
            "OUTPUT FORMAT:\n"
            "Do NOT call any tools or read any files; everything you need is in this prompt.\n"
            "Reply ONLY with a single raw JSON object that strictly matches this JSON Schema. "
            "No markdown code fences, no commentary before or after the JSON.\n\n"
            f"JSON SCHEMA:\n{schema_str}"
        )
    else:
        sections.append(
            "CONSTRAINTS:\n"
            "Do NOT call any tools or read any files; everything you need is in this prompt. "
            "Answer directly following the instructions above."
        )

    if history:
        transcript = "\n\n".join(f"[{role.upper()}]\n{body}" for role, body in history)
        sections.append(f"CONVERSATION SO FAR:\n{transcript}")
        sections.append(f"NEXT INPUT:\n{current_input}")
    else:
        sections.append(current_input)

    return "\n\n".join(sections) + "\n"


async def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except (TimeoutError, asyncio.CancelledError):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            await proc.wait()
        raise


class _ResponsesAPI:
    def __init__(self, client: GrokCliClient) -> None:
        self._client = client

    async def create(self, **kwargs: Any) -> SimpleNamespace:
        return await self._client._create(**kwargs)


class GrokCliClient:
    """Drop-in async `responses.create(**kwargs)` adapter backed by the sandboxed `grok` CLI."""

    def __init__(
        self,
        binary: Path | None = None,
        *,
        sandbox_exec: Path | None = None,
        real_home: Path | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_conversations: int = MAX_CONVERSATIONS,
    ) -> None:
        resolved_binary = binary if binary is not None else find_grok_binary()
        if resolved_binary is None:
            raise RuntimeError("`grok` CLI was not found (checked PATH and ~/.local/bin)")
        self._binary = Path(resolved_binary)
        self._sandbox_exec = find_sandbox_exec(sandbox_exec)
        self._real_home = (real_home if real_home is not None else Path.home()).resolve()
        self._timeout_s = timeout_s
        self._max_conversations = max_conversations
        self._history: OrderedDict[str, list[tuple[str, str]]] = OrderedDict()
        self.responses = _ResponsesAPI(self)

    def _build_command(self, model: str, profile_path: Path, prompt_path: Path) -> list[str]:
        cmd = [
            str(self._sandbox_exec),
            "-f",
            str(profile_path),
            str(self._binary),
            "-m",
            model,
            "--prompt-file",
            str(prompt_path),
            "--output-format",
            "json",
            "--max-turns",
            "1",
            # macOS Seatbelt does not allow nesting `sandbox_init` inside `sandbox-exec`,
            # so our outer `sandbox-exec` profile is the kernel sandbox and we disable grok's
            # inner sandbox while keeping `dontAsk` and all `--deny` rules.
            "--permission-mode",
            "dontAsk",
            "--sandbox",
            "disabled",
            "--disable-web-search",
            "--no-subagents",
            "--no-memory",
            "--no-plan",
        ]
        for rule in DENIED_TOOLS:
            cmd.extend(["--deny", rule])
        return cmd

    def _store_history(self, response_id: str, turns: list[tuple[str, str]]) -> None:
        self._history[response_id] = turns
        self._history.move_to_end(response_id)
        while len(self._history) > self._max_conversations:
            self._history.popitem(last=False)

    async def _create(
        self,
        *,
        model: str,
        input: str | list[dict[str, Any]],
        instructions: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        text: dict[str, Any] | None = None,
        previous_response_id: str | None = None,
        max_output_tokens: int | None = None,
        reasoning: dict[str, Any] | None = None,
        name: str | None = None,
        parallel_tool_calls: bool | None = None,
        **_extra: Any,
    ) -> SimpleNamespace:
        # `max_output_tokens`, `reasoning`, `name`, `parallel_tool_calls` are not supported
        # by the CLI; the timeout is the output brake (documented in ADR 0004).
        del max_output_tokens, reasoning, name, parallel_tool_calls

        if model != SUPPORTED_MODEL:
            raise ValueError(
                f"Grok CLI transport only supports {SUPPORTED_MODEL!r}, got {model!r}; "
                "never switching models silently"
            )

        prior_turns: list[tuple[str, str]] = []
        if previous_response_id is not None:
            saved = self._history.get(previous_response_id)
            if saved is None:
                raise ValueError(f"unknown or evicted previous_response_id {previous_response_id!r}")
            self._history.move_to_end(previous_response_id)
            prior_turns = list(saved)

        json_schema: dict[str, Any] | None = None
        if isinstance(text, dict):
            fmt = text.get("format")
            if isinstance(fmt, dict) and fmt.get("type") == "json_schema":
                json_schema = fmt.get("schema")

        current_input = _render_input(input)
        prompt = _build_prompt(
            instructions=instructions,
            history=prior_turns,
            current_input=current_input,
            json_schema=json_schema,
            tools=tools,
        )

        stdout_text, stderr_text, returncode = await self._run_cli(model, prompt)
        if returncode != 0:
            msg = _extract_error_message(stdout_text, stderr_text, returncode)
            raise RuntimeError(_format_cli_error(msg, returncode))

        try:
            payload = json.loads(stdout_text)
        except json.JSONDecodeError as exc:
            snippet = stdout_text.strip()[:200]
            raise RuntimeError(f"Grok CLI returned invalid JSON: {exc}: {snippet!r}") from exc

        if not isinstance(payload, dict):
            raise RuntimeError(f"Grok CLI returned unexpected JSON type: {type(payload).__name__}")
        if payload.get("type") == "error" or payload.get("is_error") is True:
            msg = str(payload.get("message") or payload.get("result") or payload.get("text") or "unknown")
            raise RuntimeError(_format_cli_error(msg))

        raw_usage = payload.get("usage")
        if (
            not isinstance(raw_usage, dict)
            or "input_tokens" not in raw_usage
            or "output_tokens" not in raw_usage
        ):
            raise RuntimeError("Grok CLI response is missing usage fields")
        fresh_in = int(raw_usage.get("input_tokens") or 0)
        cached_in = int(raw_usage.get("cache_read_input_tokens") or 0)
        tokens_in = fresh_in + cached_in
        tokens_out = int(raw_usage.get("output_tokens") or 0)
        reasoning_tokens = int(raw_usage.get("reasoning_tokens") or 0)

        raw_text = payload.get("text")
        if not raw_text and isinstance(payload.get("result"), str):
            raw_text = payload["result"]
        reply_text = str(raw_text or "")

        raw_id = str(payload.get("sessionId") or "").strip()
        response_id = f"cli-{uuid.uuid4().hex[:12]}" if not raw_id or raw_id in self._history else raw_id

        output_items: list[SimpleNamespace] = []
        output_text = reply_text
        assistant_history = reply_text

        if tools:
            allowed_names = {
                t["name"] for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)
            }
            parsed_calls = _parse_tool_calls(reply_text, allowed_names)
            if parsed_calls:
                output_items = parsed_calls
                output_text = ""
                assistant_history = "\n".join(
                    f"Called tool {c.name} (call_id={c.call_id}) with arguments: {c.arguments}"
                    for c in parsed_calls
                )
        elif json_schema is not None:
            output_text = _extract_json_text(reply_text)
            assistant_history = output_text

        if tools or previous_response_id is not None:
            self._store_history(
                response_id,
                [*prior_turns, ("user", current_input), ("assistant", assistant_history)],
            )

        usage = SimpleNamespace(
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            input_tokens_details=SimpleNamespace(cached_tokens=cached_in),
            output_tokens_details=SimpleNamespace(reasoning_tokens=reasoning_tokens),
        )
        return SimpleNamespace(
            id=response_id,
            status="completed",
            output=output_items,
            output_text=output_text,
            usage=usage,
        )

    async def _run_cli(self, model: str, prompt: str) -> tuple[str, str, int]:
        tmp_root = Path(tempfile.mkdtemp(prefix="grok-cli-"))
        try:
            workdir = tmp_root / "work"
            fake_home = tmp_root / "home"
            workdir.mkdir()
            fake_home.mkdir()
            prompt_path = tmp_root / "prompt.txt"
            profile_path = tmp_root / "sandbox.sb"
            prompt_path.write_text(prompt, encoding="utf-8")
            profile_path.write_text(build_sandbox_profile(self._real_home), encoding="utf-8")

            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(fake_home),
                "GROK_HOME": str(self._real_home / ".grok"),
            }
            cmd = self._build_command(model, profile_path, prompt_path)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(workdir),
                env=env,
                start_new_session=True,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=self._timeout_s)
            except TimeoutError as exc:
                with contextlib.suppress(TimeoutError):
                    await _kill_process_group(proc)
                raise TimeoutError(f"Grok CLI timed out after {self._timeout_s:.0f}s") from exc
            except asyncio.CancelledError:
                with contextlib.suppress(Exception):
                    await _kill_process_group(proc)
                raise
            return (
                stdout_b.decode("utf-8", errors="replace"),
                stderr_b.decode("utf-8", errors="replace"),
                proc.returncode if proc.returncode is not None else -1,
            )
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)
