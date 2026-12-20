"""Claude Code PreToolUse hook that enforces the factory's guardrails before a tool call runs.

The bridge (`bridge.run`) registers it through a temporary `--settings` file:
`<python> <abs path>/guard_hook.py`. Claude Code sends the hook JSON on stdin:
`{"session_id", "cwd", "hook_event_name": "PreToolUse", "tool_name", "tool_input": {...}}`.

Rules come from the YAML file named by `FACTORY_GUARDRAILS`, else `<cwd>/factory/guardrails.yaml`:
a top-level `rules:` list (or a bare list) of `{id, tool, pattern, message}`. `tool` names the
tool like a Claude Code hook matcher: `Bash`, `Read|Grep|Bash`, `Read, Bash` or a YAML list, in
any case (`*` or missing: any tool). `pattern` is a Python regex searched in every string value
of `tool_input` and in its JSON dump. The file is read on every call, so a merged guardrail fix
applies to agents that are already running.

On a match: prints `Blocked by factory guardrail <id>: <message>` to stderr (Claude Code shows it
to the model as the tool's error), appends one JSON line to `FACTORY_GUARD_LOG` when set (the
bridge turns it into a `blocked` event), and exits 2. Anything else, including a missing or
broken rules file or bad stdin, exits 0: a guard bug must never stop the agent.

Stdlib + PyYAML only (no `app.*` imports): it runs as a plain script by absolute path.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BLOCK_EXIT_CODE = 2


def _warn(message: str) -> None:
    print(f"factory guard: {message}", file=sys.stderr)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def load_rules(path: Path) -> list[dict[str, Any]]:
    """The rules in `path`; [] when the file is missing or unreadable (with a warning)."""
    if not path.is_file():
        return []
    try:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as error:
        _warn(f"ignoring {path}: {type(error).__name__}: {str(error)[:200]}")
        return []
    if isinstance(data, dict):
        data = data.get("rules")
    if data is None:
        return []
    if not isinstance(data, list):
        _warn(f"ignoring {path}: expected a list of rules")
        return []
    return [rule for rule in data if isinstance(rule, dict)]


def tool_matches(tool: Any, tool_name: str) -> bool:
    """Whether a rule's `tool` covers `tool_name`. Rules are written by people and by Grok, so
    `Read|Bash`, `read, bash` and `[Read, Bash]` all name the same two tools."""
    if tool is None:
        return True
    names = tool if isinstance(tool, list) else re.split(r"[|,]", str(tool))
    wanted = {str(name).strip().casefold() for name in names} - {""}
    return not wanted or bool(wanted & {"*", ".*", tool_name.casefold()})


def find_match(rules: list[dict[str, Any]], tool_name: str, tool_input: Any) -> dict[str, Any] | None:
    """The first rule that matches this tool call, or None."""
    haystacks = [*_strings(tool_input), json.dumps(tool_input, ensure_ascii=False)]
    for rule in rules:
        if not tool_matches(rule.get("tool"), tool_name):
            continue
        pattern = rule.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            continue
        try:
            regex = re.compile(pattern)
        except re.error as error:
            _warn(f"skipping rule {rule.get('id')!r}: bad pattern ({error})")
            continue
        if any(regex.search(text) for text in haystacks):
            return rule
    return None


def _log_block(rule_id: str, message: str, tool_name: str, tool_input: Any) -> None:
    path = os.environ.get("FACTORY_GUARD_LOG")
    if not path:
        return
    entry = {
        "rule_id": rule_id,
        "message": message,
        "tool": tool_name,
        "tool_input": tool_input,
        "ts": datetime.now(UTC).isoformat(),
    }
    line = (json.dumps(entry, ensure_ascii=False) + "\n").encode()
    try:
        # One append-mode write per entry: parallel tool calls run their hooks at the same time.
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError as error:
        _warn(f"could not write the guard log: {error}")


def main(stdin: str) -> int:
    try:
        payload = json.loads(stdin)
        if not isinstance(payload, dict):
            raise ValueError("hook input is not a JSON object")
    except ValueError as error:
        _warn(f"ignoring unreadable hook input: {str(error)[:200]}")
        return 0
    tool_name = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    configured = os.environ.get("FACTORY_GUARDRAILS")
    cwd = payload.get("cwd") or os.getcwd()
    path = Path(configured) if configured else Path(cwd) / "factory" / "guardrails.yaml"

    rule = find_match(load_rules(path), tool_name, tool_input)
    if rule is None:
        return 0
    rule_id = " ".join(str(rule.get("id") or "").split()) or "unnamed"
    # One line: the board shows it on the "prevented" step and the agent reads it as the error.
    message = " ".join(str(rule.get("message") or "").split()) or "This tool call is not allowed."
    print(f"Blocked by factory guardrail {rule_id}: {message}", file=sys.stderr)
    _log_block(rule_id, message, tool_name, tool_input)
    return BLOCK_EXIT_CODE


if __name__ == "__main__":
    try:
        code = main(sys.stdin.read())
    except Exception as error:  # never break the agent over a guard bug
        _warn(f"internal error, allowing the call: {type(error).__name__}: {str(error)[:200]}")
        code = 0
    sys.exit(code)
