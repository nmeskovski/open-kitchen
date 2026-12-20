"""Claude Code: `--output-format stream-json` lines and `~/.claude/projects/*/*.jsonl` log lines.

Both formats share the message shape, so one parser serves the live bridge and backfill:

- `{"type": "user", "message": {"content": "<str>" | [{"type": "text", ...}]}}` -> `prompt`
- `{"type": "user", "message": {"content": [{"type": "tool_result", ...}]}}` -> `tool_result`
- `{"type": "assistant", "message": {"content": [{"type": "text"}]}}` -> `assistant`
- `{"type": "assistant", "message": {"content": [{"type": "tool_use", "name", "input"}]}}` -> `tool_call`
- `thinking` blocks, `system`, `rate_limit_event`, `attachment`, `file-history-*` and other
  bookkeeping lines -> no events.

Also:

- an assistant line with `isApiErrorMessage` (or an `error` field) -> `error`; other
  `<synthetic>`-model lines -> no events
- a log `pr-link` line -> `artifact` with args `{"kind": "pr", "label": "PR #<n>", "url"}`
- an `attachment` of type `queued_command` typed by a human mid-turn -> `prompt`
- sidechain (subagent) lines -> no events

Harness noise in user messages never becomes a `prompt`: `isMeta`, `isCompactSummary` and
non-human `origin` lines (task notifications, subagent hand-backs), `<system-reminder>` blocks,
`<local-command-*>` output, "Caveat: ..." preambles and other whole-message `<tag>...</tag>` wrappers
(except `<pasted_content>`, which is what the human pasted).
A slash command (`<command-name>/x</command-name><command-args>y</command-args>`) becomes the
prompt `/x y`, and a `!` shell command (`<bash-input>`) becomes `!<command>`.
"""

from __future__ import annotations

import logging
import re

from app.schemas import EventKind, RunEvent
from bridge.parsers import Usage
from bridge.parsers._common import EventBuilder, is_wrapped_in_tag, load, ts_or_now

log = logging.getLogger(__name__)

_SYSTEM_REMINDER = re.compile(r"<system-reminder>[\s\S]*?</system-reminder>")
_COMMAND_NAME = re.compile(r"<command-name>([\s\S]*?)</command-name>")
_COMMAND_ARGS = re.compile(r"<command-args>([\s\S]*?)</command-args>")
_BASH_INPUT = re.compile(r"\s*<bash-input>([\s\S]*?)</bash-input>\s*")


def parse_line(line: str, run_id: str, seq_start: int) -> list[RunEvent]:
    """Turn one JSONL line into redacted `RunEvent`s numbered from `seq_start`.

    `ts` comes from the line's `timestamp` when present, otherwise now (UTC). `tool_call` events
    set `tool` (e.g. "Bash", "Edit"), redacted `args` and `files` (paths from `file_path`,
    `path`, `notebook_path`). Malformed or unknown lines return `[]`; never raises on bad input.
    """
    data = load(line)
    if data is None:
        return []
    try:
        return _parse(data, run_id, seq_start)
    except Exception:  # a log shape we did not foresee must never break the bridge
        log.debug("skipping unparseable claude-code line", exc_info=True)
        return []


def _parse(data: dict[str, object], run_id: str, seq_start: int) -> list[RunEvent]:
    kind = data.get("type")
    if data.get("isSidechain") is True:
        return []
    out = EventBuilder(run_id, seq_start, ts_or_now(data.get("timestamp")))
    if kind == "user":
        _user(data, out)
    elif kind == "assistant":
        _assistant(data, out)
    elif kind == "attachment":
        _attachment(data, out)
    elif kind == "pr-link":
        _pr_link(data, out)
    return out.events


def _user(data: dict[str, object], out: EventBuilder) -> None:
    if data.get("isMeta") or data.get("isCompactSummary") or data.get("isVisibleInTranscriptOnly"):
        return
    origin = data.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return
    message = data.get("message")
    if not isinstance(message, dict):
        return
    content = message.get("content")
    if isinstance(content, str):
        text = human_text(content)
        if text:
            out.add(EventKind.PROMPT, text)
        return
    if not isinstance(content, list):
        return
    texts: list[str] = []
    had_tool_result = False
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "tool_result":
            had_tool_result = True
            out.tool_result(_tool_result_text(block))
        elif btype == "text" and isinstance(block.get("text"), str):
            text = human_text(block["text"])
            if text:
                texts.append(text)
        elif btype == "image":
            texts.append("[image]")
    # Images alone next to a tool result are tool output (screenshots), not a human prompt.
    if texts and (not had_tool_result or any(t != "[image]" for t in texts)):
        out.add(EventKind.PROMPT, "\n\n".join(texts))


def human_text(text: str) -> str | None:
    """What a human typed, with harness noise removed; None when nothing human is left."""
    text = _SYSTEM_REMINDER.sub("", text).strip()
    if not text or text.startswith("Caveat: The messages below were generated by the user"):
        return None
    command = _COMMAND_NAME.search(text)
    if command and text.startswith("<"):
        args = _COMMAND_ARGS.search(text)
        name = command.group(1).strip()
        if not name.startswith("/"):
            name = "/" + name
        return f"{name} {args.group(1).strip() if args else ''}".strip()
    bash = _BASH_INPUT.fullmatch(text)
    if bash:
        return "!" + bash.group(1).strip()
    # Pasted text is human input even when it is the whole message.
    if is_wrapped_in_tag(text) and not text.startswith("<pasted_content"):
        return None
    return text


def _tool_result_text(block: dict[str, object]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif item.get("type"):
                parts.append(f"[{item['type']}]")
        text = "\n".join(parts)
    else:
        text = ""
    if block.get("is_error") is True and not text.lower().startswith(("error", "<tool_use_error>")):
        text = f"Error: {text}"
    return text


def _assistant(data: dict[str, object], out: EventBuilder) -> None:
    message = data.get("message")
    if not isinstance(message, dict):
        return
    content = message.get("content")
    blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
    if data.get("isApiErrorMessage") is True or (data.get("error") and message.get("model") == "<synthetic>"):
        texts = [b.get("text") for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str)]
        detail = "\n".join(t for t in texts if t) or str(data.get("error") or "API error")
        out.add(EventKind.ERROR, detail)
        return
    if message.get("model") == "<synthetic>":
        return
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text" and isinstance(block.get("text"), str) and block["text"].strip():
            out.add(EventKind.ASSISTANT, block["text"].strip())
        elif btype in ("tool_use", "server_tool_use", "mcp_tool_use") and isinstance(block.get("name"), str):
            out.tool_call(block["name"], block.get("input"))


def _attachment(data: dict[str, object], out: EventBuilder) -> None:
    attachment = data.get("attachment")
    if not isinstance(attachment, dict) or attachment.get("type") != "queued_command":
        return
    origin = attachment.get("origin")
    human = origin.get("kind") == "human" if isinstance(origin, dict) else origin is None
    if not human or attachment.get("isMeta") or attachment.get("commandMode") not in (None, "prompt"):
        return
    prompt = attachment.get("prompt")
    if isinstance(prompt, list):
        prompt = "\n\n".join(
            b["text"] for b in prompt if isinstance(b, dict) and isinstance(b.get("text"), str)
        )
    if isinstance(prompt, str):
        text = human_text(prompt)
        if text:
            out.add(EventKind.PROMPT, text)


def _pr_link(data: dict[str, object], out: EventBuilder) -> None:
    url, number = data.get("prUrl"), data.get("prNumber")
    if not isinstance(url, str) or not url:
        return
    label = f"PR #{number}" if isinstance(number, int | str) and str(number) else "PR"
    out.add(EventKind.ARTIFACT, label, args={"kind": "pr", "label": label, "url": url})


def message_usage(line: str) -> tuple[str, Usage] | None:
    """`(message.id, Usage)` for an assistant log/stream line, for summing tokens across a session.

    Claude Code writes one line per content block and repeats the same `message.id` and `usage` on
    each, so callers keep the last value per id and sum over ids. Tokens in = input + cache
    creation + cache read input tokens. Cost is unknown at this level (0).
    """
    data = load(line)
    if data is None or data.get("type") != "assistant" or data.get("isSidechain") is True:
        return None
    message = data.get("message")
    if not isinstance(message, dict) or message.get("model") == "<synthetic>":
        return None
    usage, msg_id = message.get("usage"), message.get("id")
    if not isinstance(usage, dict) or not isinstance(msg_id, str):
        return None
    model = message.get("model") if isinstance(message.get("model"), str) else None
    return msg_id, Usage(
        tokens_in=_tokens_in(usage), tokens_out=_int(usage.get("output_tokens")), model=model
    )


def parse_usage(line: str) -> Usage | None:
    """Running totals for the process (or session) carried by this line, or None.

    Callers treat each report as the new running total, never as an increment.

    - stream-json `{"type": "result"}`: `usage.*` there is per turn, but `total_cost_usd` and
      `modelUsage` are cumulative for the process. So: cost = `total_cost_usd`; tokens in = the sum
      over models of `inputTokens + cacheReadInputTokens + cacheCreationInputTokens`; tokens out =
      the sum of `outputTokens`; model = the model with the highest `costUSD`. Only when
      `modelUsage` is absent do tokens fall back to `usage.input_tokens` (+ cache creation and
      cache read input tokens) and `usage.output_tokens`.
    - session-log `{"type": "cost-state"}`: `totalCostUSD` and the same `modelUsage` sums.
    """
    data = load(line)
    if data is None:
        return None
    kind = data.get("type")
    if kind not in ("result", "cost-state"):
        return None
    try:
        model_usage = data.get("modelUsage")
        cost = _float(data.get("total_cost_usd" if kind == "result" else "totalCostUSD"))
        if isinstance(model_usage, dict) and model_usage:
            tokens_in, tokens_out = _sum_model_usage(model_usage)
            return Usage(tokens_in, tokens_out, cost, _main_model(model_usage, "costUSD"))
        usage = data.get("usage") if kind == "result" and isinstance(data.get("usage"), dict) else {}
        return Usage(_tokens_in(usage), _int(usage.get("output_tokens")), cost, None)
    except (TypeError, ValueError, AttributeError):
        return None


def _sum_model_usage(model_usage: dict[str, object]) -> tuple[int, int]:
    tokens_in = tokens_out = 0
    for usage in model_usage.values():
        if isinstance(usage, dict):
            tokens_in += (
                _int(usage.get("inputTokens"))
                + _int(usage.get("cacheCreationInputTokens"))
                + _int(usage.get("cacheReadInputTokens"))
            )
            tokens_out += _int(usage.get("outputTokens"))
    return tokens_in, tokens_out


def _tokens_in(usage: dict[str, object]) -> int:
    return (
        _int(usage.get("input_tokens"))
        + _int(usage.get("cache_creation_input_tokens"))
        + _int(usage.get("cache_read_input_tokens"))
    )


def _main_model(model_usage: object, cost_key: str) -> str | None:
    """The model that cost the most in a `modelUsage` map, or None."""
    if not isinstance(model_usage, dict) or not model_usage:
        return None
    best = max(
        model_usage.items(),
        key=lambda kv: _float(kv[1].get(cost_key)) if isinstance(kv[1], dict) else 0.0,
    )
    return str(best[0])


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    return float(value) if value > 0 else 0.0
