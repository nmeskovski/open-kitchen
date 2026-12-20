"""The board's state: in memory, persisted to JSON on disk (ADR 0001).

`Store` is the only writer. Every method is synchronous and runs on the event loop, so a
method is atomic and needs no locks. Each change is published as a full-object upsert.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field, ValidationError
from pydantic_core import PydanticSerializationError

from app.schemas import (
    AnswerRequest,
    Artifact,
    BridgeCommand,
    Cluster,
    EventKind,
    FollowUpRequest,
    Harness,
    Model,
    NoteCreate,
    Proposal,
    Question,
    Run,
    RunEvent,
    RunMode,
    RunStatus,
    ScoreResult,
    Snapshot,
    StickyNote,
    Task,
    TaskCreate,
    TaskPatch,
    TaskStatus,
    Teammate,
    WsMessage,
)

log = logging.getLogger(__name__)

Publish = Callable[[WsMessage], None]

# The people on the board when FACTORY_TEAM is unset. Ids are what `--teammate <id>` takes.
DEFAULT_TEAM = "nikola:Nikola:Product, dime:Dime:Backend, taskov:Taskov:Frontend, jakov:Jakov:AI and quality"


def parse_team(text: str) -> list[Teammate]:
    """`id:Name:Role, id:Name` into teammates. Raises ValueError on a missing or repeated id or name."""
    team: list[Teammate] = []
    for entry in filter(None, (part.strip() for part in text.split(","))):
        id_, name, role = (*(field.strip() for field in entry.split(":", 2)), "", "")[:3]
        if not id_ or not name:
            raise ValueError(f"FACTORY_TEAM entry {entry!r} must look like id:Name or id:Name:Role")
        if any(id_ == mate.id for mate in team):
            raise ValueError(f"FACTORY_TEAM lists {id_!r} twice")
        team.append(Teammate(id=id_, name=name, role=role))
    if not team:
        raise ValueError("FACTORY_TEAM names nobody")
    return team


# The message types that upsert one object, and the type each one carries.
ENTITY_TYPES: dict[str, type[Model]] = {
    "presence": Teammate,
    "task": Task,
    "run": Run,
    "question": Question,
    "note": StickyNote,
    "score": ScoreResult,
    "cluster": Cluster,
    "proposal": Proposal,
}

TASK_STATUS_FOR_RUN = {
    RunStatus.RUNNING: TaskStatus.IN_PROGRESS,
    RunStatus.NEEDS_INPUT: TaskStatus.NEEDS_INPUT,
    RunStatus.DONE: TaskStatus.DONE,
    # The board has no failed column; the card stays in progress and shows the run's status.
    RunStatus.FAILED: TaskStatus.IN_PROGRESS,
}

HUMAN_KINDS = {EventKind.PROMPT, EventKind.ANSWER, EventKind.FOLLOW_UP}
# What an agent only does once a human message reached it. Not DONE: it can belong to the turn before.
ACTED_KINDS = HUMAN_KINDS | {EventKind.ASSISTANT, EventKind.TOOL_CALL}
STEERABLE_HARNESSES = {Harness.CLAUDE_CODE, Harness.CODEX}
# What settles a question whose bridge exited first; the bridge sends the same on a clean exit.
EXITED_ANSWER = "(server) The session ended before this was answered."


class NotFound(Exception):
    """The request names something that isn't on the board (404)."""


class Conflict(Exception):
    """The request is well formed but the current state doesn't allow it (409)."""


class Invalid(Exception):
    """The request breaks a rule the types can't express (422)."""


class SavedState(Model):
    """Contents of `state.json`. Events live in `events.jsonl`."""

    tasks: list[Task] = Field(default_factory=list)
    runs: list[Run] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    notes: list[StickyNote] = Field(default_factory=list)
    scores: list[ScoreResult] = Field(default_factory=list)
    clusters: list[Cluster] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    pending_commands: dict[str, list[BridgeCommand]] = Field(default_factory=dict)


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex


def derived_id(*parts: object) -> str:
    """The same parts always give the same id, so a retried step upserts instead of duplicating."""
    return uuid.uuid5(uuid.NAMESPACE_OID, json.dumps([str(part) for part in parts])).hex


class Store:
    def __init__(self, publish: Publish, data_dir: Path | None = None) -> None:
        """`data_dir=None` keeps everything in memory (Replay Mode)."""
        self._publish = publish
        self._data_dir = data_dir
        self.mode = "live"
        self.spend_usd = 0.0
        # Read here, not at import: the server loads .env after importing this module.
        self.teammates = {
            mate.id: mate for mate in parse_team(os.environ.get("FACTORY_TEAM") or DEFAULT_TEAM)
        }
        self.tasks: dict[str, Task] = {}
        self.runs: dict[str, Run] = {}
        self.questions: dict[str, Question] = {}
        self.notes: dict[str, StickyNote] = {}
        self.scores: dict[str, ScoreResult] = {}
        self.clusters: dict[str, Cluster] = {}
        self.proposals: dict[str, Proposal] = {}
        self.pending_commands: defaultdict[str, list[BridgeCommand]] = defaultdict(list)
        self._sent: defaultdict[str, int] = defaultdict(int)  # how many pending ones are on the wire
        self._events: defaultdict[str, dict[int, RunEvent]] = defaultdict(dict)
        self._connections: defaultdict[str, int] = defaultdict(int)
        if data_dir is not None:
            data_dir.mkdir(parents=True, exist_ok=True)
            self._load(data_dir)

    # --- reading ---

    def snapshot(self) -> Snapshot:
        return Snapshot(
            mode="replay" if self.mode == "replay" else "live",
            teammates=list(self.teammates.values()),
            tasks=list(self.tasks.values()),
            runs=list(self.runs.values()),
            questions=list(self.questions.values()),
            notes=list(self.notes.values()),
            scores=list(self.scores.values()),
            clusters=list(self.clusters.values()),
            proposals=list(self.proposals.values()),
            grok_spend_usd=self.spend_usd,
        )

    def run(self, run_id: str) -> Run:
        return _get(self.runs, run_id, "run")

    def events(self, run_id: str) -> list[RunEvent]:
        self.run(run_id)
        events = self._events.get(run_id, {})
        return [events[seq] for seq in sorted(events)]

    def all_events(self) -> list[RunEvent]:
        return [event for run_id in self.runs for event in self.events(run_id)]

    # --- presence ---

    def connected(self, teammate_id: str) -> None:
        self._connections[teammate_id] += 1
        self._touch(teammate_id)

    def disconnected(self, teammate_id: str) -> None:
        self._connections[teammate_id] -= 1
        self._touch(teammate_id)

    def heartbeat(self, teammate_id: str) -> None:
        """Updates `last_seen` only; nobody needs a broadcast every few seconds."""
        self.teammates[teammate_id].last_seen = now()

    def _touch(self, teammate_id: str) -> None:
        mate = _get(self.teammates, teammate_id, "teammate")
        online = self._connections[teammate_id] > 0
        changed = mate.online != online
        self.teammates[teammate_id] = mate.model_copy(update={"online": online, "last_seen": now()})
        if changed:
            self._emit("presence", self.teammates[teammate_id])

    # --- tasks ---

    def create_task(self, body: TaskCreate) -> Task:
        if body.assignee_id is not None:
            _get(self.teammates, body.assignee_id, "teammate")
        at = now()
        task = Task(id=new_id(), created_at=at, updated_at=at, **body.model_dump())
        self._put(self.tasks, "task", task)
        self._save()
        return task

    def patch_task(self, task_id: str, patch: TaskPatch) -> Task:
        task = _get(self.tasks, task_id, "task")
        changes = {name: getattr(patch, name) for name in patch.model_fields_set}
        if "status" in changes and changes["status"] is None:
            raise Invalid("status can't be null")
        if changes.get("assignee_id") is not None:
            _get(self.teammates, changes["assignee_id"], "teammate")
        run_id = changes.get("run_id", task.run_id)
        linked = self.run(run_id) if run_id is not None else None
        live = linked is not None and linked.mode is RunMode.LIVE_BRIDGE
        if run_id != task.run_id:
            self._relink(task, linked)
            if not live and task.status is TaskStatus.NEEDS_INPUT:
                # Only a live run can ask a question, so nothing would ever take the card off.
                changes.setdefault("status", TaskStatus.UP_NEXT)
        if linked is not None and live and run_id != task.run_id:
            # The card follows its agent. A person may still move it by hand: that move holds
            # until the run's status changes again (_mirror_to_task).
            changes["status"] = TASK_STATUS_FOR_RUN[linked.status]
        task = task.model_copy(update={**changes, "updated_at": now()})
        self._put(self.tasks, "task", task)
        self._save()
        return task

    def _relink(self, task: Task, run: Run | None) -> None:
        """Point the run at this card and clear both links this replaces."""
        if (old_run := self.runs.get(task.run_id or "")) is not None and old_run.task_id == task.id:
            self._move_run(old_run, None)
        if run is None:
            return
        if (old_task := self.tasks.get(run.task_id or "")) is not None and old_task.run_id == run.id:
            status = TaskStatus.UP_NEXT if old_task.status is TaskStatus.NEEDS_INPUT else old_task.status
            update = {"run_id": None, "updated_at": now(), "status": status}
            self._put(self.tasks, "task", old_task.model_copy(update=update))
        if run.task_id != task.id:
            self._move_run(run, task.id)

    def _move_run(self, run: Run, task_id: str | None) -> None:
        self._put(self.runs, "run", run.model_copy(update={"task_id": task_id}))
        for question in self._open_questions(run.id):
            self._put(self.questions, "question", question.model_copy(update={"task_id": task_id}))

    # --- runs and events ---

    def register_run(self, run: Run) -> Run:
        """Add or update a run. Safe to repeat: what the server derived itself is kept."""
        _get(self.teammates, run.teammate_id, "teammate")
        requested = _get(self.tasks, run.task_id, "task") if run.task_id is not None else None
        if run.steerable and (run.mode is not RunMode.LIVE_BRIDGE or run.harness not in STEERABLE_HARNESSES):
            raise Invalid("only live Claude Code and Codex runs are steerable")

        existing = self.runs.get(run.id)
        if existing is not None:
            # A bridge may re-post its run with new token counts. It can finish a running run
            # that way, but it can't hide a failure or an open question that its events reported.
            live = run.mode is RunMode.LIVE_BRIDGE
            known = existing.status
            if live and run.ended_at is not None:
                # Its last post: the bridge exited, so no answer can reach the agent any more.
                # Settle what still waits, as the bridge itself does on a clean exit.
                for question in self._open_questions(run.id):
                    self._close_question(question, EXITED_ANSWER, by=None, at=run.ended_at)
                if known is RunStatus.NEEDS_INPUT:
                    known = RunStatus.RUNNING  # so it finishes like a running run
                if run.status in {RunStatus.NEEDS_INPUT, RunStatus.RUNNING}:
                    run = run.model_copy(update={"status": RunStatus.DONE})
            stale_status = live and known is not RunStatus.RUNNING
            waiting = live and known is RunStatus.NEEDS_INPUT
            run = run.model_copy(
                update={
                    "summary": run.summary or existing.summary,
                    # The bridge keeps its original task ID even after a board move.
                    "task_id": existing.task_id if live else run.task_id or existing.task_id,
                    "status": known if stale_status else run.status,
                    "ended_at": None if waiting else run.ended_at or existing.ended_at,
                }
            )
        elif run.mode is RunMode.LIVE_BRIDGE:
            owner = self.runs.get(requested.run_id) if requested and requested.run_id else None
            if requested is None or (
                owner is not None
                and owner.mode is RunMode.LIVE_BRIDGE
                and owner.status in {RunStatus.RUNNING, RunStatus.NEEDS_INPUT}
            ):
                run = run.model_copy(update={"task_id": self._card_for(run).id})

        run = run.model_copy(update={"cost_usd": max(run.cost_usd, self._event_cost(run.id))})
        self._put(self.runs, "run", run)
        if existing is None or existing.task_id != run.task_id:
            self._link_task(run)
        elif existing.status is not run.status:
            self._mirror_to_task(run)
        self._save()
        return run

    def add_events(self, run_id: str, events: list[RunEvent]) -> list[RunEvent]:
        """Ingest events, ignoring any `(run_id, seq)` already seen. Returns the new ones."""
        self.run(run_id)
        if any(event.run_id != run_id for event in events):
            raise Invalid(f"every event must have run_id {run_id}")
        try:
            # The first occurrence wins in memory and must also win after a restart.
            lines: dict[int, str] = {}
            for event in events:
                lines.setdefault(event.seq, event.model_dump_json() + "\n")
        except PydanticSerializationError as error:
            raise Invalid(f"an event can't be stored as JSON: {error}") from error
        known = self._events[run_id]
        seen_before = list(known.values())
        accepted: list[RunEvent] = []
        for event in sorted(events, key=lambda event: event.seq):
            if event.seq not in known:
                known[event.seq] = event
                accepted.append(event)
        if not accepted:
            return []
        for event in accepted:
            self._emit("event", event)
            self._apply_event(event, later=[old for old in seen_before if old.seq > event.seq])
        run = self.run(run_id)
        cost = max(run.cost_usd, self._event_cost(run_id))
        if cost != run.cost_usd:
            self._put(self.runs, "run", run.model_copy(update={"cost_usd": cost}))
        # State first: if we crash before the append, the sender's retry re-applies these events
        # and every effect converges. The other order would drop their effects for good.
        if any(event.kind in ACTED_KINDS for event in accepted):
            self._confirm_commands(run_id)
        self._save()
        self._append_events([lines[event.seq] for event in accepted])
        return accepted

    def follow_up(self, run_id: str, body: FollowUpRequest, *, bridge_connected: bool) -> BridgeCommand:
        run = self.run(run_id)
        _get(self.teammates, body.by, "teammate")
        if not run.steerable:
            raise Conflict("this run is view only")
        if run.status in {RunStatus.DONE, RunStatus.FAILED} and not bridge_connected:
            raise Conflict("this run has ended and its bridge is no longer connected")
        # Resume now instead of when the bridge reports it: the CLIs don't echo human messages.
        for question in self._open_questions(run_id):
            self._close_question(question, body.text, by=body.by, at=now())
        self._set_run_status(run_id, RunStatus.RUNNING)
        command = BridgeCommand(id=new_id(), type="follow_up", text=body.text, by=body.by)
        self.pending_commands[run_id].append(command)
        self._save()
        return command

    def bridge_connected(self, run_id: str) -> None:
        """Send everything unconfirmed again: the old connection may have died unnoticed."""
        self._sent[run_id] = 0

    def next_command(self, run_id: str) -> BridgeCommand | None:
        """The next command to send. It stays pending until the agent acts on it."""
        pending = self.pending_commands.get(run_id, [])
        sent = self._sent[run_id]
        if sent >= len(pending):
            return None
        self._sent[run_id] += 1
        return pending[sent]

    def _confirm_commands(self, run_id: str) -> None:
        """The agent is acting, so it received what was sent. A successful send proves nothing:
        on a dropped Wi-Fi link it only reaches this laptop's own buffer."""
        del self.pending_commands[run_id][: self._sent[run_id]]
        self._sent[run_id] = 0

    def set_summary(self, run_id: str, summary: str) -> None:
        self._put(self.runs, "run", self.run(run_id).model_copy(update={"summary": summary}))
        self._save()

    def _apply_event(self, event: RunEvent, later: list[RunEvent]) -> None:
        """Update the run, its card and its questions. `later` are newer events seen earlier."""
        run = self.run(event.run_id)
        if event.kind is EventKind.ARTIFACT:
            self._attach_artifact(run, event)
        if run.mode is not RunMode.LIVE_BRIDGE:
            return  # an imported run's status was final when it was posted
        if later and (event.kind is not EventKind.QUESTION or any(e.kind in HUMAN_KINDS for e in later)):
            return  # out of order, and overtaken by what we already know
        match event.kind:
            case EventKind.QUESTION:
                self._open_question(run, event)
                if self._open_questions(run.id):  # a retried question may be answered already
                    self._set_run_status(run.id, RunStatus.NEEDS_INPUT)
            case EventKind.PROMPT | EventKind.ANSWER | EventKind.FOLLOW_UP:
                # Any human message resumes the agent, so a question still open here is settled.
                for question in self._open_questions(run.id):
                    self._close_question(question, event.text or "", by=None, at=event.ts)
                self._set_run_status(run.id, RunStatus.RUNNING)
            case EventKind.ASSISTANT | EventKind.TOOL_CALL if run.status is not RunStatus.NEEDS_INPUT:
                self._set_run_status(run.id, RunStatus.RUNNING)  # it recovered or was resumed
            case EventKind.ERROR if not self._open_questions(run.id):
                self._set_run_status(run.id, RunStatus.FAILED, ended_at=event.ts)
            case EventKind.DONE if run.status is RunStatus.RUNNING:
                # Not after an error (stays failed), nor while a question waits (stays needs input).
                self._set_run_status(run.id, RunStatus.DONE, ended_at=event.ts)

    def _set_run_status(self, run_id: str, status: RunStatus, ended_at: datetime | None = None) -> None:
        run = self.run(run_id)
        if run.status is status:
            return
        run = run.model_copy(update={"status": status, "ended_at": ended_at})
        self._put(self.runs, "run", run)
        self._mirror_to_task(run)

    def _card_for(self, run: Run) -> Task:
        at = now()
        task = Task(
            id=derived_id("task", run.id),
            title=run.title,
            assignee_id=run.teammate_id,
            created_at=at,
            updated_at=at,
        )
        return self.tasks.setdefault(task.id, task)

    def _link_task(self, run: Run) -> None:
        if run.task_id is not None:
            task = self.tasks[run.task_id]
            if task.run_id != run.id:
                self._relink(task, run)
            self.tasks[task.id] = task.model_copy(update={"run_id": run.id})
            self._mirror_to_task(run)

    def _mirror_to_task(self, run: Run) -> None:
        task = self.tasks.get(run.task_id or "")
        if task is not None and task.run_id == run.id:
            update = {"status": TASK_STATUS_FOR_RUN[run.status], "updated_at": now()}
            self._put(self.tasks, "task", task.model_copy(update=update))

    def _attach_artifact(self, run: Run, event: RunEvent) -> None:
        task = self.tasks.get(run.task_id or "")
        if task is None:
            return
        try:
            artifact = Artifact.model_validate(event.args or {})
        except ValidationError:
            return  # still in the step list; it just can't be shown on the card
        if artifact not in task.artifacts:
            update = {"artifacts": [*task.artifacts, artifact], "updated_at": now()}
            self._put(self.tasks, "task", task.model_copy(update=update))

    def _event_cost(self, run_id: str) -> float:
        return sum(event.cost_usd for event in self._events.get(run_id, {}).values())

    # --- questions ---

    def answer(self, question_id: str, body: AnswerRequest) -> Question:
        question = _get(self.questions, question_id, "question")
        _get(self.teammates, body.by, "teammate")
        if question.status == "answered":
            raise Conflict(f"already answered by {question.answered_by or 'someone in the terminal'}")
        question = self._close_question(question, body.answer, by=body.by, at=now())
        if not self._open_questions(question.run_id):
            self._set_run_status(question.run_id, RunStatus.RUNNING)
        self.pending_commands[question.run_id].append(
            BridgeCommand(id=new_id(), type="answer", text=body.answer, question_id=question.id, by=body.by)
        )
        self._save()
        return question

    def _open_questions(self, run_id: str) -> list[Question]:
        return [q for q in self.questions.values() if q.run_id == run_id and q.status == "open"]

    def _open_question(self, run: Run, event: RunEvent) -> None:
        question_id = derived_id("question", run.id, event.seq)
        if question_id in self.questions:
            return
        prompt, options = parse_question(event)
        question = Question(
            id=question_id,
            run_id=run.id,
            task_id=run.task_id,
            prompt=prompt,
            options=options,
            created_at=event.ts,
        )
        self._put(self.questions, "question", question)

    def _close_question(self, question: Question, answer: str, by: str | None, at: datetime) -> Question:
        update = {"status": "answered", "answer": answer, "answered_by": by, "answered_at": at}
        question = question.model_copy(update=update)
        self._put(self.questions, "question", question)
        return question

    # --- notes ---

    def create_note(self, body: NoteCreate) -> StickyNote:
        _get(self.teammates, body.author_id, "teammate")
        _get(self.teammates, body.for_teammate_id, "teammate")
        if body.anchor.task_id is not None:
            _get(self.tasks, body.anchor.task_id, "task")
        if body.anchor.run_id is not None:
            self.run(body.anchor.run_id)
        note = StickyNote(
            id=new_id(),
            author_id=body.author_id,
            for_teammate_id=body.for_teammate_id,
            anchor=body.anchor,
            body=body.body,
            created_at=now(),
        )
        self._put(self.notes, "note", note)
        self._save()
        return note

    def mark_note_seen(self, note_id: str) -> StickyNote:
        note = _get(self.notes, note_id, "note")
        if note.seen_at is None:
            note = note.model_copy(update={"seen_at": now()})
            self._put(self.notes, "note", note)
            self._save()
        return note

    # --- scores, clusters, proposals, spend ---

    def put_scores(self, run_id: str, scores: Iterable[ScoreResult]) -> list[ScoreResult]:
        """One verdict per scorer and run: re-scoring replaces the earlier verdict."""
        saved = []
        for score in scores:
            update = {"id": derived_id("score", run_id, score.scorer), "run_id": run_id}
            saved.append(score.model_copy(update=update))
            self._put(self.scores, "score", saved[-1])
        self._save()
        return saved

    def put_cluster(self, cluster: Cluster) -> None:
        self._put(self.clusters, "cluster", cluster)
        self._save()

    def put_proposal(self, proposal: Proposal) -> Proposal:
        self._put(self.proposals, "proposal", proposal)
        self._save()
        return proposal

    def proposal(self, proposal_id: str) -> Proposal:
        return _get(self.proposals, proposal_id, "proposal")

    def set_spend(self, usd: float) -> None:
        if usd != self.spend_usd:
            self.spend_usd = usd
            self._publish(WsMessage(type="spend", data={"grok_spend_usd": usd}))

    # --- Replay Mode ---

    def start_replay(self, snapshot: Snapshot, events: list[RunEvent]) -> None:
        """Replace the state with a recording's starting point."""
        self.mode = "replay"
        self.spend_usd = snapshot.grok_spend_usd
        self.teammates = {mate.id: mate for mate in snapshot.teammates}
        self.tasks = {task.id: task for task in snapshot.tasks}
        self.runs = {run.id: run for run in snapshot.runs}
        self.questions = {question.id: question for question in snapshot.questions}
        self.notes = {note.id: note for note in snapshot.notes}
        self.scores = {score.id: score for score in snapshot.scores}
        self.clusters = {cluster.id: cluster for cluster in snapshot.clusters}
        self.proposals = {proposal.id: proposal for proposal in snapshot.proposals}
        for event in events:
            self._events[event.run_id][event.seq] = event

    def replay(self, message: WsMessage) -> None:
        """Apply one recorded message as is. Its effects are later messages in the recording."""
        if message.type == "event":
            event = RunEvent.model_validate(message.data)
            self._events[event.run_id][event.seq] = event
            self._publish(message)
        elif message.type == "spend":
            self.set_spend(float(str(message.data["grok_spend_usd"])))
        else:
            tables: dict[str, dict] = {
                "presence": self.teammates,
                "task": self.tasks,
                "run": self.runs,
                "question": self.questions,
                "note": self.notes,
                "score": self.scores,
                "cluster": self.clusters,
                "proposal": self.proposals,
            }
            item = ENTITY_TYPES[message.type].model_validate(message.data)
            self._put(tables[message.type], message.type, item)

    # --- publishing and persistence ---

    def _emit(self, type_: str, item: Model) -> None:
        self._publish(WsMessage.model_validate({"type": type_, "data": item.model_dump(mode="json")}))

    def _put(self, table: dict, type_: str, item: Model) -> None:
        table[item.id] = item  # type: ignore[attr-defined]
        self._emit(type_, item)

    def _save(self) -> None:
        if self._data_dir is None:
            return
        state = SavedState(
            tasks=list(self.tasks.values()),
            runs=list(self.runs.values()),
            questions=list(self.questions.values()),
            notes=list(self.notes.values()),
            scores=list(self.scores.values()),
            clusters=list(self.clusters.values()),
            proposals=list(self.proposals.values()),
            pending_commands={run_id: cmds for run_id, cmds in self.pending_commands.items() if cmds},
        )
        temporary = self._data_dir / "state.json.tmp"
        temporary.write_text(state.model_dump_json(), encoding="utf-8")
        os.replace(temporary, self._data_dir / "state.json")

    def _append_events(self, lines: list[str]) -> None:
        if self._data_dir is None:
            return
        with (self._data_dir / "events.jsonl").open("a", encoding="utf-8") as file:
            file.write("".join(lines))

    def _load(self, data_dir: Path) -> None:
        state_file = data_dir / "state.json"
        if state_file.exists():
            state = SavedState.model_validate_json(state_file.read_bytes())
            self.tasks = {task.id: task for task in state.tasks}
            self.runs = {run.id: run for run in state.runs}
            self.questions = {question.id: question for question in state.questions}
            self.notes = {note.id: note for note in state.notes}
            self.scores = {score.id: score for score in state.scores}
            self.clusters = {cluster.id: cluster for cluster in state.clusters}
            self.pending_commands.update(state.pending_commands)
            for proposal in state.proposals:
                if proposal.status == "drafting":  # the optimizer died with the old process
                    proposal = proposal.model_copy(update={"status": "failed"})
                self.proposals[proposal.id] = proposal
        self._load_events(data_dir / "events.jsonl")

    def _load_events(self, events_file: Path) -> None:
        if not events_file.exists():
            return
        raw = events_file.read_bytes()
        complete = raw[: raw.rfind(b"\n") + 1]
        if len(complete) < len(raw):
            log.warning("dropping a half-written last line in %s", events_file)
            os.truncate(events_file, len(complete))
        for line in filter(bytes.strip, complete.splitlines()):
            event = RunEvent.model_validate_json(line)
            self._events[event.run_id].setdefault(event.seq, event)


def parse_question(event: RunEvent) -> tuple[str, list[str]]:
    """Read the prompt and quick replies from `args.options`, or from the raw question protocol."""
    prompt_lines: list[str] = []
    options: list[str] = []
    for line in (event.text or "").splitlines():
        if line.strip().upper().startswith("OPTIONS:"):
            options = line.split(":", 1)[1].split("|")
        else:
            prompt_lines.append(line)
    prompt = "\n".join(prompt_lines).strip()
    if prompt.upper().startswith("QUESTION:"):
        prompt = prompt[len("QUESTION:") :].strip()
    from_args = (event.args or {}).get("options")
    if isinstance(from_args, list):
        options = [str(option) for option in from_args]
    return prompt or "The agent needs a decision.", [o.strip() for o in options if o.strip()]


def _get[T](table: dict[str, T], key: str, what: str) -> T:
    try:
        return table[key]
    except KeyError:
        raise NotFound(f"no {what} with id {key!r}") from None
