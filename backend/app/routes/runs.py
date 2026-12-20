"""Runs: registration, event ingest, steering and scoring."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.deps import ChangesState, Server
from app.schemas import BridgeCommand, EventsAccepted, FollowUpRequest, Run, RunEvent, ScoreResult

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.post("", dependencies=[ChangesState])
async def register_run(run: Run, server: Server) -> Run:
    before = server.store.runs.get(run.id)
    saved = server.store.register_run(run)
    server.jobs.on_registered(before, saved)
    return saved


@router.get("/{run_id}/events")
async def get_events(run_id: str, server: Server) -> list[RunEvent]:
    """A run's steps so far. `Snapshot` leaves them out because there can be thousands."""
    return server.store.events(run_id)


@router.post("/{run_id}/events", dependencies=[ChangesState])
async def add_events(run_id: str, events: list[RunEvent], server: Server) -> EventsAccepted:
    accepted = server.store.add_events(run_id, events)
    server.jobs.on_events(run_id, accepted)
    return EventsAccepted(accepted=len(accepted))


@router.post("/{run_id}/follow_up", dependencies=[ChangesState])
async def follow_up(run_id: str, body: FollowUpRequest, server: Server) -> BridgeCommand:
    connected = server.bridges.connected(run_id)
    command = server.store.follow_up(run_id, body, bridge_connected=connected)
    server.jobs.resumed(run_id)
    server.bridges.wake(run_id)
    return command


@router.post("/{run_id}/score", dependencies=[ChangesState])
async def score_run(run_id: str, server: Server) -> list[ScoreResult]:
    return await server.jobs.score(run_id)
