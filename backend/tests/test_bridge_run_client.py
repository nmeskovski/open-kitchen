"""bridge.client: HTTP posts with bounded retries, and the steering WebSocket with reconnects."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
from websockets.asyncio.server import serve

from app.schemas import EventKind, Harness, Run, RunEvent, RunMode, RunStatus
from bridge import client

NOW = datetime(2026, 12, 18, 14, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch, tmp_path):
    monkeypatch.delenv("FACTORY_SERVER_URL", raising=False)
    monkeypatch.delenv("FACTORY_TEAMMATE", raising=False)
    monkeypatch.setattr(client, "_env_file", lambda: None)
    monkeypatch.setattr(client, "RETRY_DELAYS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(client, "WS_RECONNECT_DELAYS", (0.01, 0.02))


def _run() -> Run:
    return Run(
        id="cc-abc",
        teammate_id="dime",
        harness=Harness.CLAUDE_CODE,
        mode=RunMode.LIVE_BRIDGE,
        steerable=True,
        title="Add a health endpoint",
        status=RunStatus.RUNNING,
        started_at=NOW,
    )


def _event(seq: int) -> RunEvent:
    return RunEvent(id=f"cc-abc-{seq}", run_id="cc-abc", seq=seq, ts=NOW, kind=EventKind.PROMPT, text="hi")


# --- settings ---


def test_server_url_defaults_to_ipv4_loopback():
    # Not `localhost`: on macOS it can resolve to ::1, where the server (0.0.0.0) isn't listening.
    assert client.server_url() == "http://127.0.0.1:8000"


def test_an_empty_server_url_in_env_falls_back_to_the_default(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("FACTORY_SERVER_URL=\n")
    monkeypatch.setattr(client, "_env_file", lambda: env)
    monkeypatch.setenv("FACTORY_SERVER_URL", "  ")
    assert client.server_url() == "http://127.0.0.1:8000"


def test_server_url_strips_trailing_slash(monkeypatch):
    monkeypatch.setenv("FACTORY_SERVER_URL", "http://10.0.0.5:8000/")
    assert client.server_url() == "http://10.0.0.5:8000"


def test_teammate_is_none_when_unset_or_empty(monkeypatch):
    assert client.teammate() is None
    monkeypatch.setenv("FACTORY_TEAMMATE", "")
    assert client.teammate() is None
    monkeypatch.setenv("FACTORY_TEAMMATE", "dime")
    assert client.teammate() == "dime"


def test_settings_fall_back_to_the_env_file(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("FACTORY_TEAMMATE=jakov\nFACTORY_SERVER_URL=http://192.168.1.9:8000\n")
    monkeypatch.setattr(client, "_env_file", lambda: env_file)
    assert client.teammate() == "jakov"
    assert client.server_url() == "http://192.168.1.9:8000"
    monkeypatch.setenv("FACTORY_TEAMMATE", "dime")
    assert client.teammate() == "dime", "the process environment wins over .env"


def test_env_file_is_found_by_walking_up(tmp_path):
    (tmp_path / ".env").write_text("X=1\n")
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    assert client.find_env_file(nested) == tmp_path / ".env"
    assert client.find_env_file(tmp_path / "a") == tmp_path / ".env"


def test_ws_url_converts_the_scheme():
    assert client.ws_url("http://localhost:8000", "r1") == "ws://localhost:8000/ws/bridge/r1"
    assert client.ws_url("https://abc.trycloudflare.com/", "r1") == "wss://abc.trycloudflare.com/ws/bridge/r1"


# --- HTTP ---


def _mock(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_post_run_sends_the_run_and_returns_the_servers_copy():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        body["task_id"] = "task-from-server"
        return httpx.Response(200, json=body)

    async with _mock(handler) as http:
        saved = await client.post_run(_run(), client=http)

    assert seen[0].method == "POST"
    assert str(seen[0].url) == "http://127.0.0.1:8000/api/runs"
    assert json.loads(seen[0].content)["id"] == "cc-abc"
    assert saved.task_id == "task-from-server"


async def test_post_events_returns_the_accepted_count():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/runs/cc-abc/events"
        assert [e["seq"] for e in json.loads(request.content)] == [0, 1]
        return httpx.Response(200, json={"accepted": 2})

    async with _mock(handler) as http:
        assert await client.post_events("cc-abc", [_event(0), _event(1)], client=http) == 2


async def test_transient_connection_errors_are_retried():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json={"accepted": 1})

    async with _mock(handler) as http:
        assert await client.post_events("cc-abc", [_event(0)], client=http) == 1
    assert calls == 3


async def test_retries_are_bounded():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("connection refused", request=request)

    async with _mock(handler) as http:
        with pytest.raises(httpx.ConnectError):
            await client.post_events("cc-abc", [_event(0)], client=http)
    assert calls == len(client.RETRY_DELAYS) + 1


async def test_server_unavailable_is_retried():
    responses = iter([httpx.Response(503), httpx.Response(200, json={"accepted": 0})])
    async with _mock(lambda request: next(responses)) as http:
        assert await client.post_events("cc-abc", [_event(0)], client=http) == 0


async def test_a_rejected_request_raises_at_once_with_the_servers_reason():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, json={"detail": "no teammate 'zed'"})

    async with _mock(handler) as http:
        with pytest.raises(client.ServerRejected, match="no teammate 'zed'") as info:
            await client.post_run(_run(), client=http)
    assert info.value.status == 404
    assert calls == 1


# --- WebSocket ---


async def test_bridge_ws_yields_commands_reconnects_dedupes_and_ends_after_stop():
    connections = 0

    async def handler(socket):
        nonlocal connections
        connections += 1
        assert socket.request.path == "/ws/bridge/cc-abc"
        if connections == 1:
            await socket.send(
                json.dumps({"id": "c1", "type": "answer", "text": "use sqlite", "by": "nikola"})
            )
            await socket.send("not json")
            await socket.send(json.dumps({"type": "teleport"}))
            return  # drop the connection: the bridge must reconnect
        # The server re-sends unconfirmed commands after a reconnect, with the same id.
        await socket.send(json.dumps({"id": "c1", "type": "answer", "text": "use sqlite", "by": "nikola"}))
        await socket.send(json.dumps({"id": "c2", "type": "follow_up", "text": "add a test"}))
        await socket.send(json.dumps({"id": "c3", "type": "stop"}))
        await socket.send(json.dumps({"id": "c4", "type": "follow_up", "text": "never seen"}))
        await asyncio.sleep(0.3)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        commands = [command async for command in client.bridge_ws("cc-abc", url=f"http://127.0.0.1:{port}")]

    assert [(c.type, c.text) for c in commands] == [
        ("answer", "use sqlite"),
        ("follow_up", "add a test"),
        ("stop", ""),
    ]
    assert commands[0].by == "nikola"
    assert connections == 2


async def test_bridge_ws_keeps_retrying_while_the_server_is_down():
    import socket as stdlib_socket

    probe = stdlib_socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    async def consume() -> list[str]:
        return [c.type async for c in client.bridge_ws("cc-abc", url=f"http://127.0.0.1:{port}")]

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.1)  # several failed attempts while nothing listens

    async def handler(socket):
        await socket.send(json.dumps({"id": "s1", "type": "stop"}))
        await asyncio.sleep(0.3)

    async with serve(handler, "127.0.0.1", port):
        assert await asyncio.wait_for(task, 5) == ["stop"]
