"""The bridge's only connection to the board server (SPEC.md section 5).

- `POST {FACTORY_SERVER_URL}/api/runs`              register or update a `Run` (idempotent)
- `POST {FACTORY_SERVER_URL}/api/runs/{id}/events`  `list[RunEvent]` -> `{"accepted": int}`
- `WS   {FACTORY_SERVER_URL as ws}/ws/bridge/{id}`  server -> bridge `BridgeCommand` stream

`FACTORY_SERVER_URL` (default `http://127.0.0.1:8000`) and `FACTORY_TEAMMATE` come from the
environment, loaded from the repo's `.env` when present. The default is IPv4 on purpose: on macOS
`localhost` can resolve to `::1` first, where the server (bound to 0.0.0.0) isn't listening.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
from dotenv import dotenv_values
from pydantic import ValidationError
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from app.schemas import BridgeCommand, Run, RunEvent

log = logging.getLogger("bridge.client")

DEFAULT_SERVER_URL = "http://127.0.0.1:8000"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# Waits between HTTP attempts: len + 1 attempts in total. Tests set these to zero.
RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0, 2.0)
RETRY_STATUSES = frozenset({502, 503, 504})
# Waits between WS reconnects; the last one repeats for as long as the server stays away.
WS_RECONNECT_DELAYS: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0, 10.0)
WS_STABLE_AFTER_S = 5.0  # a connection that lasted this long resets the reconnect backoff


class ServerRejected(Exception):
    """The server answered with an error status (after retries, for 502/503/504)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"server answered {status}: {detail}")
        self.status = status
        self.detail = detail


# --- settings ---


def find_env_file(start: Path) -> Path | None:
    """The nearest `.env` in `start` or one of its parents."""
    for directory in (start, *start.parents):
        candidate = directory / ".env"
        if candidate.is_file():
            return candidate
    return None


def _env_file() -> Path | None:
    return find_env_file(Path(__file__).resolve().parent) or find_env_file(Path.cwd())


def _setting(name: str) -> str | None:
    """`name` from the process environment, else from `.env`. Never copies `.env` into os.environ,
    so the wrapped agent doesn't inherit the team's API keys."""
    value = os.environ.get(name)
    if not value:
        path = _env_file()
        value = dotenv_values(path).get(name) if path is not None else None
    return value.strip() if value and value.strip() else None


def server_url() -> str:
    """`FACTORY_SERVER_URL` without a trailing slash; `http://127.0.0.1:8000` when unset."""
    return (_setting("FACTORY_SERVER_URL") or DEFAULT_SERVER_URL).rstrip("/")


def teammate() -> str | None:
    """`FACTORY_TEAMMATE`, or None when unset."""
    return _setting("FACTORY_TEAMMATE")


def ws_url(base: str, run_id: str) -> str:
    """The bridge WS URL for `run_id` on the server at `base` (http -> ws, https -> wss)."""
    base = base.rstrip("/")
    if base.startswith("https://"):
        base = "wss://" + base.removeprefix("https://")
    elif base.startswith("http://"):
        base = "ws://" + base.removeprefix("http://")
    return f"{base}/ws/bridge/{run_id}"


# --- HTTP ---


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return str(detail if detail is not None else response.text)[:500]


async def _post(path: str, payload: Any, client: httpx.AsyncClient | None) -> Any:
    if client is None:
        async with httpx.AsyncClient(timeout=TIMEOUT) as own:
            return await _post(path, payload, own)
    url = server_url() + path
    for delay in (*RETRY_DELAYS, None):
        try:
            response = await client.post(url, json=payload)
        except httpx.TransportError as error:
            if delay is None:
                raise
            log.warning("POST %s failed (%s); retrying in %.1fs", path, type(error).__name__, delay)
            await asyncio.sleep(delay)
            continue
        if response.status_code in RETRY_STATUSES and delay is not None:
            log.warning("POST %s got %d; retrying in %.1fs", path, response.status_code, delay)
            await asyncio.sleep(delay)
            continue
        if response.is_error:
            raise ServerRejected(response.status_code, _detail(response))
        return response.json()
    raise AssertionError("unreachable")  # pragma: no cover


async def post_run(run: Run, *, client: httpx.AsyncClient | None = None) -> Run:
    """Register or update `run` on the server and return the server's copy.

    Safe to repeat (the bridge re-posts with new token and cost totals). Retries transient
    connection errors a bounded number of times, then raises. `client` is for tests.
    """
    body = await _post("/api/runs", run.model_dump(mode="json"), client)
    return Run.model_validate(body)


async def post_events(run_id: str, events: list[RunEvent], *, client: httpx.AsyncClient | None = None) -> int:
    """Post `events` for `run_id`; return how many the server accepted as new.

    Safe to repeat: the server ignores duplicates by `(run_id, seq)`. Retries transient
    connection errors a bounded number of times, then raises. `client` is for tests.
    """
    payload = [event.model_dump(mode="json") for event in events]
    body = await _post(f"/api/runs/{run_id}/events", payload, client)
    return int(body["accepted"])


# --- WebSocket ---


def _parse_command(message: str | bytes) -> tuple[str | None, BridgeCommand] | None:
    """`(command id, command)`, or None for a message that isn't a `BridgeCommand`.

    Keys the local contract doesn't know (e.g. a newer server's `id`) are dropped before
    validation, so the bridge works with either version of `BridgeCommand`.
    """
    try:
        data = json.loads(message)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        known = {key: value for key, value in data.items() if key in BridgeCommand.model_fields}
        command = BridgeCommand.model_validate(known)
    except (ValueError, ValidationError) as error:
        log.warning("skipping a bridge message that isn't a command: %s", str(error)[:200])
        return None
    command_id = data.get("id")
    return (str(command_id) if command_id is not None else None), command


async def bridge_ws(run_id: str, *, url: str | None = None) -> AsyncIterator[BridgeCommand]:
    """Yield each `BridgeCommand` the server sends for `run_id`, reconnecting after drops.

    Messages that don't parse as `BridgeCommand` are logged and skipped. Ends after a `stop`
    command (which is yielded first). `url` overrides the server URL (tests).

    The server re-sends commands the agent hasn't acted on yet after every reconnect, with the
    same `id`; those are yielded once. Reconnects wait with a capped backoff and never give up:
    the caller cancels this generator when the run ends.
    """
    target = ws_url(url or server_url(), run_id)
    seen: set[str] = set()
    failures = 0
    while True:
        opened_at: float | None = None
        received = False
        try:
            async with connect(target, open_timeout=10) as socket:
                opened_at = time.monotonic()
                if failures:
                    log.info("steering link to the server is back")
                async for message in socket:
                    parsed = _parse_command(message)
                    if parsed is None:
                        continue
                    received = True
                    command_id, command = parsed
                    if command_id is not None:
                        if command_id in seen:
                            continue
                        seen.add(command_id)
                    yield command
                    if command.type == "stop":
                        return
        except (OSError, TimeoutError, ConnectionClosed, InvalidHandshake) as error:
            reason = f"{type(error).__name__}: {str(error)[:200]}"
        else:
            reason = "closed by the server"
        stable = opened_at is not None and (received or time.monotonic() - opened_at >= WS_STABLE_AFTER_S)
        failures = 0 if stable else failures + 1
        delay = WS_RECONNECT_DELAYS[min(failures, len(WS_RECONNECT_DELAYS) - 1)]
        if failures <= 1 or failures % 10 == 0:
            log.warning("steering link dropped (%s); reconnecting in %.1fs", reason, delay)
        await asyncio.sleep(delay)
