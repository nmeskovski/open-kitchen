"""One plain-English line per run, written by grok-4.7, shown on the board card."""

from __future__ import annotations

from app.grok import client
from app.grok.transcript import render_run
from app.schemas import Run, RunEvent

MODEL: client.GrokModel = "grok-4.7"
MAX_LEN = 90
MAX_USD = 0.03
TRANSCRIPT_CHARS = 6_000  # fits $0.03 even if every character is non-ASCII

INSTRUCTIONS = (
    "You watch a teammate's coding agent. Write ONE line, at most 80 characters, plain English, "
    "present tense, saying what the agent is doing or did and where it stands "
    "(for example: 'Adding the spend cap to the Grok client; tests pass'). "
    "No quotes, no markdown, no run id, no preamble. Never repeat secrets."
)


def clean_line(text: str) -> str:
    """Parse the model's reply into one card line, or raise ValueError."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        raise ValueError("empty summary")
    line = lines[0].strip("\"'`*").strip()
    line = line.removeprefix("Summary:").strip()
    if not line:
        raise ValueError("empty summary")
    if len(line) > MAX_LEN:
        line = line[: MAX_LEN - 1].rstrip() + "…"
    return line


async def summarize_run(run: Run, events: list[RunEvent]) -> str:
    result = await client.respond(
        MODEL,
        render_run(run, events, TRANSCRIPT_CHARS),
        instructions=INSTRUCTIONS,
        max_usd=MAX_USD,
        purpose="summarize_run",
    )
    return clean_line(result.text)
