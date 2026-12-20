"""The one door to xAI. Every Grok call in the backend goes through `respond`.

- xAI Responses API at https://api.x.ai/v1, models grok-4.7 and grok-4.3 only.
- Langfuse tracing when LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are set.
- A hard spend cap: each call reserves its `max_usd` against GROK_SPEND_CAP_USD before it
  runs, and its output tokens are capped so it cannot cost more than `max_usd`.
- A spend ledger in memory, appended to data/spend.jsonl so a restart keeps the total.
  A call that was sent but whose cost we never learned is booked at its full `max_usd`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import openai
from dotenv import load_dotenv
from pydantic import BaseModel

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env", override=False)

XAI_BASE_URL = "https://api.x.ai/v1"
GrokModel = Literal["grok-4.7", "grok-4.3"]

# USD per 1M tokens: (input, cached input, output). Reasoning tokens bill as output.
PRICES: dict[str, tuple[float, float, float]] = {
    "grok-4.7": (2.00, 0.50, 6.00),
    "grok-4.3": (1.25, 0.20, 2.50),
}
LONG_CONTEXT_TOKENS = 200_000  # at or above this prompt size xAI bills every token at 2x
LONG_CONTEXT_FACTOR = 2.0
DEFAULT_CAP_USD = 10.0
CHARS_PER_TOKEN = 2  # conservative: JSON, paths and ids tokenise at ~2-4 chars per token
MIN_OUTPUT_TOKENS = 256


class SpendCapReached(RuntimeError):
    """Raised before a call that could take total spend past a cap. No call was made."""


class BudgetTooSmall(ValueError):
    """The prompt alone would use up the call's max_usd. No call was made."""


class GrokCallFailed(RuntimeError):
    """The request was sent but no usable response came back. Booked at `cost_usd`."""

    def __init__(self, message: str, cost_usd: float) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd


class ToolCall(BaseModel):
    call_id: str
    name: str
    arguments: str  # raw JSON from the model; the caller parses it into its own typed model


class GrokResult(BaseModel):
    model: str
    response_id: str
    text: str
    tool_calls: list[ToolCall]
    tokens_in: int
    tokens_cached: int
    tokens_out: int
    cost_usd: float


def _factor(prompt_tokens: int) -> float:
    return LONG_CONTEXT_FACTOR if prompt_tokens >= LONG_CONTEXT_TOKENS else 1.0


def cost_usd(model: str, tokens_in: int, tokens_cached: int, tokens_out: int) -> float:
    p_in, p_cached, p_out = PRICES[model]
    usd = ((tokens_in - tokens_cached) * p_in + tokens_cached * p_cached + tokens_out * p_out) / 1e6
    return usd * _factor(tokens_in)


class Ledger:
    """Spend plus in-flight reservations against a cap.

    With a `path`, every settled call is appended to that JSONL file, and the file is re-read
    before each reservation: a restart keeps the total, and two processes in one checkout (the
    server and a script) both count each other's calls. A call whose line could not be written
    is still counted, from memory.
    """

    def __init__(self, path: Path | None, cap_usd: float) -> None:
        self.path = path
        self.cap_usd = cap_usd
        self.reserved_usd = 0.0
        self._lock = asyncio.Lock()
        self.calls: list[dict[str, Any]] = []
        self._unsaved: list[dict[str, Any]] = []
        self._load()

    @property
    def spent_usd(self) -> float:
        return sum(c["cost_usd"] for c in self.calls)

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        saved = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(json.JSONDecodeError):  # a line torn by a crash mid-write
                saved.append(json.loads(line))
        self.calls = [c for c in saved if isinstance(c, dict) and "cost_usd" in c] + self._unsaved

    async def reserve(self, usd: float) -> None:
        async with self._lock:
            self._load()
            if self.spent_usd + self.reserved_usd + usd > self.cap_usd:
                raise SpendCapReached(
                    f"spend ${self.spent_usd:.4f} + reserved ${self.reserved_usd:.4f} "
                    f"+ this call ${usd:.4f} would pass the ${self.cap_usd:.2f} cap"
                )
            self.reserved_usd += usd

    async def settle(self, reserved_usd: float, entry: dict[str, Any] | None) -> None:
        """Release a reservation and record what the call really cost (None: nothing was sent)."""
        async with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - reserved_usd)
            if entry is None:
                return
            self.calls.append(entry)
            if self.path is None:
                return
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
            except OSError:
                # Never turn a paid result into an error; keep counting the call from memory.
                log.exception("could not write %s; the call is still counted", self.path)
                self._unsaved.append(entry)


_ledger: Ledger | None = None
_sdk: Any = None


def ledger() -> Ledger:
    global _ledger
    if _ledger is None:
        cap = float(os.environ.get("GROK_SPEND_CAP_USD", DEFAULT_CAP_USD))
        _ledger = Ledger(REPO_ROOT / "data" / "spend.jsonl", cap)
    return _ledger


def current_spend_usd() -> float:
    return ledger().spent_usd


def langfuse_enabled() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def _make_sdk() -> Any:
    api_key = os.environ.get("XAI_API_KEY")
    if api_key:
        if langfuse_enabled():
            from langfuse.openai import AsyncOpenAI
        else:
            from openai import AsyncOpenAI
        # No SDK retries: a retried attempt may be billed, but only the last one would reach the ledger.
        return AsyncOpenAI(api_key=api_key, base_url=XAI_BASE_URL, timeout=120, max_retries=0)
    from app.grok.cli_transport import GrokCliClient, find_grok_binary

    cli_path = find_grok_binary()
    if cli_path is not None:
        log.info("XAI_API_KEY is not set; using sandboxed Grok Build CLI (%s)", cli_path)
        return GrokCliClient(binary=cli_path)
    raise RuntimeError(
        "XAI_API_KEY is not set and the `grok` CLI was not found (checked PATH and ~/.local/bin); "
        "add XAI_API_KEY to .env or install and sign in to the Grok Build CLI"
    )


def _sdk_client() -> Any:
    global _sdk
    if _sdk is None:
        _sdk = _make_sdk()
    return _sdk


def _max_output_tokens(model: str, prompt: list[Any], prior_tokens: int, max_usd: float) -> int:
    """Output tokens that fit in `max_usd` after the prompt, priced as if nothing were cached.

    ASCII is counted at CHARS_PER_TOKEN; every other character as a whole token (CJK is ~1).
    """
    p_in, _, p_out = PRICES[model]
    text = "".join(json.dumps(part, ensure_ascii=False, default=str) for part in prompt)
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    prompt_tokens = math.ceil((len(text) - non_ascii) / CHARS_PER_TOKEN) + non_ascii + prior_tokens
    factor = _factor(prompt_tokens)
    input_usd = prompt_tokens * p_in * factor / 1e6
    tokens = int((max_usd - input_usd) * 1e6 / (p_out * factor))
    if tokens < MIN_OUTPUT_TOKENS:
        raise BudgetTooSmall(f"prompt alone (~${input_usd:.4f}) leaves no output budget in ${max_usd:.4f}")
    return tokens


def _parse(model: str, response: Any) -> GrokResult:
    usage = response.usage
    if usage is None:
        raise ValueError(f"response {response.id} has no usage (status {response.status})")
    details = getattr(usage, "input_tokens_details", None)
    tokens_cached = getattr(details, "cached_tokens", 0) or 0
    calls = [
        ToolCall(call_id=item.call_id, name=item.name, arguments=item.arguments)
        for item in response.output
        if item.type == "function_call"
    ]
    return GrokResult(
        model=model,
        response_id=response.id,
        text=response.output_text or "",
        tool_calls=calls,
        tokens_in=usage.input_tokens,
        tokens_cached=tokens_cached,
        tokens_out=usage.output_tokens,
        cost_usd=cost_usd(model, usage.input_tokens, tokens_cached, usage.output_tokens),
    )


async def respond(
    model: GrokModel,
    input: str | list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    max_usd: float,
    instructions: str | None = None,
    json_schema: dict[str, Any] | None = None,
    previous_response_id: str | None = None,
    reasoning: dict[str, Any] | None = None,
    prior_tokens: int = 0,
    purpose: str = "grok",
) -> GrokResult:
    """One Responses API call, capped at `max_usd` and counted against the global cap.

    `json_schema` asks for structured output ({"name": ..., "schema": ...}); the caller still
    parses `text` into its Pydantic type. `previous_response_id` continues a tool loop; pass the
    previous turn's tokens_in + tokens_out as `prior_tokens`, since xAI bills that context again.

    Raises without booking: ValueError, BudgetTooSmall, SpendCapReached, RuntimeError (no key),
    openai.APIStatusError for 4xx/429. Anything else after sending: GrokCallFailed, booked at
    `max_usd`; a cancelled call is booked at `max_usd` too.
    """
    if model not in PRICES:
        raise ValueError(f"model {model!r} is not allowed; use grok-4.7 or grok-4.3")
    text_format = {"format": {"type": "json_schema", "strict": True, **json_schema}} if json_schema else None
    max_output_tokens = _max_output_tokens(
        model, [input, tools or [], instructions or "", text_format or {}], prior_tokens, max_usd
    )
    kwargs: dict[str, Any] = {"model": model, "input": input, "max_output_tokens": max_output_tokens}
    if instructions:
        kwargs["instructions"] = instructions
    if tools:
        kwargs["tools"] = tools
        kwargs["parallel_tool_calls"] = False
    if text_format:
        kwargs["text"] = text_format
    if previous_response_id:
        kwargs["previous_response_id"] = previous_response_id
    if reasoning:
        kwargs["reasoning"] = reasoning
    if langfuse_enabled():
        kwargs["name"] = purpose

    sdk = _sdk_client()  # before reserving: a missing key is not a call
    book = ledger()
    await book.reserve(max_usd)
    entry: dict[str, Any] | None = None
    try:
        try:
            response = await sdk.responses.create(**kwargs)
            result = _parse(model, response)
        except openai.APIStatusError as exc:
            if exc.status_code < 500:
                raise  # xAI refused the request (4xx, 429): not billed, not booked
            entry = _entry(model, purpose, None, 0, 0, 0, max_usd, error=type(exc).__name__)
            raise GrokCallFailed(f"{purpose} call failed after sending: {exc}", max_usd) from exc
        except Exception as exc:
            # Sent, maybe billed, cost unknown: dropped connection, timeout, unparseable reply.
            # APIConnectionError also covers a request that never left; overcounting is the safe side.
            entry = _entry(model, purpose, None, 0, 0, 0, max_usd, error=type(exc).__name__)
            raise GrokCallFailed(f"{purpose} call failed after sending: {exc}", max_usd) from exc
        except asyncio.CancelledError:
            entry = _entry(model, purpose, None, 0, 0, 0, max_usd, error="cancelled")
            raise
        entry = _entry(
            model,
            purpose,
            result.response_id,
            result.tokens_in,
            result.tokens_cached,
            result.tokens_out,
            result.cost_usd,
        )
        return result
    finally:
        await book.settle(max_usd, entry)


def _entry(
    model: str,
    purpose: str,
    response_id: str | None,
    tokens_in: int,
    tokens_cached: int,
    tokens_out: int,
    usd: float,
    error: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(),
        "model": model,
        "purpose": purpose,
        "response_id": response_id,
        "tokens_in": tokens_in,
        "tokens_cached": tokens_cached,
        "tokens_out": tokens_out,
        "cost_usd": usd,
    }
    if error:
        entry["error"] = error
    return entry
