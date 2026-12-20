"""Self-improvement: the optimizer, its proposals, and the factory they change."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from app import factory_git
from app.routes.deps import ChangesState, Server
from app.schemas import FactoryFiles, Proposal

router = APIRouter(prefix="/api", tags=["self-improvement"])


@router.post("/optimizer/run", dependencies=[ChangesState])
async def run_optimizer(server: Server) -> Proposal:
    """Returns a `drafting` proposal at once; the fix and its PR arrive over the WebSocket."""
    return server.jobs.optimize()


@router.post("/proposals/{proposal_id}/apply", dependencies=[ChangesState])
async def apply_proposal(proposal_id: str, server: Server) -> Proposal:
    return await server.jobs.apply(proposal_id)


@router.get("/factory")
async def get_factory(server: Server) -> FactoryFiles:
    files = await asyncio.to_thread(factory_git.list_factory_files, repo=server.repo)
    return FactoryFiles(files=files)
