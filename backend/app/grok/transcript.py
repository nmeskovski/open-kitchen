"""Render a run's events as compact text for a Grok prompt.

Each line starts with the event id so a judge or the optimizer can quote evidence by id.
Events arrive already redacted by the bridge.
"""

from __future__ import annotations

import json
import re

from app.schemas import Run, RunEvent

LINE_CHARS = 400
MIN_QUOTE_CHARS = 10  # shorter quotes match almost any event
GAP = "… [{n} events omitted] …"


def event_body(event: RunEvent) -> str:
    """The text a quote from this event must come from: its text plus its tool input."""
    parts = []
    if event.tool:
        parts.append(event.tool)
    if event.args:
        parts.append(json.dumps(event.args, ensure_ascii=False, default=str))
    if event.text:
        parts.append(event.text)
    return " ".join(parts)


def render_event(event: RunEvent) -> str:
    body = " ".join(event_body(event).split())
    if len(body) > LINE_CHARS:
        body = body[: LINE_CHARS - 1] + "…"
    return f"[{event.id}] {event.kind.value}: {body}"


def render_run(run: Run, events: list[RunEvent], max_chars: int) -> str:
    """Header plus event lines. Over budget, keeps the first prompt and the most recent steps."""
    header = f"run {run.id} · {run.harness.value} · status {run.status.value} · title: {run.title}"
    lines = [render_event(e) for e in sorted(events, key=lambda e: e.seq)]
    budget = max_chars - len(header) - len(GAP) - 20
    if sum(len(line) + 1 for line in lines) <= budget:
        return "\n".join([header, *lines])
    head, tail, used = lines[:1], [], len(lines[0]) + 1 if lines else 0
    for line in reversed(lines[1:]):
        if used + len(line) + 1 > budget:
            break
        tail.append(line)
        used += len(line) + 1
    omitted = len(lines) - len(head) - len(tail)
    return "\n".join([header, *head, GAP.format(n=omitted), *reversed(tail)])


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _plain_body(event: RunEvent) -> str:
    """Like event_body, but tool-input values as written, not JSON-escaped."""
    values = [str(v) for v in (event.args or {}).values()]
    return " ".join(p for p in (event.tool, *values, event.text) if p)


def real_quote(excerpt: str, event: RunEvent) -> str | None:
    """The excerpt as evidence, or None if it is not really in the event.

    The model may copy the rendered line's "[<event id>] <kind>:" prefix along with the text;
    that prefix is dropped. The rest must appear in the event (whitespace and case ignored), in
    its JSON-rendered or its plain form, since the model sees tool input as JSON but may quote a
    command with its quotes unescaped. It must be at least MIN_QUOTE_CHARS long, unless it is the
    event's whole text: "Done!" can be real evidence, "e" never is.
    """
    text = excerpt.strip().strip("…").strip()
    text = re.sub(rf"^\[{re.escape(event.id)}\]\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(rf"^{re.escape(event.kind.value)}:\s*", "", text, flags=re.IGNORECASE)
    text = text.strip().strip("…").strip()
    needle = _norm(text)
    if not needle or (len(needle) < MIN_QUOTE_CHARS and needle != _norm(event.text or "")):
        return None
    if any(needle in _norm(body) for body in (event_body(event), _plain_body(event))):
        return text
    return None


def quote_is_real(excerpt: str, event: RunEvent) -> bool:
    return real_quote(excerpt, event) is not None
