"""Snapshot, tasks, questions and sticky notes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel

from app.replay import playback_session, restart
from app.routes.deps import ChangesState, Server
from app.schemas import AnswerRequest, NoteCreate, Question, Snapshot, StickyNote, Task, TaskCreate, TaskPatch


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with playback_session(app.state.services.store):
        yield


router = APIRouter(tags=["board"], lifespan=_lifespan)


class Health(BaseModel):
    status: str
    mode: str
    runs: int
    tasks: int
    scores: int
    proposals: int
    grok_spend_usd: float
    ui_built: bool


@router.get("/health")
@router.get("/api/health")
async def health(server: Server) -> Health:
    store = server.store
    return Health(
        status="ok",
        mode=store.mode,
        runs=len(store.runs),
        tasks=len(store.tasks),
        scores=len(store.scores),
        proposals=len(store.proposals),
        grok_spend_usd=store.spend_usd,
        ui_built=(server.repo / "frontend" / "out" / "index.html").is_file(),
    )


@router.post("/api/replay/restart")
async def restart_replay(server: Server) -> Snapshot:
    return restart(server.store, server.hub.publish)


@router.get("/api/snapshot")
async def get_snapshot(server: Server) -> Snapshot:
    return server.store.snapshot()


@router.post("/api/tasks", dependencies=[ChangesState])
async def create_task(body: TaskCreate, server: Server) -> Task:
    return server.store.create_task(body)


@router.patch("/api/tasks/{task_id}", dependencies=[ChangesState])
async def patch_task(task_id: str, body: TaskPatch, server: Server) -> Task:
    return server.store.patch_task(task_id, body)


@router.post("/api/questions/{question_id}/answer", dependencies=[ChangesState])
async def answer_question(question_id: str, body: AnswerRequest, server: Server) -> Question:
    question = server.store.answer(question_id, body)
    server.bridges.wake(question.run_id)
    return question


@router.post("/api/notes", dependencies=[ChangesState])
async def create_note(body: NoteCreate, server: Server) -> StickyNote:
    return server.store.create_note(body)


@router.post("/api/notes/{note_id}/seen", dependencies=[ChangesState])
async def mark_note_seen(note_id: str, server: Server) -> StickyNote:
    return server.store.mark_note_seen(note_id)
