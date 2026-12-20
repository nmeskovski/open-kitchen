"""Live connections: one queue per browser, one link per bridged run."""

from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

from app.schemas import WsMessage
from app.state import Store

log = logging.getLogger(__name__)

# A browser this far behind is dropped; it reconnects and starts from a fresh snapshot.
MAX_QUEUED_MESSAGES = 20_000


class Hub:
    """Fans each message out to every browser. A slow browser never delays the others."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[str | None]] = set()

    def join(self) -> asyncio.Queue[str | None]:
        """Messages for one browser, in order. `None` means: close this connection."""
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._queues.add(queue)
        return queue

    def leave(self, queue: asyncio.Queue[str | None]) -> None:
        self._queues.discard(queue)

    def publish(self, message: WsMessage) -> None:
        text = message.model_dump_json()
        for queue in list(self._queues):
            queue.put_nowait(text)
            if queue.qsize() > MAX_QUEUED_MESSAGES:
                log.warning("dropping a browser that fell %d messages behind", queue.qsize())
                self.leave(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)


class BridgeLinks:
    """Delivers each run's pending commands to its bridge, in order and at least once."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._links: dict[str, asyncio.Event] = {}

    def connected(self, run_id: str) -> bool:
        return run_id in self._links

    def wake(self, run_id: str) -> None:
        if run_id in self._links:
            self._links[run_id].set()

    async def pump(self, run_id: str, socket: WebSocket) -> None:
        """Send commands until a newer connection for the same run takes over."""
        wake = asyncio.Event()
        replaced = self._links.get(run_id)
        self._links[run_id] = wake
        self._store.bridge_connected(run_id)
        if replaced is not None:
            replaced.set()
        try:
            while self._links.get(run_id) is wake:
                wake.clear()
                command = self._store.next_command(run_id)
                if command is None:
                    await wake.wait()
                else:
                    await socket.send_text(command.model_dump_json())
        finally:
            if self._links.get(run_id) is wake:
                del self._links[run_id]
