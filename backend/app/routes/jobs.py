"""Background work on runs: summaries, scores, and the optimizer's path to a PR.

The Grok and scorer modules belong to teammates. They are looked up by name, so the server
runs without them and picks them up on the next start once they land.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app import factory_git
from app.schemas import Cluster, EventKind, Proposal, Run, RunEvent, RunMode, RunStatus, ScoreResult
from app.state import Conflict, Store, new_id, now

log = logging.getLogger(__name__)

JOB_TIMEOUT_S = 120
OPTIMIZER_TIMEOUT_S = 300
PR_FAILED = "\n\nPR creation failed: "


class Unavailable(Exception):
    """A module this action needs hasn't landed yet (503)."""


class UpstreamFailed(Exception):
    """A scorer failed; the message says how (502)."""


@dataclass(frozen=True)
class Collaborators:
    open_pr: Callable[[Proposal], Proposal]
    merge_pr: Callable[[Proposal], Proposal]
    score_run: Callable[[Run, list[RunEvent]], Awaitable[list[ScoreResult]]] | None = None
    summarize_run: Callable[[Run, list[RunEvent]], Awaitable[str]] | None = None
    run_optimizer: (
        Callable[
            [list[Run], dict[str, list[RunEvent]], list[ScoreResult], Path],
            Awaitable[tuple[Cluster, Proposal]],
        ]
        | None
    ) = None
    current_spend_usd: Callable[[], float] | None = None


def load_collaborators() -> Collaborators:
    return Collaborators(
        open_pr=factory_git.open_pr,
        merge_pr=factory_git.merge_pr,
        score_run=_optional("app.scorers", "score_run"),
        summarize_run=_optional("app.grok.summarize", "summarize_run"),
        run_optimizer=_optional("app.optimizer", "run_optimizer"),
        current_spend_usd=_optional("app.grok.client", "current_spend_usd"),
    )


def _optional(module: str, name: str) -> Any:
    try:
        return getattr(importlib.import_module(module), name)
    except ModuleNotFoundError as error:
        # One of our own modules hasn't landed. A missing third-party package is a real fault.
        if error.name is None or not error.name.startswith("app."):
            raise
    except AttributeError:
        pass
    log.warning("%s.%s hasn't landed yet; continuing without it", module, name)
    return None


class Jobs:
    def __init__(
        self, store: Store, collaborators: Collaborators, factory_dir: Path, settle_s: float = 1.0
    ) -> None:
        self._store = store
        self._with = collaborators
        self._factory_dir = factory_dir
        self._settle_s = settle_s  # a run counts as finished after this long without new events
        self._tasks: set[asyncio.Task[None]] = set()
        self._settling: dict[str, asyncio.Task[None]] = {}
        self._score_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._summary_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._grok_slots = asyncio.Semaphore(4)  # a backfill finishes dozens of runs at once
        self._optimizing = False
        self._applying: set[str] = set()
        self._refresh_spend()

    def resume(self) -> None:
        """Finish the runs that ended just before the last shutdown, or before the scorers landed."""
        scored = {score.run_id for score in self._store.scores.values()}
        for run in self._store.runs.values():
            finished = run.mode is RunMode.BACKFILL or run.status is RunStatus.DONE
            if self._with.score_run and finished and run.id not in scored and self._store.events(run.id):
                self._settle(run.id)

    def on_events(self, run_id: str, accepted: list[RunEvent]) -> None:
        """React to newly ingested events. A retry that added nothing costs nothing."""
        if not accepted:
            return
        run = self._store.run(run_id)
        kinds = {event.kind for event in accepted}
        if run.mode is RunMode.BACKFILL:
            self._settle(run_id)
            return
        if run.status is not RunStatus.DONE:
            self.resumed(run_id)
        elif EventKind.DONE in kinds or run_id in self._settling:
            self._settle(run_id)
        if EventKind.PROMPT in kinds and run.summary is None and run_id not in self._settling:
            self._spawn(self._summarize(run_id))

    def on_registered(self, before: Run | None, run: Run) -> None:
        """A bridge may finish its run by re-posting it instead of sending a `done` event."""
        finished = run.status is RunStatus.DONE and (before is None or before.status is not RunStatus.DONE)
        if run.mode is RunMode.LIVE_BRIDGE and finished:
            self._settle(run.id)

    def resumed(self, run_id: str) -> None:
        """The run goes on after its `done`, so don't summarise and score it yet."""
        if (waiting := self._settling.pop(run_id, None)) is not None:
            waiting.cancel()

    async def score(self, run_id: str) -> list[ScoreResult]:
        self._store.run(run_id)
        if self._with.score_run is None:
            raise Unavailable("the scorers haven't landed yet")
        async with self._score_locks[run_id], self._grok_slots:
            run, events = self._store.run(run_id), self._store.events(run_id)
            try:
                results = await asyncio.wait_for(self._with.score_run(run, events), JOB_TIMEOUT_S)
            except Exception as error:
                log.exception("scoring %s failed", run_id)
                raise UpstreamFailed(f"scoring failed: {_describe(error)}") from error
            finally:
                self._refresh_spend()
        return self._store.put_scores(run_id, results)

    def optimize(self) -> Proposal:
        """Start the optimizer and return a placeholder that later upserts fill in."""
        if self._with.run_optimizer is None:
            raise Unavailable("the optimizer hasn't landed yet")
        if self._optimizing:
            raise Conflict("the optimizer is already running")
        if all(score.passed for score in self._store.scores.values()):
            raise Conflict("no failing runs to learn from yet")
        self._optimizing = True
        draft = self._store.put_proposal(
            Proposal(
                id=new_id(),
                cluster_id="pending",
                title="Grok is reading the failing runs",
                problem="",
                solution="",
                kind="agent_md",
                target_file="factory/",
                unified_diff="",
                created_at=now(),
            )
        )
        self._spawn(self._draft(draft, self._with.run_optimizer))
        return draft

    async def apply(self, proposal_id: str) -> Proposal:
        """Merge the fix. Safe to repeat: on an applied proposal it only updates `factory/` on disk.

        If opening the PR failed, this opens it instead and leaves the merge for the next call.
        """
        proposal = self._store.proposal(proposal_id)
        needs_pr = proposal.status == "failed" and bool(proposal.unified_diff)
        if proposal.status not in {"needs_review", "applied"} and not needs_pr:
            raise Conflict(f"a proposal that is {proposal.status.replace('_', ' ')} can't be applied")
        if proposal_id in self._applying:
            raise Conflict("this proposal is already being applied")
        self._applying.add(proposal_id)
        try:
            if needs_pr:
                return await self._open_pr(proposal)
            return self._store.put_proposal(await asyncio.to_thread(self._with.merge_pr, proposal))
        except factory_git.LocalSyncFailed:
            self._store.put_proposal(proposal.model_copy(update={"status": "applied"}))
            raise  # merged, but say so: this laptop still runs the old factory
        finally:
            self._applying.discard(proposal_id)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _draft(self, draft: Proposal, run_optimizer: Callable[..., Any]) -> None:
        try:
            runs = list(self._store.runs.values())
            events = {run.id: self._store.events(run.id) for run in runs}
            scores = list(self._store.scores.values())
            cluster, proposal = await asyncio.wait_for(
                run_optimizer(runs, events, scores, self._factory_dir), OPTIMIZER_TIMEOUT_S
            )
            proposal = proposal.model_copy(
                update={"id": draft.id, "cluster_id": cluster.id, "status": "drafting"}
            )
            self._store.put_cluster(cluster)
            self._store.put_proposal(proposal)
        except Exception as error:
            log.exception("the optimizer failed")
            update = {"status": "failed", "title": "The optimizer failed", "problem": _describe(error)}
            self._store.put_proposal(draft.model_copy(update=update))
        else:
            with contextlib.suppress(Exception):  # logged, and shown on the proposal
                await self._open_pr(proposal)
        finally:
            self._optimizing = False
            self._refresh_spend()

    async def _open_pr(self, proposal: Proposal) -> Proposal:
        """On failure the proposal keeps its diff and says why, so the board can show both."""
        solution = proposal.solution.split(PR_FAILED)[0]
        proposal = proposal.model_copy(update={"solution": solution})
        try:
            return self._store.put_proposal(await asyncio.to_thread(self._with.open_pr, proposal))
        except Exception as error:
            log.exception("opening the PR for proposal %s failed", proposal.id)
            update = {"status": "failed", "solution": f"{solution}{PR_FAILED}{_describe(error)}"}
            self._store.put_proposal(proposal.model_copy(update=update))
            raise

    def _settle(self, run_id: str) -> None:
        """Finish the run once its events stop arriving; a new event restarts the wait."""
        self.resumed(run_id)
        self._settling[run_id] = self._spawn(self._finish(run_id))

    async def _finish(self, run_id: str) -> None:
        await asyncio.sleep(self._settle_s)
        del self._settling[run_id]  # from here on, new events start another round instead
        work = [self._summarize(run_id)]
        if self._with.score_run is not None:
            work.append(self._score_quietly(run_id))
        await asyncio.gather(*work)

    async def _score_quietly(self, run_id: str) -> None:
        with contextlib.suppress(UpstreamFailed):  # logged in score(); the run has no verdicts yet
            await self.score(run_id)

    async def _summarize(self, run_id: str) -> None:
        if self._with.summarize_run is None:
            return
        # One at a time per run, so a slow first summary can't replace the final one.
        async with self._summary_locks[run_id], self._grok_slots:
            run, events = self._store.run(run_id), self._store.events(run_id)
            try:
                summary = await asyncio.wait_for(self._with.summarize_run(run, events), JOB_TIMEOUT_S)
                self._store.set_summary(run_id, summary)
            except Exception:
                log.exception("summarising %s failed", run_id)
            finally:
                self._refresh_spend()

    def _refresh_spend(self) -> None:
        if self._with.current_spend_usd is None:
            return
        try:
            self._store.set_spend(self._with.current_spend_usd())
        except Exception:
            log.exception("reading the Grok spend failed")

    def _spawn(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _describe(error: Exception) -> str:
    return str(error) or type(error).__name__
