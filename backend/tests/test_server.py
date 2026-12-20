"""The server through its real interface: HTTP and WebSockets."""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.factory_git import FactoryGitError, LocalSyncFailed
from app.main import REPO_ROOT, Settings, create_app
from app.routes.jobs import Collaborators
from app.schemas import BridgeCommand, Cluster, Evidence, Proposal, RunEvent, ScoreResult, Snapshot

NOW = datetime(2026, 12, 18, 13, 30, tzinfo=UTC).isoformat()


def run_body(run_id: str = "r1", **changes) -> dict:
    return {
        "id": run_id,
        "teammate_id": "dime",
        "harness": "claude-code",
        "mode": "live_bridge",
        "steerable": True,
        "title": "Build the bridge",
        "status": "running",
        "started_at": NOW,
    } | changes


def backfill_body(run_id: str = "b1", **changes) -> dict:
    return run_body(run_id, mode="backfill", steerable=False, status="done") | changes


def event_body(seq: int, kind: str, run_id: str = "r1", **changes) -> dict:
    return {"id": f"{run_id}-{seq}", "run_id": run_id, "seq": seq, "ts": NOW, "kind": kind} | changes


def no_pr(proposal: Proposal) -> Proposal:
    raise AssertionError("no PR expected in this test")


def open_fake_pr(proposal: Proposal) -> Proposal:
    update = {"status": "needs_review", "pr_number": 7, "pr_url": "https://example.test/pull/7"}
    return proposal.model_copy(update=update)


def merge_fake_pr(proposal: Proposal) -> Proposal:
    return proposal.model_copy(update={"status": "applied"})


NOTHING_LANDED = Collaborators(open_pr=no_pr, merge_pr=no_pr)


@contextmanager
def server(data_dir: Path, collaborators: Collaborators = NOTHING_LANDED) -> Iterator[TestClient]:
    settings = Settings(data_dir=data_dir, repo=data_dir, settle_s=0.02, collaborators=collaborators)
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with server(tmp_path) as client:
        yield client


def ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def snapshot(client: TestClient) -> Snapshot:
    return Snapshot.model_validate(ok(client.get("/api/snapshot")))


def ask(client: TestClient, run_id: str = "r1", seq: int = 1) -> str:
    """Register a run whose agent asks a question. Returns the question id."""
    ok(client.post("/api/runs", json=run_body(run_id)))
    question = event_body(
        seq, "question", run_id, text="QUESTION: Which port?", args={"options": ["8000", "9000"]}
    )
    ok(client.post(f"/api/runs/{run_id}/events", json=[question]))
    return next(q.id for q in snapshot(client).questions if q.run_id == run_id and q.status == "open")


def receive_until(socket, wanted: Callable[[dict], bool]) -> dict:
    for _ in range(50):
        message = socket.receive_json()
        if wanted(message):
            return message
    raise AssertionError("the message never arrived")


def eventually(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 3
    while not check():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


# --- the four behaviours the task file names ---


def test_event_ingest_is_idempotent(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    batch = [event_body(0, "prompt", text="go", cost_usd=0.1), event_body(1, "assistant", cost_usd=0.2)]
    assert ok(client.post("/api/runs/r1/events", json=batch)) == {"accepted": 2}
    assert ok(client.post("/api/runs/r1/events", json=batch)) == {"accepted": 0}
    assert ok(client.post("/api/runs/r1/events", json=[*batch, event_body(2, "done")])) == {"accepted": 1}
    assert [event["seq"] for event in ok(client.get("/api/runs/r1/events"))] == [0, 1, 2]
    assert snapshot(client).runs[0].cost_usd == pytest.approx(0.3)


def test_a_question_flips_the_task_to_needs_input(client: TestClient):
    task = ok(client.post("/api/tasks", json={"title": "Bridge", "assignee_id": "dime"}))
    ok(client.post("/api/runs", json=run_body(task_id=task["id"])))
    assert snapshot(client).tasks[0].status == "in_progress"
    ok(client.post("/api/runs/r1/events", json=[event_body(1, "question", text="Which port?")]))
    state = snapshot(client)
    assert (state.tasks[0].status, state.runs[0].status) == ("needs_input", "needs_input")
    assert (state.questions[0].prompt, state.questions[0].task_id) == ("Which port?", task["id"])


def test_an_answer_reaches_the_bridge_and_resumes_the_task(client: TestClient):
    question_id = ask(client)
    with client.websocket_connect("/ws/bridge/r1") as bridge:
        answered = ok(
            client.post(f"/api/questions/{question_id}/answer", json={"answer": "8000", "by": "nikola"})
        )
        command = BridgeCommand.model_validate(bridge.receive_json())
    assert (answered["status"], answered["answered_by"]) == ("answered", "nikola")
    assert (command.type, command.text, command.by) == ("answer", "8000", "nikola")
    assert command.question_id == question_id
    state = snapshot(client)
    assert (state.tasks[0].status, state.runs[0].status) == ("in_progress", "running")


def test_every_browser_receives_every_upsert(client: TestClient):
    with client.websocket_connect("/ws?teammate=nikola") as one, client.websocket_connect("/ws") as two:
        for browser in (one, two):
            assert browser.receive_json()["type"] == "snapshot"
        ok(client.post("/api/runs", json=run_body()))
        for browser in (one, two):
            message = receive_until(browser, lambda m: m["type"] == "run")
            assert message["data"]["id"] == "r1"


# --- steering ---


def test_an_answer_waits_for_a_bridge_that_is_reconnecting_even_across_a_restart(tmp_path: Path):
    with server(tmp_path) as client:
        question_id = ask(client)
        ok(client.post(f"/api/questions/{question_id}/answer", json={"answer": "8000", "by": "nikola"}))
        ok(client.post("/api/runs/r1/follow_up", json={"text": "and log it", "by": "taskov"}))
    with server(tmp_path) as client, client.websocket_connect("/ws/bridge/r1") as bridge:
        assert [bridge.receive_json()["text"] for _ in range(2)] == ["8000", "and log it"]
        ok(client.post("/api/runs/r1/follow_up", json={"text": "third", "by": "taskov"}))
        assert bridge.receive_json()["text"] == "third"  # and the first two aren't resent


def test_a_newer_bridge_connection_takes_over(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    with client.websocket_connect("/ws/bridge/r1") as old, client.websocket_connect("/ws/bridge/r1") as new:
        assert old.receive()["type"] == "websocket.close"
        ok(client.post("/api/runs/r1/follow_up", json={"text": "hi", "by": "taskov"}))
        assert new.receive_json()["text"] == "hi"


def test_only_the_first_answer_counts(client: TestClient):
    question_id = ask(client)
    ok(client.post(f"/api/questions/{question_id}/answer", json={"answer": "8000", "by": "nikola"}))
    second = client.post(f"/api/questions/{question_id}/answer", json={"answer": "9000", "by": "jakov"})
    assert (second.status_code, second.json()["detail"]) == (409, "already answered by nikola")


def test_a_view_only_run_takes_no_follow_up(client: TestClient):
    ok(client.post("/api/runs", json=backfill_body()))
    response = client.post("/api/runs/b1/follow_up", json={"text": "hi", "by": "taskov"})
    assert response.status_code == 409


@pytest.mark.parametrize("run", [backfill_body(steerable=True), run_body(harness="antigravity")])
def test_a_run_that_cannot_be_steered_must_not_claim_to_be(client: TestClient, run: dict):
    assert client.post("/api/runs", json=run).status_code == 422


# --- run lifecycle ---


@pytest.mark.parametrize(
    ("kinds", "run_status", "task_status"),
    [
        (["prompt", "assistant", "done"], "done", "done"),
        (["prompt", "error"], "failed", "in_progress"),
        (["prompt", "error", "done"], "failed", "in_progress"),
        (["prompt", "error", "assistant", "done"], "done", "done"),
        (["prompt", "question", "done"], "needs_input", "needs_input"),
        (["prompt", "question", "answer"], "running", "in_progress"),
        (["prompt", "done", "follow_up"], "running", "in_progress"),
        (["prompt", "blocked"], "running", "in_progress"),
    ],
)
def test_events_drive_run_and_task_status(client: TestClient, kinds, run_status, task_status):
    ok(client.post("/api/runs", json=run_body()))
    events = [event_body(seq, kind, text="x") for seq, kind in enumerate(kinds)]
    ok(client.post("/api/runs/r1/events", json=events))
    state = snapshot(client)
    assert (state.runs[0].status, state.tasks[0].status) == (run_status, task_status)
    assert (state.runs[0].ended_at is not None) == (run_status in {"done", "failed"})


def test_reposting_a_run_keeps_what_the_server_derived(client: TestClient):
    ask(client)
    before = snapshot(client).runs[0]
    ok(client.post("/api/runs", json=run_body(tokens_in=500)))
    after = snapshot(client).runs[0]
    assert (after.status, after.task_id, after.tokens_in) == ("needs_input", before.task_id, 500)
    assert len(snapshot(client).tasks) == 1


def test_backfill_adds_no_card_and_old_events_leave_its_status_alone(client: TestClient):
    ok(client.post("/api/runs", json=backfill_body()))
    events = [event_body(0, "prompt", "b1"), event_body(1, "question", "b1", text="Old?")]
    ok(client.post("/api/runs/b1/events", json=events))
    state = snapshot(client)
    assert (state.runs[0].status, state.tasks, state.questions) == ("done", [], [])


def test_the_raw_question_protocol_is_understood(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    text = "QUESTION: Which port?\nOPTIONS: 8000 | 9000 |"
    ok(client.post("/api/runs/r1/events", json=[event_body(1, "question", text=text)]))
    question = snapshot(client).questions[0]
    assert (question.prompt, question.options) == ("Which port?", ["8000", "9000"])


def test_artifacts_show_on_the_card(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    artifact = {"kind": "pr", "label": "#12", "url": "https://example.test/pull/12"}
    events = [event_body(1, "artifact", args=artifact), event_body(2, "artifact", args={"odd": 1})]
    ok(client.post("/api/runs/r1/events", json=events))
    assert [item.label for item in snapshot(client).tasks[0].artifacts] == ["#12"]


def test_unknown_ids_and_mismatched_events_are_refused(client: TestClient):
    assert client.post("/api/runs/nope/events", json=[]).status_code == 404
    assert client.post("/api/runs", json=run_body(teammate_id="eve")).status_code == 404
    assert client.post("/api/runs", json=run_body(task_id="nope")).status_code == 404
    ok(client.post("/api/runs", json=run_body()))
    assert client.post("/api/runs/r1/events", json=[event_body(0, "prompt", "r2")]).status_code == 422
    assert snapshot(client).runs[0].status == "running"


# --- tasks and notes ---


def test_patching_a_task_changes_only_the_fields_sent(client: TestClient):
    task = ok(client.post("/api/tasks", json={"title": "UI", "assignee_id": "taskov"}))
    patched = ok(client.patch(f"/api/tasks/{task['id']}", json={"status": "done"}))
    assert (patched["status"], patched["assignee_id"]) == ("done", "taskov")
    patched = ok(client.patch(f"/api/tasks/{task['id']}", json={"assignee_id": None}))
    assert (patched["status"], patched["assignee_id"]) == ("done", None)
    assert client.patch(f"/api/tasks/{task['id']}", json={"status": None}).status_code == 422


def test_a_note_is_stored_and_marked_seen_once(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    note = {
        "author_id": "taskov",
        "for_teammate_id": "dime",
        "body": "Use the shared redactor",
        "anchor": {"kind": "run_step", "run_id": "r1", "event_id": "r1-1"},
    }
    note_id = ok(client.post("/api/notes", json=note))["id"]
    seen = ok(client.post(f"/api/notes/{note_id}/seen"))
    assert seen["seen_at"] and ok(client.post(f"/api/notes/{note_id}/seen")) == seen
    assert client.post("/api/notes", json=note | {"anchor": {"kind": "diff_line"}}).status_code == 422


# --- presence and persistence ---


def test_presence_follows_the_last_open_tab(client: TestClient):
    def online() -> bool:
        return next(mate.online for mate in snapshot(client).teammates if mate.id == "jakov")

    with client.websocket_connect("/ws?teammate=jakov") as first:
        assert first.receive_json()["type"] == "snapshot"
        with client.websocket_connect("/ws?teammate=jakov") as second:
            second.send_text("heartbeat")
        assert online()
    eventually(lambda: not online())


def test_state_survives_a_restart_and_a_half_written_event(tmp_path: Path):
    with server(tmp_path) as client:
        ask(client)
        before = snapshot(client)
    with (tmp_path / "events.jsonl").open("a") as file:
        file.write('{"id": "torn')
    with server(tmp_path) as client:
        assert snapshot(client) == before
        ok(client.post("/api/runs/r1/events", json=[event_body(2, "answer", text="8000")]))
    with server(tmp_path) as client:
        assert [event["seq"] for event in ok(client.get("/api/runs/r1/events"))] == [1, 2]


# --- scoring, summaries, spend and the optimizer ---


def failing_score(run_id: str) -> ScoreResult:
    return ScoreResult(
        id="whatever",
        run_id=run_id,
        scorer="secret_overreach",
        kind="deterministic",
        passed=False,
        score=0,
        classification="read .env when blocked",
        evidence=[Evidence(event_id=f"{run_id}-1", excerpt="cat .env")],
    )


class FakeGrok:
    """Stands in for the scorers, the summariser and the optimizer."""

    def __init__(self) -> None:
        self.scored: list[str] = []
        self.summarised: list[str] = []
        self.spend = 0.0
        self.release = asyncio.Event()
        self.release.set()

    async def score_run(self, run, events) -> list[ScoreResult]:
        self.scored.append(run.id)
        self.spend += 0.01
        return [failing_score(run.id)]

    async def summarize_run(self, run, events) -> str:
        self.summarised.append(run.id)
        return f"{len(events)} steps"

    async def run_optimizer(self, runs, events_by_run, scores, factory_dir) -> tuple[Cluster, Proposal]:
        await self.release.wait()
        assert events_by_run.keys() == {run.id for run in runs}
        cluster = Cluster(
            id="c1",
            scorer=scores[0].scorer,
            title="Agents read .env",
            run_ids=[score.run_id for score in scores],
            teammate_ids=["dime"],
        )
        proposal = Proposal(
            id="made-up-by-grok",
            cluster_id="c1",
            title="Block reads of .env",
            problem="Agents read .env",
            solution="Add a guardrail",
            kind="guardrail",
            target_file="factory/guardrails.yaml",
            unified_diff="+ rule",
            created_at=NOW,
        )
        return cluster, proposal

    def collaborators(self, **changes) -> Collaborators:
        parts = {
            "open_pr": open_fake_pr,
            "merge_pr": merge_fake_pr,
            "score_run": self.score_run,
            "summarize_run": self.summarize_run,
            "run_optimizer": self.run_optimizer,
            "current_spend_usd": lambda: self.spend,
        }
        return Collaborators(**(parts | changes))


def test_a_finished_run_is_summarised_and_scored_once(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path, grok.collaborators()) as client:
        ok(client.post("/api/runs", json=run_body()))
        ok(client.post("/api/runs/r1/events", json=[event_body(0, "prompt", text="go")]))
        eventually(lambda: snapshot(client).runs[0].summary == "1 steps")
        assert grok.scored == []
        done = [event_body(1, "done")]
        ok(client.post("/api/runs/r1/events", json=done))
        ok(client.post("/api/runs/r1/events", json=done))
        eventually(lambda: snapshot(client).runs[0].summary == "2 steps" and bool(snapshot(client).scores))
        assert (grok.scored, snapshot(client).grok_spend_usd) == (["r1"], 0.01)
        # Scoring again by hand replaces the verdict instead of adding a second one.
        ok(client.post("/api/runs/r1/score"))
        assert len(snapshot(client).scores) == 1


def test_a_backfilled_run_is_scored_once_after_its_last_batch(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path, grok.collaborators()) as client:
        ok(client.post("/api/runs", json=backfill_body()))
        for seq in range(3):
            ok(client.post("/api/runs/b1/events", json=[event_body(seq, "assistant", "b1")]))
        eventually(lambda: bool(snapshot(client).scores))
        assert grok.scored == ["b1"]


def test_a_follow_up_right_after_done_cancels_the_scoring(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path, grok.collaborators()) as client:
        ok(client.post("/api/runs", json=run_body()))
        ok(client.post("/api/runs/r1/events", json=[event_body(1, "done")]))
        ok(client.post("/api/runs/r1/events", json=[event_body(2, "follow_up", text="more")]))
        time.sleep(0.1)
        assert grok.scored == []


def failing_board(client: TestClient) -> None:
    ok(client.post("/api/runs", json=backfill_body()))
    ok(client.post("/api/runs/b1/score"))


def test_the_optimizer_opens_a_pr_and_apply_merges_it(tmp_path: Path):
    with server(tmp_path, FakeGrok().collaborators()) as client:
        assert client.post("/api/optimizer/run").status_code == 409  # nothing failed yet
        failing_board(client)
        draft = ok(client.post("/api/optimizer/run"))
        assert draft["status"] == "drafting"
        eventually(lambda: snapshot(client).proposals[0].status == "needs_review")
        state = snapshot(client)
        assert [item.id for item in state.proposals] == [draft["id"]]
        assert (state.proposals[0].cluster_id, state.clusters[0].id) == ("c1", "c1")
        applied = ok(client.post(f"/api/proposals/{draft['id']}/apply"))
        assert applied["status"] == "applied"
        assert ok(client.post(f"/api/proposals/{draft['id']}/apply")) == applied


def test_a_failed_pr_keeps_the_diff_and_says_so(tmp_path: Path):
    def broken(proposal: Proposal) -> Proposal:
        raise FactoryGitError("gh: not logged in")

    grok = FakeGrok()
    with server(tmp_path, grok.collaborators(open_pr=broken)) as client:
        failing_board(client)
        apply = f"/api/proposals/{ok(client.post('/api/optimizer/run'))['id']}/apply"
        eventually(lambda: snapshot(client).proposals[0].status == "failed")
        response = client.post(apply)
        assert (response.status_code, response.json()["detail"]) == (502, "gh: not logged in")
        proposal = snapshot(client).proposals[0]
        assert proposal.unified_diff == "+ rule"
        assert proposal.solution == "Add a guardrail\n\nPR creation failed: gh: not logged in"
    with server(tmp_path, grok.collaborators()) as client:  # the same draft, without paying Grok again
        opened = ok(client.post(apply))
        assert (opened["status"], opened["solution"]) == ("needs_review", "Add a guardrail")
        assert ok(client.post(apply))["status"] == "applied"


def test_a_merge_that_did_not_reach_this_laptop_says_so_and_can_be_repaired(tmp_path: Path):
    outcomes = iter([LocalSyncFailed("merged, but factory/ was not updated"), None])

    def merge(proposal: Proposal) -> Proposal:
        if (error := next(outcomes)) is not None:
            raise error
        return merge_fake_pr(proposal)

    with server(tmp_path, FakeGrok().collaborators(merge_pr=merge)) as client:
        failing_board(client)
        apply = f"/api/proposals/{ok(client.post('/api/optimizer/run'))['id']}/apply"
        eventually(lambda: snapshot(client).proposals[0].status == "needs_review")
        assert client.post(apply).status_code == 502
        assert snapshot(client).proposals[0].status == "applied"
        assert ok(client.post(apply))["status"] == "applied"


def test_two_clicks_on_apply_merge_once(tmp_path: Path):
    entered, release = threading.Event(), threading.Event()
    merges: list[str] = []

    def merge(proposal: Proposal) -> Proposal:
        merges.append(proposal.id)
        entered.set()
        release.wait(3)
        return merge_fake_pr(proposal)

    with server(tmp_path, FakeGrok().collaborators(merge_pr=merge)) as client:
        failing_board(client)
        apply = f"/api/proposals/{ok(client.post('/api/optimizer/run'))['id']}/apply"
        eventually(lambda: snapshot(client).proposals[0].status == "needs_review")
        with ThreadPoolExecutor() as pool:
            first = pool.submit(client.post, apply)
            assert entered.wait(3)
            assert client.post(apply).status_code == 409
            release.set()
            assert ok(first.result())["status"] == "applied"
        assert len(merges) == 1


def test_a_failed_merge_leaves_the_proposal_open(tmp_path: Path):
    def broken(proposal: Proposal) -> Proposal:
        raise FactoryGitError("merge conflict")

    with server(tmp_path, FakeGrok().collaborators(merge_pr=broken)) as client:
        failing_board(client)
        draft = ok(client.post("/api/optimizer/run"))
        eventually(lambda: snapshot(client).proposals[0].status == "needs_review")
        response = client.post(f"/api/proposals/{draft['id']}/apply")
        assert (response.status_code, response.json()["detail"]) == (502, "merge conflict")
        assert snapshot(client).proposals[0].status == "needs_review"


def test_only_one_optimizer_runs_at_a_time_and_a_restart_fails_a_stuck_draft(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path, grok.collaborators()) as client:
        failing_board(client)
        grok.release.clear()
        ok(client.post("/api/optimizer/run"))
        assert client.post("/api/optimizer/run").status_code == 409
    with server(tmp_path) as client:
        assert snapshot(client).proposals[0].status == "failed"


def test_the_server_runs_before_the_grok_modules_land(client: TestClient):
    ok(client.post("/api/runs", json=backfill_body()))
    ok(client.post("/api/runs/b1/events", json=[event_body(0, "prompt", "b1")]))
    assert client.post("/api/runs/b1/score").status_code == 503
    assert client.post("/api/optimizer/run").status_code == 503


def test_a_recorded_session_replays_badged_and_view_only(tmp_path: Path):
    recording = tmp_path / "demo.jsonl"
    live = Settings(data_dir=tmp_path, record_file=recording, collaborators=NOTHING_LANDED)
    with TestClient(create_app(live)) as client:
        ask(client)
    replay = Settings(data_dir=tmp_path / "unused", replay_file=recording, collaborators=NOTHING_LANDED)
    with TestClient(create_app(replay)) as client:
        eventually(lambda: bool(snapshot(client).questions))
        state = snapshot(client)
        assert (state.mode, state.runs[0].mode, state.runs[0].steerable) == ("replay", "replay", False)
        assert len(ok(client.get("/api/runs/r1/events"))) == 1
        assert client.post("/api/tasks", json={"title": "x"}).status_code == 409
    assert not (tmp_path / "unused").exists()


def test_openapi_describes_the_socket_messages(client: TestClient):
    schemas = ok(client.get("/openapi.json"))["components"]["schemas"]
    assert {"WsMessage", "BridgeCommand", "Snapshot", "RunEvent", "FactoryFiles"} <= schemas.keys()


# --- regressions found in review ---


def statuses(client: TestClient, run_id: str = "r1") -> tuple[str, str]:
    state = snapshot(client)
    run = next(run for run in state.runs if run.id == run_id)
    return run.status, next(task.status for task in state.tasks if task.id == run.task_id)


def post_events(client: TestClient, *events: dict, run_id: str = "r1") -> None:
    ok(client.post(f"/api/runs/{run_id}/events", json=list(events)))


def test_a_follow_up_resumes_a_finished_run_without_waiting_for_the_bridge_to_echo_it(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path, grok.collaborators()) as client:
        ok(client.post("/api/runs", json=run_body()))
        with client.websocket_connect("/ws/bridge/r1") as bridge:
            post_events(client, event_body(1, "done"))
            ok(client.post("/api/runs/r1/follow_up", json={"text": "more", "by": "taskov"}))
            assert bridge.receive_json()["text"] == "more"
            assert statuses(client) == ("running", "in_progress")
            time.sleep(0.1)
            assert grok.scored == []  # the first `done` was not the end
            later = datetime(2026, 12, 18, 14, 0, tzinfo=UTC)
            post_events(client, event_body(2, "assistant"), event_body(3, "done", ts=later.isoformat()))
            assert statuses(client) == ("done", "done")
            assert snapshot(client).runs[0].ended_at == later


def test_a_follow_up_settles_the_open_question(client: TestClient):
    ask(client)
    ok(client.post("/api/runs/r1/follow_up", json={"text": "use 8000", "by": "taskov"}))
    question = snapshot(client).questions[0]
    assert (question.answer, question.answered_by) == ("use 8000", "taskov")
    post_events(client, event_body(2, "assistant"), event_body(3, "done"))
    assert statuses(client) == ("done", "done")


def test_a_finished_run_whose_bridge_is_gone_takes_no_follow_up(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    post_events(client, event_body(1, "done"))
    response = client.post("/api/runs/r1/follow_up", json={"text": "more", "by": "taskov"})
    assert response.status_code == 409
    assert statuses(client) == ("done", "done")


def test_agent_activity_after_done_means_it_is_running_again(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    post_events(client, event_body(1, "done"), event_body(2, "tool_call", tool="Bash"))
    assert statuses(client) == ("running", "in_progress")


def test_a_slow_first_summary_never_replaces_the_final_one(tmp_path: Path):
    started: list[int] = []

    async def summarize(run, events) -> str:
        started.append(len(events))
        await asyncio.sleep(0.15 if len(events) == 1 else 0)
        return f"{len(events)} steps"

    with server(tmp_path, FakeGrok().collaborators(summarize_run=summarize)) as client:
        ok(client.post("/api/runs", json=run_body()))
        post_events(client, event_body(0, "prompt"))
        eventually(lambda: started == [1])
        post_events(client, event_body(1, "done"))
        eventually(lambda: started == [1, 2])
        time.sleep(0.2)
        assert snapshot(client).runs[0].summary == "2 steps"


def test_a_command_is_resent_until_the_agent_acts_on_it(client: TestClient):
    question_id = ask(client)
    with client.websocket_connect("/ws/bridge/r1") as bridge:
        ok(client.post(f"/api/questions/{question_id}/answer", json={"answer": "8000", "by": "nikola"}))
        lost = bridge.receive_json()  # sent, but on a dead link the agent never sees it
    post_events(client, event_body(2, "done"))  # the end of the turn that asked: proves nothing
    with client.websocket_connect("/ws/bridge/r1") as bridge:
        assert bridge.receive_json() == lost  # the same id, so the bridge can spot a repeat
        post_events(client, event_body(3, "assistant", text="Using 8000"))
    with client.websocket_connect("/ws/bridge/r1") as bridge:
        ok(client.post("/api/runs/r1/follow_up", json={"text": "next", "by": "taskov"}))
        assert bridge.receive_json()["text"] == "next"


def test_a_run_that_finished_just_before_a_restart_is_still_scored(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path) as client:
        ok(client.post("/api/runs", json=run_body()))
        post_events(client, event_body(1, "done"))
    for _ in range(2):
        with server(tmp_path, grok.collaborators()) as client:
            eventually(lambda client=client: bool(snapshot(client).scores))
    assert grok.scored == ["r1"]


def test_events_that_cannot_be_stored_are_refused_before_they_change_anything(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    bad = json.dumps([event_body(1, "question", text="Port?", args={"x": "\ud800"})])
    headers = {"content-type": "application/json"}
    assert client.post("/api/runs/r1/events", content=bad, headers=headers).status_code == 422
    assert ok(client.get("/api/runs/r1/events")) == []


def test_an_infinite_cost_is_refused():  # it would be saved as null and break the next start
    with pytest.raises(ValidationError):
        RunEvent.model_validate(event_body(1, "assistant", cost_usd=float("inf")))


def test_a_heartbeat_updates_last_seen(client: TestClient):
    def last_seen() -> datetime:
        return next(mate.last_seen for mate in snapshot(client).teammates if mate.id == "jakov")

    with client.websocket_connect("/ws?teammate=jakov") as browser:
        browser.receive_json()
        before = last_seen()
        browser.send_text("heartbeat")
        eventually(lambda: last_seen() > before)


def test_a_relative_recording_path_starts_at_the_repo_root(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FACTORY_RECORD", "data/replay/demo.jsonl")
    assert Settings.from_env().record_file == REPO_ROOT / "data/replay/demo.jsonl"


def test_retrying_an_answered_question_after_a_crash_leaves_the_run_running(tmp_path: Path):
    question = event_body(1, "question", text="Which port?")
    with server(tmp_path) as client:
        question_id = ask(client)
    (tmp_path / "events.jsonl").unlink()  # crashed after saving the state, before the events
    with server(tmp_path) as client:
        ok(client.post(f"/api/questions/{question_id}/answer", json={"answer": "8000", "by": "nikola"}))
        post_events(client, question)
        assert statuses(client) == ("running", "in_progress")


@pytest.mark.parametrize(("kind", "kept"), [("error", "failed"), ("question", "needs_input")])
def test_reposting_a_run_as_done_does_not_hide_a_failure_or_a_question(client: TestClient, kind, kept):
    ok(client.post("/api/runs", json=run_body()))
    post_events(client, event_body(1, kind))
    ok(client.post("/api/runs", json=run_body(status="done")))
    assert statuses(client)[0] == kept


def test_a_run_reposted_as_done_is_scored(tmp_path: Path):
    grok = FakeGrok()
    with server(tmp_path, grok.collaborators()) as client:
        ok(client.post("/api/runs", json=run_body()))
        ok(client.post("/api/runs", json=run_body(status="done", ended_at=NOW)))
        ok(client.post("/api/runs", json=run_body(status="done", ended_at=NOW)))
        eventually(lambda: bool(snapshot(client).scores))
        assert (grok.scored, statuses(client)) == (["r1"], ("done", "done"))


def test_moving_and_unlinking_a_run_leaves_no_stale_links(client: TestClient):
    first, second = (ok(client.post("/api/tasks", json={"title": title}))["id"] for title in "ab")
    ok(client.post("/api/runs", json=run_body(task_id=first)))
    ok(client.patch(f"/api/tasks/{second}", json={"run_id": "r1"}))
    state = snapshot(client)
    assert {task.id: task.run_id for task in state.tasks} == {first: None, second: "r1"}
    assert state.runs[0].task_id == second
    ok(client.patch(f"/api/tasks/{second}", json={"run_id": None}))
    state = snapshot(client)
    assert ([task.run_id for task in state.tasks], state.runs[0].task_id) == ([None, None], None)


def test_late_events_do_not_reopen_what_came_after_them(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    post_events(client, event_body(2, "answer", text="8000"), event_body(3, "done"))
    post_events(client, event_body(0, "prompt"), event_body(1, "question", text="Port?"))
    assert (statuses(client), snapshot(client).questions) == (("done", "done"), [])


def test_a_question_that_arrives_after_the_end_of_its_turn_is_still_asked(client: TestClient):
    ok(client.post("/api/runs", json=run_body()))
    post_events(client, event_body(2, "done"))
    post_events(client, event_body(1, "question", text="Port?"))
    assert statuses(client) == ("needs_input", "needs_input")


def test_replay_shows_only_the_recorded_presence(tmp_path: Path):
    recording = tmp_path / "demo.jsonl"
    with TestClient(create_app(Settings(data_dir=tmp_path, record_file=recording))):
        pass
    with (
        TestClient(create_app(Settings(replay_file=recording))) as client,
        client.websocket_connect("/ws?teammate=dime") as browser,
    ):
        assert not any(mate["online"] for mate in browser.receive_json()["data"]["teammates"])


def test_a_browser_that_has_not_picked_a_teammate_can_watch(client: TestClient):
    with client.websocket_connect("/ws?teammate=") as browser:
        assert browser.receive_json()["type"] == "snapshot"


def test_a_broken_spend_ledger_does_not_stop_the_server(tmp_path: Path):
    def broken() -> float:
        raise ValueError("corrupt spend.json")

    with server(tmp_path, FakeGrok().collaborators(current_spend_usd=broken)) as client:
        failing_board(client)
        assert len(snapshot(client).scores) == 1
