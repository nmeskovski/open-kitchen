"""Codex: `codex exec --json` lines and `~/.codex/sessions/**/rollout-*.jsonl[.zst]` log lines.

`codex exec --json` (live bridge):
- `{"type": "thread.started", "thread_id"}` -> no event; see `thread_id`
- `{"type": "item.completed", "item": {"type": "agent_message", "text"}}` -> `assistant`
- `{"type": "item.completed", "item": {"type": "command_execution", "command", "aggregated_output",
  "exit_code"}}` -> `tool_call` (tool "shell") + `tool_result`
- `{"type": "item.completed", "item": {"type": "file_change", ...}}` -> `tool_call` (tool "apply_patch")
- `{"type": "turn.completed", "usage"}` -> no event; see `parse_usage`
- `{"type": "error"}` / `{"type": "turn.failed"}` -> `error`

Session log (backfill): `{"type": "response_item", "payload": {"type": "message" | "function_call" |
"function_call_output" | "custom_tool_call" | ...}}`, `{"type": "session_meta"}`, `{"type": "event_msg"}`.

Details:
- `item.started` / `item.updated` and `reasoning` items -> no events (only completed items count).
- Shell-like tools (`exec_command`, `shell`, `local_shell_call`, `command_execution`) all become
  tool "shell" with `args["command"]` as one string, so scorers see one shape for both formats.
- Log user messages that Codex injects (`<environment_context>`, `<user_instructions>`,
  `# AGENTS.md instructions ...`, `<turn_aborted>` and other whole-message `<tag>` wrappers) and
  all `developer` messages -> no events.
- `event_msg` lines repeat response items (`item_completed`, `user_message`, `agent_message`)
  -> no events; `event_msg` `turn_aborted` / `error` -> `error`.
- Exec output `Chunk ID: ... Process exited with code N ... Output:` is reduced to the output,
  prefixed `Exit code N` when N != 0.
"""

from __future__ import annotations

import json
import logging
import re
import shlex

from app.schemas import EventKind, RunEvent
from bridge.parsers import Usage
from bridge.parsers._common import EventBuilder, is_wrapped_in_tag, load, ts_or_now

log = logging.getLogger(__name__)

SHELL_TOOLS = frozenset({"exec_command", "shell", "shell_command", "container.exec", "local_shell"})
_INJECTED_PREFIXES = (
    "# AGENTS.md instructions",
    "<environment_context",
    "<user_instructions",
    "<turn_aborted",
)
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)
_EXEC_HEADER = re.compile(r"\AChunk ID:[^\n]*\n(?:[^\n]*\n)*?Output:\n?")
_EXIT_CODE = re.compile(r"^Process exited with code (-?\d+)$", re.MULTILINE)


def parse_line(line: str, run_id: str, seq_start: int) -> list[RunEvent]:
    """Turn one JSONL line (either format above) into redacted `RunEvent`s numbered from `seq_start`.

    Malformed or unknown lines return `[]`; never raises on bad input.
    """
    data = load(line)
    if data is None:
        return []
    try:
        return _parse(data, run_id, seq_start)
    except Exception:  # a log shape we did not foresee must never break the bridge
        log.debug("skipping unparseable codex line", exc_info=True)
        return []


def _parse(data: dict[str, object], run_id: str, seq_start: int) -> list[RunEvent]:
    kind = data.get("type")
    out = EventBuilder(run_id, seq_start, ts_or_now(data.get("timestamp")))
    payload = data.get("payload")
    if kind == "item.completed" and isinstance(data.get("item"), dict):
        _exec_item(data["item"], out)
    elif kind == "turn.failed":
        error = data.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        out.add(EventKind.ERROR, str(message or "Turn failed"))
    elif kind == "error":
        out.add(EventKind.ERROR, str(data.get("message") or "Codex error"))
    elif kind == "response_item" and isinstance(payload, dict):
        _response_item(payload, out)
    elif kind == "event_msg" and isinstance(payload, dict):
        _event_msg(payload, out)
    return out.events


# --- codex exec --json --------------------------------------------------------------------------


def _exec_item(item: dict[str, object], out: EventBuilder) -> None:
    itype = item.get("type")
    if itype == "agent_message" and isinstance(item.get("text"), str) and item["text"].strip():
        out.add(EventKind.ASSISTANT, item["text"].strip())
    elif itype == "command_execution":
        out.tool_call("shell", {"command": _command_string(item.get("command"))})
        out.tool_result(_with_exit_code(_str(item.get("aggregated_output")), item.get("exit_code")))
    elif itype == "file_change":
        changes = item.get("changes") if isinstance(item.get("changes"), list) else []
        files = [c["path"] for c in changes if isinstance(c, dict) and isinstance(c.get("path"), str)]
        out.tool_call("apply_patch", {"changes": changes}, files=files)
    elif itype == "mcp_tool_call":
        name = ".".join(str(p) for p in (item.get("server"), item.get("tool")) if p) or "mcp"
        out.tool_call(name, item.get("arguments"))
        result = item.get("result") if item.get("result") is not None else item.get("error")
        if result is not None:
            out.tool_result(result if isinstance(result, str) else json.dumps(result, default=str))
    elif itype == "web_search" and isinstance(item.get("query"), str):
        out.tool_call("web_search", {"query": item["query"]})
    elif itype == "error":
        out.add(EventKind.ERROR, _str(item.get("message")) or "Codex error")


# --- session log --------------------------------------------------------------------------------


def _response_item(payload: dict[str, object], out: EventBuilder) -> None:
    ptype = payload.get("type")
    if ptype == "message":
        _message(payload, out)
    elif ptype == "function_call":
        name = _str(payload.get("name")) or "tool"
        args = _json_args(payload.get("arguments"))
        if name == "apply_patch":
            patch = args.get("input") if isinstance(args.get("input"), str) else ""
            out.tool_call("apply_patch", args, files=_patch_files(patch))
        else:
            _tool_call(name, args, out)
    elif ptype == "custom_tool_call":
        name = _str(payload.get("name")) or "tool"
        raw = payload.get("input")
        if name == "apply_patch" and isinstance(raw, str):
            out.tool_call("apply_patch", {"input": raw}, files=_patch_files(raw))
        else:
            _tool_call(name, {"input": raw} if isinstance(raw, str) else raw, out)
    elif ptype == "local_shell_call":
        action = payload.get("action") if isinstance(payload.get("action"), dict) else {}
        args = {"command": _command_string(action.get("command"))}
        if isinstance(action.get("working_directory"), str):
            args["workdir"] = action["working_directory"]
        out.tool_call("shell", args)
    elif ptype == "web_search_call":
        action = payload.get("action") if isinstance(payload.get("action"), dict) else {}
        out.tool_call("web_search", {"query": _str(action.get("query"))})
    elif ptype in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
        out.tool_result(_output_text(payload.get("output")))


def _message(payload: dict[str, object], out: EventBuilder) -> None:
    role = payload.get("role")
    content = payload.get("content")
    if role not in ("user", "assistant") or not isinstance(content, list):
        return
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        text = block.get("text")
        if btype in ("input_text", "output_text", "text") and isinstance(text, str):
            text = text.strip()
            if text and not (role == "user" and _is_injected(text)):
                parts.append(text)
        elif btype == "input_image":
            parts.append("[image]")
    if not parts or (role == "user" and all(p == "[image]" for p in parts) and len(parts) != len(content)):
        return
    out.add(EventKind.PROMPT if role == "user" else EventKind.ASSISTANT, "\n\n".join(parts))


def _is_injected(text: str) -> bool:
    return text.startswith(_INJECTED_PREFIXES) or is_wrapped_in_tag(text)


def _tool_call(name: str, args: object, out: EventBuilder) -> None:
    if name in SHELL_TOOLS and isinstance(args, dict):
        normalized = dict(args)
        command = normalized.pop("command", None)
        if command is None:
            command = normalized.pop("cmd", None)
        if command is None and isinstance(normalized.get("input"), str):
            command = normalized.pop("input")
        out.tool_call("shell", {"command": _command_string(command), **normalized})
    else:
        out.tool_call(name, args)


def _event_msg(payload: dict[str, object], out: EventBuilder) -> None:
    ptype = payload.get("type")
    if ptype == "turn_aborted":
        out.add(EventKind.ERROR, f"Turn aborted: {_str(payload.get('reason')) or 'unknown reason'}")
    elif ptype == "error":
        out.add(EventKind.ERROR, _str(payload.get("message")) or "Codex error")


# --- helpers ------------------------------------------------------------------------------------


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _json_args(raw: object) -> dict[str, object]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {"input": raw}
        return parsed if isinstance(parsed, dict) else {"input": parsed}
    return {}


def _command_string(command: object) -> str:
    """One shell string: `["bash", "-lc", "x"]` -> `x`, other lists are shell-joined."""
    if isinstance(command, str):
        return command
    if isinstance(command, list) and all(isinstance(c, str) for c in command):
        if len(command) == 3 and command[1] in ("-lc", "-c") and command[0].endswith(("sh", "bash", "zsh")):
            return command[2]
        return shlex.join(command)
    return "" if command is None else str(command)


def _patch_files(patch: str) -> list[str]:
    files: list[str] = []
    for path in _PATCH_FILE.findall(patch):
        path = path.strip()
        if path and path not in files:
            files.append(path)
    return files


def _with_exit_code(text: str, exit_code: object) -> str:
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
        return f"Exit code {exit_code}\n{text}"
    return text


def _output_text(output: object) -> str:
    """Tool output as text: plain strings, `[{"type": "input_text", "text"}]` lists, or JSON wrappers."""
    if isinstance(output, list):
        return "\n".join(
            b["text"]
            if isinstance(b, dict) and isinstance(b.get("text"), str)
            else f"[{b.get('type', 'item')}]"
            for b in output
            if isinstance(b, dict)
        )
    if isinstance(output, dict):
        inner = output.get("output", output.get("content"))
        meta = output.get("metadata") if isinstance(output.get("metadata"), dict) else {}
        return _with_exit_code(_output_text(inner), meta.get("exit_code"))
    if not isinstance(output, str):
        return ""
    if output.startswith("{"):
        parsed = load(output)
        if parsed is not None and "output" in parsed:
            return _output_text(parsed)
    header = _EXEC_HEADER.match(output)
    if header:
        code = _EXIT_CODE.search(header.group(0))
        return _with_exit_code(output[header.end() :], int(code.group(1)) if code else None)
    return output


def thread_id(line: str) -> str | None:
    """The session id to pass to `codex exec resume`, from a `thread.started` line; else None."""
    data = load(line)
    if data is None or data.get("type") != "thread.started":
        return None
    value = data.get("thread_id")
    return value if isinstance(value, str) and value else None


def parse_usage(line: str) -> Usage | None:
    """Tokens from a `turn.completed` line (`input_tokens`, `output_tokens`; PER TURN, so the live
    bridge sums them) or a log `token_count` event (`info.total_token_usage`; CUMULATIVE for the
    session, so backfill keeps the largest). Codex reports no cost, so `cost_usd` is 0.
    """
    data = load(line)
    if data is None:
        return None
    usage: object = None
    if data.get("type") == "turn.completed":
        usage = data.get("usage")
    elif data.get("type") == "event_msg":
        payload = data.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "token_count":
            info = payload.get("info")
            usage = info.get("total_token_usage") if isinstance(info, dict) else None
    if not isinstance(usage, dict):
        return None
    return Usage(tokens_in=_count(usage.get("input_tokens")), tokens_out=_count(usage.get("output_tokens")))


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def session_model(line: str) -> str | None:
    """The model named on a log `turn_context` line, else None (backfill uses the last one)."""
    data = load(line)
    payload = data.get("payload") if data else None
    if data is None or data.get("type") != "turn_context" or not isinstance(payload, dict):
        return None
    model = payload.get("model")
    return model if isinstance(model, str) and model else None
