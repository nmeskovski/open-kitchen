"""WebSockets: `/ws` for browsers, `/ws/bridge/{run_id}` for steering one agent."""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.routes.deps import Server
from app.schemas import WsMessage

router = APIRouter()


@router.websocket("/ws")
async def board(socket: WebSocket, server: Server, teammate: str | None = None) -> None:
    """Sends the snapshot, then every upsert. Anything the browser sends is a heartbeat."""
    await socket.accept()
    store = server.store
    teammate = teammate or None
    if teammate is not None and teammate not in store.teammates:
        await socket.close(status.WS_1008_POLICY_VIOLATION, f"no teammate {teammate[:64]!r}")
        return
    if store.mode == "replay":
        teammate = None  # presence comes from the recording
    if teammate is not None:
        store.connected(teammate)
    # No await between these two lines, so the browser misses no change and sees none twice.
    queue = server.hub.join()
    snapshot = WsMessage(type="snapshot", data=store.snapshot().model_dump(mode="json"))

    async def send() -> None:
        await socket.send_text(snapshot.model_dump_json())
        while (text := await queue.get()) is not None:
            await socket.send_text(text)
        await socket.close(status.WS_1013_TRY_AGAIN_LATER)

    async def receive() -> None:
        while (await socket.receive())["type"] != "websocket.disconnect":
            if teammate is not None:
                store.heartbeat(teammate)

    try:
        await _until_first(send, receive)
    finally:
        server.hub.leave(queue)
        if teammate is not None:
            store.disconnected(teammate)


@router.websocket("/ws/bridge/{run_id}")
async def bridge(socket: WebSocket, server: Server, run_id: str) -> None:
    """Sends `BridgeCommand`s, starting with any that waited for this bridge to connect."""
    await socket.accept()
    if run_id not in server.store.runs:
        await socket.close(status.WS_1008_POLICY_VIOLATION, "register the run first: POST /api/runs")
        return

    async def send() -> None:
        await server.bridges.pump(run_id, socket)
        await socket.close(status.WS_1000_NORMAL_CLOSURE, "a newer bridge connected for this run")

    async def receive() -> None:
        while (await socket.receive())["type"] != "websocket.disconnect":
            pass

    await _until_first(send, receive)


async def _until_first(*sides: Callable[[], Awaitable[None]]) -> None:
    """Run until one side ends (usually a disconnect), then stop the other."""
    async with anyio.create_task_group() as group:

        async def run(side: Callable[[], Awaitable[None]]) -> None:
            with contextlib.suppress(WebSocketDisconnect):
                await side()
            group.cancel_scope.cancel()

        for side in sides:
            group.start_soon(run, side)
