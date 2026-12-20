"""The Software Factory board server.

    cd backend && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000

It also serves the board from `frontend/out` at `/` once `pnpm build` has made it
(`scripts/start.sh` does both), so one port carries the UI, `/api` and `/ws`.

Environment: `FACTORY_MODE=replay` plays `data/replay/demo.jsonl` instead of going live.
`FACTORY_RECORD=<path>` records the live stream into such a file; a relative path starts at
the repo root. `FACTORY_DATA_DIR` moves the saved state.

There is no auth: run it on a trusted network only (ADR 0001).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.factory_git import FactoryGitError
from app.replay import Recorder, load_recording, play
from app.routes import board, improve, runs, sockets
from app.routes.deps import Services
from app.routes.jobs import Collaborators, Jobs, Unavailable, UpstreamFailed, load_collaborators
from app.schemas import BridgeCommand, WsMessage
from app.state import Conflict, Invalid, NotFound, Store
from app.ws import BridgeLinks, Hub

REPO_ROOT = Path(__file__).resolve().parents[2]

STATUS_FOR_ERROR: dict[type[Exception], int] = {
    NotFound: 404,
    Conflict: 409,
    Invalid: 422,
    UpstreamFailed: 502,
    FactoryGitError: 502,
    Unavailable: 503,
}


@dataclass(frozen=True)
class Settings:
    data_dir: Path = REPO_ROOT / "data"
    repo: Path = REPO_ROOT
    replay_file: Path | None = None  # set: Replay Mode
    record_file: Path | None = None
    settle_s: float = 1.0
    collaborators: Collaborators | None = None  # None: whichever modules have landed

    @classmethod
    def from_env(cls) -> Settings:
        mode = os.environ.get("FACTORY_MODE") or "live"
        if mode not in {"live", "replay"}:
            raise ValueError(f"FACTORY_MODE must be live or replay, not {mode!r}")
        record = os.environ.get("FACTORY_RECORD")
        return cls(
            data_dir=Path(os.environ.get("FACTORY_DATA_DIR") or REPO_ROOT / "data"),
            replay_file=REPO_ROOT / "data/replay/demo.jsonl" if mode == "replay" else None,
            record_file=REPO_ROOT / record if record else None,
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """`settings=None` reads `.env` and the environment when the server starts."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(level=logging.INFO)
        config = settings
        if config is None:
            load_dotenv(REPO_ROOT / ".env")
            config = Settings.from_env()
        async with _running(app, config):
            yield

    app = FastAPI(title="Software Factory board", version="0.1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    for error_type, status_code in STATUS_FOR_ERROR.items():
        app.add_exception_handler(error_type, _error_handler(status_code))
    for module in (board, runs, improve, sockets):
        app.include_router(module.router)
    _document_socket_messages(app)
    # Last, so /api and /ws match first. Without a build the server runs API-only.
    site = (settings.repo if settings else REPO_ROOT) / "frontend" / "out"
    if site.is_dir():

        @app.api_route(
            "/api/{rest:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"], include_in_schema=False
        )
        async def no_such_api(rest: str) -> JSONResponse:
            """Keep API misses JSON instead of the board's 404 page."""
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        app.mount("/", StaticFiles(directory=site, html=True), name="board")
    return app


@asynccontextmanager
async def _running(app: FastAPI, config: Settings) -> AsyncIterator[None]:
    hub = Hub()
    recorder: Recorder | None = None

    def publish(message: WsMessage) -> None:
        hub.publish(message)
        if recorder is not None:
            recorder.record(message)

    recording = load_recording(config.replay_file) if config.replay_file else None
    store = Store(publish, data_dir=None if recording else config.data_dir)
    jobs = Jobs(
        store,
        config.collaborators or load_collaborators(),
        factory_dir=config.repo / "factory",
        settle_s=config.settle_s,
    )
    app.state.services = Services(
        store=store, hub=hub, bridges=BridgeLinks(store), jobs=jobs, repo=config.repo
    )
    playing: asyncio.Task[None] | None = None
    if recording is not None:
        store.start_replay(recording.snapshot, recording.events)
        playing = asyncio.create_task(play(recording, store.replay))
    else:
        if config.record_file is not None:
            recorder = Recorder(config.record_file, store.snapshot(), store.all_events())
        jobs.resume()
    try:
        yield
    finally:
        if playing is not None:
            playing.cancel()
            await asyncio.gather(playing, return_exceptions=True)
        await jobs.close()
        if recorder is not None:
            recorder.close()


def _error_handler(status_code: int):
    async def handle(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=status_code)

    return handle


def _document_socket_messages(app: FastAPI) -> None:
    """Put the WebSocket messages in the OpenAPI document, so the frontend gets their types."""

    @app.webhooks.post("ws-message")
    def ws_message(body: WsMessage) -> None:
        """Server to browser, over `/ws`."""

    @app.webhooks.post("bridge-command")
    def bridge_command(body: BridgeCommand) -> None:
        """Server to bridge, over `/ws/bridge/{run_id}`."""


app = create_app()
