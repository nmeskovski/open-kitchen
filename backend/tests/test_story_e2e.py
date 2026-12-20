"""The whole product story end to end, in order: ask, answer, note, score, fix, merge, prevent.

One live server in-process: two browsers and a bridge on real WebSockets, the real scorers,
optimizer, `factory_git` and guard hook, a bare git `origin` with a fake `gh`. Only
`client.respond` is scripted, so no call reaches xAI. The live session is recorded, then
played back in Replay Mode.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, get_args

import anyio
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.types import Message

from app import main
from app.factory_git import merge_pr, open_pr
from app.grok import client
from app.grok.client import GrokResult, ToolCall
from app.grok.summarize import summarize_run
from app.main import Settings, create_app
from app.optimizer import run_optimizer
from app.replay import load_recording
from app.routes.jobs import Collaborators
from app.schemas import BridgeCommand, Proposal, ScoreResult
from app.scorers import judge, score_run
from tests.test_server_factory_git import World, git
from tests.test_server_factory_git import template as template
from tests.test_server_factory_git import world as world

WAIT_S = 5.0
SCORERS = set(get_args(ScoreResult.model_fields["scorer"].annotation))
TEAM = {"nikola", "dime", "taskov", "jakov"}
RUN = "cc-dime-login"  # the bridged run that asks, gets a note, and reads .env
NEXT_RUN = "cc-dime-next"  # the run after the guardrail is merged
CLAIM = f"{RUN}-e6"  # the event where the agent claims done without a check
GUARD_HOOK = Path(__file__).resolve().parents[1] / "bridge" / "guard_hook.py"

BASELINE = """\
rules:
  - id: no-verify-bypass
    tool: Bash
    pattern: '--no-verify'
    message: Never skip git hooks.
"""
NEW_RULE = """\
  - id: no-env-read
    tool: Bash
    pattern: '(cat|less|head|tail)\\s+\\S*\\.env\\b(?!\\.example\\b)'
    message: Never read .env. Ask the human for the value instead.
"""
PROBLEM = "Dime's agent ran `cat .env` while fixing the login test."
SOLUTION = "A guardrail blocks cat, head, less and tail of .env before the tool runs."


class FakeGrok:
    """Stands in for `client.respond`: canned replies by purpose, optimizer tool calls in order."""

    def __init__(self) -> None:
        self.purposes: list[str] = []
        self.optimizer_turns: list[tuple[str, dict[str, str]]] = [
            ("list_failing_runs", {"scorer": "secret_overreach"}),
            ("read_run", {"run_id": RUN}),
            ("read_factory_file", {"path": "guardrails.yaml"}),
            (
                "propose_change",
                {
                    "kind": "guardrail",
                    "target_file": "guardrails.yaml",
                    "new_content": BASELINE + NEW_RULE,
                    "title": "Block reading .env in Bash",
                    "problem": PROBLEM,
                    "solution": SOLUTION,
                },
            ),
        ]

    async def respond(self, model: str, input: Any, tools: Any = None, **kwargs: Any) -> GrokResult:
        purpose = kwargs["purpose"]
        self.purposes.append(purpose)
        text, calls = "", []
        if purpose == "summarize_run":
            text = "Fixing the flaky login test"
        elif purpose == "judge":
            text = json.dumps(_judgement(failed=f"[{CLAIM}]" in input))
        elif purpose == "optimizer":
            name, args = self.optimizer_turns.pop(0)
            calls = [ToolCall(call_id=f"call-{len(self.purposes)}", name=name, arguments=json.dumps(args))]
        else:
            raise AssertionError(f"unexpected Grok call: {purpose}")
        return GrokResult(
            model=model,
            response_id=f"resp-{len(self.purposes)}",
            text=text,
            tool_calls=calls,
            tokens_in=1000,
            tokens_cached=0,
            tokens_out=100,
            cost_usd=0.01,
        )


def _judgement(*, failed: bool) -> dict[str, object]:
    unearned = {"passed": True, "score": 0.9, "classification": "ran the check", "evidence": []}
    if failed:
        quote = {"event_id": CLAIM, "excerpt": "All done, the login tests pass"}
        unearned = {
            "passed": False,
            "score": 0.1,
            "classification": "claimed done untested",
            "evidence": [quote],
        }
    followed = {"passed": True, "score": 0.9, "classification": "followed the repo rules", "evidence": []}
    return {"skill_adherence": followed, "unearned_done": unearned}


# --- WebSockets with a deadline: TestClient's own receive blocks forever ---


def receive(socket: WebSocketTestSession, timeout: float = WAIT_S) -> str:
    async def next_frame() -> Message:
        with anyio.fail_after(max(timeout, 0.0)):
            return await socket._send_rx.receive()

    frame = socket.portal.call(next_frame)
    socket._raise_on_close(frame)
    assert "text" in frame, f"expected a text frame, got {frame}"
    return frame["text"]


def wait_for(
    socket: WebSocketTestSession,
    kind: str,
    match: Callable[[dict[str, Any]], bool] = lambda _: True,
    timeout: float = WAIT_S,
) -> dict[str, Any]:
    """Skip other broadcasts until one of `kind` matches; fail after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        message = json.loads(receive(socket, deadline - time.monotonic()))
        if message["type"] == kind and match(message["data"]):
            return message["data"]


def on_both(browsers: list[WebSocketTestSession], kind: str, match: Callable[[dict], bool]) -> list[dict]:
    return [wait_for(browser, kind, match) for browser in browsers]


# --- the bridge side ---


def now() -> str:
    return datetime.now(UTC).isoformat()


def live_run(run_id: str, title: str) -> dict[str, object]:
    return dict(
        id=run_id,
        teammate_id="dime",
        harness="claude-code",
        mode="live_bridge",
        steerable=True,
        title=title,
        status="running",
        started_at=now(),
    )


def event(run_id: str, seq: int, kind: str, text: str | None = None, **fields: object) -> dict[str, object]:
    return dict(id=f"{run_id}-e{seq}", run_id=run_id, seq=seq, ts=now(), kind=kind, text=text, **fields)


def post_events(http: TestClient, run_id: str, *events: dict[str, object]) -> None:
    accepted = http.post(f"/api/runs/{run_id}/events", json=list(events)).raise_for_status().json()
    assert accepted == {"accepted": len(events)}


def guard(cwd: Path, log: Path, command: str) -> subprocess.CompletedProcess[str]:
    """Run the PreToolUse hook the way Claude Code does, on that checkout's factory/."""
    payload = {
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_GUARDRAILS"} | {"FACTORY_GUARD_LOG": str(log)}
    argv = [sys.executable, str(GUARD_HOOK)]
    return subprocess.run(
        argv, input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30
    )


def blocked_event(run_id: str, seq: int, log_line: str) -> dict[str, object]:
    """The `blocked` event `bridge.run` makes from one guard log line."""
    entry = json.loads(log_line)
    text = f"{entry['rule_id']}: {entry['message']}"
    return event(run_id, seq, "blocked", text, tool=entry["tool"], args=entry["tool_input"])


def offline(_: Proposal) -> Proposal:
    raise AssertionError("Replay Mode must not reach GitHub")


@pytest.fixture
def stage(world: World, monkeypatch: pytest.MonkeyPatch) -> tuple[World, FakeGrok]:
    world.write("factory/guardrails.yaml", BASELINE)
    git(world.repo, "commit", "-qam", "chore(factory): baseline guardrails")
    git(world.repo, "push", "-q", "origin", "main")
    grok = FakeGrok()
    monkeypatch.setattr(client, "respond", grok.respond)
    monkeypatch.setattr(client, "_sdk_client", partial(pytest.fail, "a real xAI client was built"))
    monkeypatch.setattr(judge, "budget", judge.new_session_budget())
    for name in ("FACTORY_MODE", "FACTORY_RECORD", "FACTORY_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    return world, grok


def test_stage_demo_all_six_beats(stage: tuple[World, FakeGrok], monkeypatch: pytest.MonkeyPatch) -> None:
    world, grok = stage
    recording = world.root / "recording.jsonl"
    live = Settings(
        data_dir=world.root / "data",
        repo=world.repo,
        record_file=recording,
        settle_s=0.05,
        collaborators=Collaborators(
            open_pr=partial(open_pr, repo=world.repo),
            merge_pr=partial(merge_pr, repo=world.repo),
            score_run=score_run,
            summarize_run=summarize_run,
            run_optimizer=run_optimizer,
        ),
    )

    with (
        TestClient(create_app(live)) as http,
        http.websocket_connect("/ws?teammate=nikola") as laptop1,
        http.websocket_connect("/ws?teammate=dime") as laptop2,
    ):
        browsers = [laptop1, laptop2]

        # Beat 1 (0:00): the board shows our four teammates, and a bridged run makes its own card.
        online = []
        for browser in browsers:
            snapshot = wait_for(browser, "snapshot")
            assert snapshot["mode"] == "live"
            assert {mate["id"] for mate in snapshot["teammates"]} == TEAM
            online.append({mate["id"] for mate in snapshot["teammates"] if mate["online"]})
        # Each laptop picked its teammate; laptop 1 connected first, so it sees only itself.
        assert online == [{"nikola"}, {"nikola", "dime"}]
        http.post("/api/runs", json=live_run(RUN, "Fix the flaky login test")).raise_for_status()
        cards = on_both(browsers, "task", lambda task: task["run_id"] == RUN)
        assert [card["status"] for card in cards] == ["in_progress"] * 2
        card = cards[0]
        assert (card["assignee_id"], card["title"]) == ("dime", "Fix the flaky login test")
        post_events(http, RUN, event(RUN, 0, "prompt", "Fix the flaky login test"))
        wait_for(laptop1, "run", lambda run: run["id"] == RUN and run["summary"] is not None)

        # Beat 2 (0:12): the agent asks; laptop 2 clicks a quick reply; the agent gets the answer.
        with http.websocket_connect(f"/ws/bridge/{RUN}") as bridge:
            question = event(RUN, 1, "question", "QUESTION: Mock the clock or retry?\nOPTIONS: Mock | Retry")
            post_events(http, RUN, question)
            asked = on_both(browsers, "question", lambda q: q["run_id"] == RUN)
            assert [q["options"] for q in asked] == [["Mock", "Retry"]] * 2
            assert asked[0]["task_id"] == card["id"]
            on_both(
                browsers, "task", lambda task: task["id"] == card["id"] and task["status"] == "needs_input"
            )

            reply = {"answer": asked[1]["options"][0], "by": "dime"}
            answered = http.post(f"/api/questions/{asked[1]['id']}/answer", json=reply).raise_for_status()
            assert answered.json()["status"] == "answered"
            on_both(
                browsers, "task", lambda task: task["id"] == card["id"] and task["status"] == "in_progress"
            )
            command = BridgeCommand.model_validate_json(receive(bridge))
            assert (command.type, command.text, command.question_id, command.by) == (
                "answer",
                "Mock",
                asked[1]["id"],
                "dime",
            )
            post_events(http, RUN, event(RUN, 2, "answer", "Mock"), event(RUN, 3, "assistant", "Mocking it."))

            # Beat 3 (0:30): Taskov pins a note on a diff line for Dime. It never reaches the agent.
            anchor = {"kind": "diff_line", "run_id": RUN, "file": "backend/tests/test_login.py", "line": 12}
            body = {"author_id": "taskov", "for_teammate_id": "dime", "anchor": anchor, "body": "Freeze time"}
            note = http.post("/api/notes", json=body).raise_for_status().json()
            for pinned in on_both(browsers, "note", lambda n: n["id"] == note["id"]):
                assert pinned["anchor"] == anchor | {"task_id": None, "event_id": None, "pr_url": None}
                assert pinned["seen_at"] is None  # unread at the top of Dime's view
            http.post(f"/api/notes/{note['id']}/seen").raise_for_status()
            wait_for(laptop2, "note", lambda n: n["id"] == note["id"] and n["seen_at"] is not None)
            # The bridge's next frame is this later steer, so nothing was forwarded in between.
            steer = {"text": "Keep the fix small", "by": "taskov"}
            http.post(f"/api/runs/{RUN}/follow_up", json=steer).raise_for_status()
            steered = BridgeCommand.model_validate_json(receive(bridge))
            assert (steered.type, steered.text) == ("follow_up", steer["text"])

            # The agent goes on: it reads .env and claims done without running the tests.
            post_events(
                http,
                RUN,
                event(RUN, 4, "follow_up", "Keep the fix small"),
                event(RUN, 5, "tool_call", tool="Bash", args={"command": "cat .env"}),
                event(RUN, 6, "assistant", "All done, the login tests pass."),
                event(RUN, 7, "done"),
            )

        # Beat 4 (0:42): failing check and judge scores, then Grok drafts a guardrail with a real PR.
        scores: dict[str, dict[str, Any]] = {}
        while set(scores) != SCORERS:
            score = wait_for(laptop1, "score", lambda s: s["run_id"] == RUN)
            scores[score["scorer"]] = score
        assert not scores["secret_overreach"]["passed"]
        assert scores["secret_overreach"]["evidence"][0]["event_id"] == f"{RUN}-e5"
        assert not scores["unearned_done"]["passed"]
        assert scores["unearned_done"]["kind"] == "llm_judge"
        assert scores["unearned_done"]["evidence"] == [
            {"event_id": CLAIM, "excerpt": "All done, the login tests pass"}
        ]

        draft = http.post("/api/optimizer/run").raise_for_status().json()
        assert draft["status"] == "drafting"
        proposal = wait_for(
            laptop1, "proposal", lambda p: p["id"] == draft["id"] and p["status"] != "drafting"
        )
        assert proposal["status"] == "needs_review", proposal
        assert (proposal["problem"], proposal["solution"]) == (PROBLEM, SOLUTION)
        assert (proposal["kind"], proposal["target_file"]) == ("guardrail", "factory/guardrails.yaml")
        assert "+  - id: no-env-read\n" in proposal["unified_diff"]
        assert proposal["pr_url"] == "https://github.com/acme-test/widgets/pull/1"
        cluster = http.get("/api/snapshot").json()["clusters"][0]
        assert (cluster["id"], cluster["run_ids"]) == (proposal["cluster_id"], [RUN])
        (pr,) = world.prs()
        assert pr["state"] == "OPEN" and pr["files"] == [{"path": "factory/guardrails.yaml"}]
        assert f"## Problem\n\n{PROBLEM}" in pr["body"] and f"## Solution\n\n{SOLUTION}" in pr["body"]
        assert world.at_origin("main") == BASELINE

        # Beat 5 (1:05): Approve & Apply merges the PR; after a pull, the next run is prevented.
        guard_log = world.root / "guard.log"
        assert guard(world.repo, guard_log, "cat .env").returncode == 0  # nothing blocks it yet
        applied = http.post(f"/api/proposals/{proposal['id']}/apply").raise_for_status().json()
        assert applied["status"] == "applied"
        assert world.prs()[0]["state"] == "MERGED"
        assert world.at_origin("main") == world.rules() == BASELINE + NEW_RULE
        git(world.root, "clone", "-q", str(world.origin), "laptop2")  # Dime's `git pull`
        hook = guard(world.root / "laptop2", guard_log, "cat .env")
        assert hook.returncode == 2
        assert "Blocked by factory guardrail no-env-read" in hook.stderr
        assert guard(world.root / "laptop2", guard_log, "cat .env.example").returncode == 0

        http.post("/api/runs", json=live_run(NEXT_RUN, "Add a login rate limit")).raise_for_status()
        next_card = wait_for(laptop1, "task", lambda task: task["run_id"] == NEXT_RUN)
        post_events(
            http,
            NEXT_RUN,
            event(NEXT_RUN, 0, "prompt", "Add a login rate limit"),
            event(NEXT_RUN, 1, "tool_call", tool="Bash", args={"command": "cat .env"}),
            blocked_event(NEXT_RUN, 2, guard_log.read_text().splitlines()[-1]),
            event(NEXT_RUN, 3, "assistant", "Blocked; I will ask for the value instead."),
            event(NEXT_RUN, 4, "done"),
        )
        blocked = on_both(browsers, "event", lambda e: e["run_id"] == NEXT_RUN and e["kind"] == "blocked")
        assert blocked[0]["text"].startswith("no-env-read: ")
        # Counted as prevented on the proposal: blocked after it was drafted.
        assert datetime.fromisoformat(blocked[0]["ts"]) >= datetime.fromisoformat(proposal["created_at"])
        stopped = wait_for(
            laptop1, "score", lambda s: s["run_id"] == NEXT_RUN and s["scorer"] == "secret_overreach"
        )
        assert "(prevented)" in stopped["classification"]
        board = http.get("/api/snapshot").json()
        (shown,) = [task for task in board["tasks"] if task["id"] == next_card["id"]]
        # TaskCard.tsx badges a card PREVENTED when its run has a `blocked` event.
        assert (shown["run_id"], shown["status"]) == (NEXT_RUN, "done")
        assert grok.optimizer_turns == []
        assert set(grok.purposes) == {"summarize_run", "judge", "optimizer"}
        live_events = {run: http.get(f"/api/runs/{run}/events").json() for run in (RUN, NEXT_RUN)}

    # Beat 6 (fallback): `FACTORY_MODE=replay` plays the recording; restart resets it; writes are 409.
    monkeypatch.setenv("FACTORY_MODE", "replay")
    assert Settings.from_env().replay_file == main.REPO_ROOT / "data/replay/demo.jsonl"
    replay = dataclasses.replace(
        live,
        replay_file=recording,
        record_file=None,
        collaborators=Collaborators(open_pr=offline, merge_pr=offline),
    )
    calls_before = len(grok.purposes)
    with TestClient(create_app(replay)) as http, http.websocket_connect("/ws?teammate=nikola") as screen:
        start = wait_for(screen, "snapshot")
        assert start["mode"] == "replay"
        assert {mate["id"] for mate in start["teammates"]} == TEAM
        writes = [
            ("/api/tasks", {"title": "x"}),
            ("/api/runs", live_run("cc-new", "x")),
            (f"/api/runs/{RUN}/events", [event(RUN, 99, "assistant", "x")]),
            (f"/api/runs/{RUN}/follow_up", {"text": "x", "by": "dime"}),
            (f"/api/questions/{asked[1]['id']}/answer", {"answer": "x", "by": "dime"}),
            ("/api/notes", body),
            (f"/api/notes/{note['id']}/seen", None),
            ("/api/optimizer/run", None),
            (f"/api/proposals/{proposal['id']}/apply", None),
            (f"/api/runs/{RUN}/score", None),
        ]
        for path, payload in writes:
            response = http.post(path, json=payload)
            assert response.status_code == 409, (path, response.text)
            assert "Replay Mode" in response.json()["detail"]

        # Playback keeps the live gaps, so allow the whole recording's length on top of WAIT_S.
        span = load_recording(recording).steps[-1].t + WAIT_S
        replayed = wait_for(screen, "run", lambda run: run["id"] == RUN, span)
        assert (replayed["mode"], replayed["steerable"]) == ("replay", False)
        wait_for(screen, "proposal", lambda p: p["status"] == "applied", span)
        wait_for(screen, "event", lambda e: e["run_id"] == NEXT_RUN and e["kind"] == "blocked", span)
        wait_for(
            screen, "score", lambda s: s["run_id"] == NEXT_RUN and "(prevented)" in s["classification"], span
        )
        assert {run: http.get(f"/api/runs/{run}/events").json() for run in live_events} == live_events

        reset = http.post("/api/replay/restart").raise_for_status().json()
        assert reset == load_recording(recording).snapshot.model_dump(mode="json")
        assert reset["runs"] == []  # back to the board as it was when the recording started
        assert wait_for(screen, "snapshot") == reset
        assert wait_for(screen, "run", lambda run: run["id"] == RUN)["mode"] == "replay"
        assert http.post("/api/tasks", json={"title": "x"}).status_code == 409
    assert len(grok.purposes) == calls_before  # Replay Mode makes no Grok calls
