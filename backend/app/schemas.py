"""Shared contract for the Software Factory board.

Every module (server, bridge, scorers, optimizer, frontend via OpenAPI) builds against
these types. Owner: Nikola. Change a field only in a PR that names every caller.
Spec: SPEC.md section 4.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


Id = Annotated[str, Field(min_length=1, max_length=64)]
Usd = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Unit = Annotated[float, Field(ge=0, le=1)]


class Harness(StrEnum):
    CLAUDE_CODE = "claude-code"
    CODEX = "codex"
    ANTIGRAVITY = "antigravity"
    T3_CODE = "t3-code"
    GROK_BUILD = "grok-build"
    OPENCODE = "opencode"
    CUSTOM = "custom"


class RunMode(StrEnum):
    LIVE_BRIDGE = "live_bridge"  # wrapped by bridge/, steerable
    BACKFILL = "backfill"  # parsed from local session logs, view only
    REPLAY = "replay"  # re-emitted from a recording, badged REPLAY on the board


class RunStatus(StrEnum):
    RUNNING = "running"
    NEEDS_INPUT = "needs_input"
    DONE = "done"
    FAILED = "failed"


class TaskStatus(StrEnum):
    UP_NEXT = "up_next"
    IN_PROGRESS = "in_progress"
    NEEDS_INPUT = "needs_input"
    DONE = "done"


class Teammate(Model):
    id: Id  # one of the ids in FACTORY_TEAM
    name: str
    role: str
    online: bool = False
    last_seen: datetime | None = None


class Artifact(Model):
    kind: Literal["pr", "plan", "diff", "test_run", "file"]
    label: str
    url: str | None = None


class Task(Model):
    id: Id
    title: str
    description: str = ""
    assignee_id: Id | None = None
    run_id: Id | None = None
    status: TaskStatus = TaskStatus.UP_NEXT
    artifacts: list[Artifact] = []
    created_at: datetime
    updated_at: datetime


class Run(Model):
    """One agent session: live through the bridge, backfilled from logs, or replayed."""

    id: Id
    teammate_id: Id
    harness: Harness
    model: str | None = None
    mode: RunMode
    steerable: bool  # True only for LIVE_BRIDGE runs of claude-code / codex
    task_id: Id | None = None
    title: str  # first user prompt, truncated
    summary: str | None = None  # one line from grok-4.3; None until summarised
    status: RunStatus
    repo: str | None = None
    branch: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    cost_usd: Usd = 0
    tokens_in: int = 0
    tokens_out: int = 0


class EventKind(StrEnum):
    PROMPT = "prompt"  # a human message into the agent
    ASSISTANT = "assistant"  # agent text
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    QUESTION = "question"  # text = the question, args = {"options": ["a", "b"]}; server makes a Question
    ANSWER = "answer"  # human answer sent back through the bridge
    FOLLOW_UP = "follow_up"  # human steering message sent through the bridge
    BLOCKED = "blocked"  # a factory guardrail stopped a tool call ("prevented")
    ARTIFACT = "artifact"  # args = an Artifact: {"kind", "label", "url"}
    ERROR = "error"
    DONE = "done"


class RunEvent(Model):
    id: Id
    run_id: Id
    seq: int = Field(ge=0)  # strictly increasing per run; ingest is idempotent on (run_id, seq)
    ts: datetime
    kind: EventKind
    text: str | None = None  # already redacted by the sender
    tool: str | None = None  # e.g. "Bash", "Edit", "Read"
    args: dict[str, object] | None = None  # redacted tool input
    files: list[str] = []  # paths touched by this step
    cost_usd: Usd = 0


class Question(Model):
    id: Id
    run_id: Id
    task_id: Id | None = None
    prompt: str
    options: list[str] = []  # quick replies; the UI always adds a free-text box
    status: Literal["open", "answered"] = "open"
    answer: str | None = None
    answered_by: Id | None = None
    created_at: datetime
    answered_at: datetime | None = None


class NoteAnchor(Model):
    """Where a sticky note is pinned. The fields its kind needs must be set."""

    kind: Literal["task", "run_step", "diff_line"]
    task_id: Id | None = None
    run_id: Id | None = None
    event_id: Id | None = None  # run_step
    file: str | None = None  # diff_line
    line: int | None = Field(default=None, ge=1)  # diff_line
    pr_url: str | None = None  # diff_line

    @model_validator(mode="after")
    def _has_fields_for_kind(self) -> NoteAnchor:
        required = {
            "task": ["task_id"],
            "run_step": ["run_id", "event_id"],
            "diff_line": ["file", "line"],
        }[self.kind]
        missing = [name for name in required if getattr(self, name) is None]
        if missing:
            raise ValueError(f"a {self.kind} anchor needs {', '.join(missing)}")
        return self


class StickyNote(Model):
    """A note for the developer, pinned where it applies. Never sent to the agent."""

    id: Id
    author_id: Id
    for_teammate_id: Id
    anchor: NoteAnchor
    body: str = Field(min_length=1, max_length=2000)
    created_at: datetime
    seen_at: datetime | None = None


class Evidence(Model):
    event_id: Id
    excerpt: str  # the exact redacted text that triggered the verdict


class ScoreResult(Model):
    id: Id
    run_id: Id
    scorer: Literal[
        "secret_overreach",  # deterministic
        "test_tampering",  # deterministic
        "edit_loop",  # deterministic
        "skill_adherence",  # grok-4.7 judge
        "unearned_done",  # grok-4.7 judge (incl. redundant tests)
    ]
    kind: Literal["deterministic", "llm_judge"]
    passed: bool
    score: Unit
    classification: str  # short label shown on the card, e.g. "read .env when blocked"
    evidence: list[Evidence] = []
    cost_usd: Usd = 0  # judge spend; 0 for deterministic


class Cluster(Model):
    """A recurring failure across runs, found by the optimizer."""

    id: Id
    scorer: str
    title: str  # e.g. "Agents skip the repo's skills before implementing"
    run_ids: list[Id]
    teammate_ids: list[Id]
    wasted_usd: Usd = 0


class Proposal(Model):
    id: Id
    cluster_id: Id
    title: str
    problem: str
    solution: str
    kind: Literal["agent_md", "skill", "guardrail"]
    target_file: str  # under factory/
    unified_diff: str
    branch: str | None = None
    pr_number: int | None = None
    pr_url: str | None = None
    status: Literal["drafting", "needs_review", "applied", "rejected", "failed"] = "drafting"
    grok_cost_usd: Usd = 0
    created_at: datetime


class Snapshot(Model):
    """Everything the board needs on connect. Sent as the first WS message."""

    mode: Literal["live", "replay"]
    teammates: list[Teammate]
    tasks: list[Task]
    runs: list[Run]
    questions: list[Question]
    notes: list[StickyNote]
    scores: list[ScoreResult]
    clusters: list[Cluster]
    proposals: list[Proposal]
    grok_spend_usd: Usd  # total xAI spend so far, shown in the sidebar footer


class WsMessage(Model):
    """Server -> browser broadcast. `data` is the full upserted object.

    Two types carry something else: `presence` is a `Teammate`, and `spend` is
    `{"grok_spend_usd": float}`.
    """

    type: Literal[
        "snapshot",
        "presence",
        "task",
        "run",
        "event",
        "question",
        "note",
        "score",
        "cluster",
        "proposal",
        "spend",
    ]
    data: dict[str, object]


class BridgeCommand(Model):
    """Server -> bridge, over WS /ws/bridge/{run_id}: steer a live agent.

    A bridge that reconnects before its agent acted on a command gets it again, with the
    same `id`. Ignore an `id` you have already passed on.
    """

    id: Id
    type: Literal["answer", "follow_up", "stop"]
    text: str = ""
    question_id: Id | None = None
    by: Id | None = None


# --- REST request and response bodies (SPEC.md section 5) ---


class TaskCreate(Model):
    title: str = Field(min_length=1, max_length=300)
    description: str = ""
    assignee_id: Id | None = None


class TaskPatch(Model):
    """Only the fields present in the request body change."""

    status: TaskStatus | None = None
    assignee_id: Id | None = None
    run_id: Id | None = None


class EventsAccepted(Model):
    accepted: int = Field(ge=0)  # new events; duplicates by (run_id, seq) are not counted


class FollowUpRequest(Model):
    text: str = Field(min_length=1, max_length=8000)
    by: Id


class AnswerRequest(Model):
    answer: str = Field(min_length=1, max_length=8000)
    by: Id


class NoteCreate(Model):
    author_id: Id
    for_teammate_id: Id
    anchor: NoteAnchor
    body: str = Field(min_length=1, max_length=2000)


class FactoryFile(Model):
    path: str  # relative to the repo root, e.g. "factory/guardrails.yaml"
    content: str
    github_url: str


class FactoryFiles(Model):
    files: list[FactoryFile]
