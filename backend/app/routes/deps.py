"""What every endpoint can reach, built once when the server starts (`app.main`)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends
from starlette.requests import HTTPConnection

from app.routes.jobs import Jobs
from app.state import Conflict, Store
from app.ws import BridgeLinks, Hub


@dataclass(frozen=True)
class Services:
    store: Store
    hub: Hub
    bridges: BridgeLinks
    jobs: Jobs
    repo: Path


def _services(connection: HTTPConnection) -> Services:
    return connection.app.state.services


Server = Annotated[Services, Depends(_services)]


def _writable(server: Server) -> None:
    if server.store.mode == "replay":
        raise Conflict("Replay Mode is view only: this is a recording")


ChangesState = Depends(_writable)
