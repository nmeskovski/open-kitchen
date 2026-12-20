"""Helpers shared by the harness parsers: JSON loading, timestamps, and redacted event building."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from app.schemas import EventKind, RunEvent
from bridge.parsers import event_id
from bridge.redact import redact_args, redact_text

TEXT_LIMIT = 20_000  # prompts and assistant text
TOOL_RESULT_LIMIT = 4_000  # tool output: the head is enough for the board and the scorers
ARG_LIMIT = 10_000  # per string inside tool args (Write content, Edit old/new strings)
SUMMARY_LIMIT = 500  # one-line text on tool_call events
_REDACT_WINDOW = 200_000  # never run the redaction regexes over more than this


def load(line: str | bytes) -> dict[str, object] | None:
    """The JSON object on this line, or None for blank, malformed or non-object lines."""
    try:
        data = json.loads(line)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def parse_ts(value: object) -> datetime | None:
    """An ISO-8601 timestamp (`...Z` included) or epoch seconds/milliseconds as aware UTC, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 1e11 else value
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00") if value.endswith("Z") else value)
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def ts_or_now(value: object) -> datetime:
    return parse_ts(value) or datetime.now(UTC)


def clip(text: str, limit: int) -> str:
    """Redact `text`, then cut it to `limit` characters with a visible truncation marker."""
    total = len(text)
    out = redact_text(text[:_REDACT_WINDOW])
    if len(out) <= limit and total <= _REDACT_WINDOW:
        return out
    return f"{out[:limit]}\n…[truncated, {total} chars total]"


def _clip_value(value: object) -> object:
    if isinstance(value, str):
        return (
            value
            if len(value) <= ARG_LIMIT
            else f"{value[:ARG_LIMIT]}\n…[truncated, {len(value)} chars total]"
        )
    if isinstance(value, dict):
        return {k: _clip_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip_value(v) for v in value]
    return value


def safe_args(args: object) -> dict[str, object]:
    """Redacted, size-capped deep copy of tool input; non-dict input is wrapped as `{"input": ...}`."""
    if not isinstance(args, dict):
        args = {} if args is None else {"input": args}
    clipped = _clip_value(redact_args({str(k): v for k, v in args.items()}))
    assert isinstance(clipped, dict)
    return clipped


def one_line(text: str, limit: int = SUMMARY_LIMIT) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def tool_summary(tool: str, args: dict[str, object]) -> str:
    """A short, redacted one-liner for a tool call (the command, the path, the query, ...)."""
    for key in (
        "command",
        "cmd",
        "file_path",
        "notebook_path",
        "path",
        "pattern",
        "url",
        "query",
        "description",
    ):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return one_line(redact_text(value))
        if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
            return one_line(redact_text(" ".join(value)))
    if not args:
        return tool
    return one_line(json.dumps(args, ensure_ascii=False, default=str))


def files_from(args: dict[str, object]) -> list[str]:
    files: list[str] = []
    for key in ("file_path", "notebook_path", "path"):
        value = args.get(key)
        if isinstance(value, str) and value and value not in files:
            files.append(value)
    return files


class EventBuilder:
    """Numbers events from `seq_start` and applies redaction and size caps to every field."""

    def __init__(self, run_id: str, seq_start: int, ts: datetime) -> None:
        self.run_id = run_id
        self.seq = seq_start
        self.ts = ts
        self.events: list[RunEvent] = []

    def add(
        self,
        kind: EventKind,
        text: str | None = None,
        *,
        limit: int = TEXT_LIMIT,
        tool: str | None = None,
        args: dict[str, object] | None = None,
        files: list[str] | None = None,
    ) -> None:
        self.events.append(
            RunEvent(
                id=event_id(self.run_id, self.seq),
                run_id=self.run_id,
                seq=self.seq,
                ts=self.ts,
                kind=kind,
                text=None if text is None else clip(text, limit),
                tool=tool,
                args=args,
                files=files or [],
            )
        )
        self.seq += 1

    def tool_call(self, tool: str, raw_args: object, files: list[str] | None = None) -> None:
        args = safe_args(raw_args)
        self.add(
            EventKind.TOOL_CALL,
            tool_summary(tool, args),
            limit=SUMMARY_LIMIT,
            tool=tool,
            args=args,
            files=files if files is not None else files_from(args),
        )

    def tool_result(self, text: str, tool: str | None = None) -> None:
        self.add(EventKind.TOOL_RESULT, text, limit=TOOL_RESULT_LIMIT, tool=tool)


_OPEN_TAG = re.compile(r"\s*<([A-Za-z_][\w\-]*)\b[^>\n]*>")


def is_wrapped_in_tag(text: str) -> bool:
    """True when the whole text is a run of `<tag ...>...</tag>` blocks (harness-injected context).

    Scans block by block with `str.find`, so it is linear and cannot backtrack.
    """
    pos, blocks = 0, 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos == len(text):
            return blocks > 0
        opened = _OPEN_TAG.match(text, pos)
        if not opened:
            return False
        close = f"</{opened.group(1)}>"
        end = text.find(close, opened.end())
        if end < 0:
            return False
        pos, blocks = end + len(close), blocks + 1
