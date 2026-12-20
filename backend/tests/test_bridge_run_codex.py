"""bridge.run driving a FAKE `codex exec --json`: one process per turn, `exec resume` for the rest."""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.schemas import BridgeCommand, EventKind, Harness, RunEvent
from bridge import redact
from bridge import run as bridge_run
from bridge.parsers import Usage, event_id
from tests.test_bridge_run_claude import MockServer, Steering, _until

FAKE_CODEX = textwrap.dedent(
    r"""
    import json, os, sys, time

    argv = sys.argv[1:]
    prompt = sys.stdin.read()
    with open(os.environ["FAKE_CALLS_OUT"], "a") as out:
        out.write(json.dumps({"argv": argv, "stdin": prompt}) + "\n")

    def emit(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    def message(text, phase):
        item = {"id": "i", "type": "agent_message", "text": text, "phase": phase}
        emit({"type": "item.completed", "item": item})

    if "resume" not in argv:
        emit({"type": "thread.started", "thread_id": "th-1"})
    emit({"type": "turn.started"})
    last = prompt.strip().splitlines()[-1]
    if "slow" in last:
        time.sleep(1.0)
    if "crash" in last:
        sys.stderr.write("codex: model overloaded\n")
        sys.exit(2)
    message("Looking around.", "commentary")
    if "ask" in last:
        message("Need input.\nQUESTION: Which db?\nOPTIONS: sqlite | postgres", "final_answer")
    else:
        message("done: " + last, "final_answer")
    emit({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 50,
          "output_tokens": 10, "reasoning_output_tokens": 0}})
    """
)


def fake_parse_line(line: str, run_id: str, seq_start: int) -> list[RunEvent]:
    data = json.loads(line)
    item = data.get("item") or {}
    if data.get("type") == "item.completed" and item.get("type") == "agent_message":
        return [
            RunEvent(
                id=event_id(run_id, seq_start),
                run_id=run_id,
                seq=seq_start,
                ts=datetime.now(UTC),
                kind="assistant",
                text=item["text"],
            )
        ]
    return []


def fake_thread_id(line: str) -> str | None:
    data = json.loads(line)
    return data.get("thread_id") if data.get("type") == "thread.started" else None


def fake_parse_usage(line: str) -> Usage | None:
    data = json.loads(line)
    if data.get("type") != "turn.completed":
        return None
    return Usage(tokens_in=data["usage"]["input_tokens"], tokens_out=data["usage"]["output_tokens"])


@pytest.fixture(autouse=True)
def _fakes(monkeypatch):
    monkeypatch.setattr(redact, "redact_text", lambda text: text)
    monkeypatch.setattr(redact, "redact_args", lambda args: dict(args))
    monkeypatch.setattr(bridge_run, "KILL_GRACE_S", 1.0)


@pytest.fixture
def codex(tmp_path, monkeypatch):
    fake = tmp_path / "fake_codex.py"
    fake.write_text(FAKE_CODEX)
    calls = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CALLS_OUT", str(calls))
    cwd = tmp_path / "work"
    cwd.mkdir()

    class Codex:
        server = MockServer()
        steering = Steering()

        def calls(self) -> list[dict]:
            return [json.loads(line) for line in calls.read_text().splitlines()]

        def make(self, prompt: str, *, idle_timeout: float = 0.3) -> bridge_run.Bridge:
            driver = bridge_run.CodexDriver(
                program=[sys.executable, str(fake)],
                cwd=cwd,
                instructions="PROTOCOL TEXT",
                model="gpt-test",
                thread_id_of=fake_thread_id,
            )
            run = bridge_run.new_run(harness=Harness.CODEX, teammate_id="dime", prompt=prompt, cwd=cwd)
            return bridge_run.Bridge(
                run,
                driver,
                prompt=prompt,
                parse_line=fake_parse_line,
                parse_usage=fake_parse_usage,
                sink=bridge_run.ServerSink(
                    httpx.AsyncClient(transport=httpx.MockTransport(self.server.handler))
                ),
                commands=self.steering.commands,
                idle_timeout=idle_timeout,
            )

    Codex.cwd = cwd
    return Codex()


async def test_a_question_is_answered_through_exec_resume(codex):
    task = asyncio.create_task(codex.make("please ask").run())
    await _until(lambda: codex.server.of(EventKind.QUESTION))
    [question] = codex.server.of(EventKind.QUESTION)
    assert (question.text, question.args) == ("Which db?", {"options": ["sqlite", "postgres"]})

    await codex.steering.queue.put(BridgeCommand(id="cmd-1", type="answer", text="sqlite", by="nikola"))
    assert await asyncio.wait_for(task, 20) == 0

    assert codex.server.kinds() == [
        "prompt",
        "assistant",
        "assistant",
        "question",
        "answer",
        "assistant",
        "assistant",
        "done",
    ]
    first, second = codex.calls()
    assert first["argv"] == [
        "exec",
        "--json",
        "--skip-git-repo-check",
        "-s",
        "workspace-write",
        "-m",
        "gpt-test",
        "-C",
        str(Path(codex.cwd)),
        "-",
    ]
    assert first["stdin"].startswith("PROTOCOL TEXT") and first["stdin"].rstrip().endswith("please ask")
    assert second["argv"] == [
        "exec",
        "resume",
        "--json",
        "--skip-git-repo-check",
        "-c",
        'sandbox_mode="workspace-write"',
        "-m",
        "gpt-test",
        "th-1",
        "-",
    ]
    assert second["stdin"] == "sqlite"

    run = codex.server.runs[-1]
    assert run.id.startswith("cx-") and run.harness is Harness.CODEX and run.steerable
    assert (run.tokens_in, run.tokens_out, run.cost_usd) == (200, 20, 0), "codex usage is per turn: summed"


async def test_a_follow_up_during_a_turn_runs_right_after_it(codex):
    task = asyncio.create_task(codex.make("slow start").run())
    await _until(lambda: codex.server.of(EventKind.PROMPT))
    await codex.steering.queue.put(
        BridgeCommand(id="cmd-2", type="follow_up", text="and then this", by="taskov")
    )
    assert await asyncio.wait_for(task, 20) == 0

    assert codex.server.kinds() == [
        "prompt",
        "follow_up",
        "assistant",
        "assistant",
        "assistant",
        "assistant",
        "done",
    ], "no done between the turns: the follow-up was already waiting"
    assert codex.server.of(EventKind.ASSISTANT)[-1].text == "done: and then this"
    assert [call["argv"][1] for call in codex.calls()] == ["--json", "resume"]


async def test_a_failed_turn_is_an_error_with_stderr(codex):
    assert await asyncio.wait_for(codex.make("crash please").run(), 20) == 1
    assert codex.server.kinds() == ["prompt", "error"]
    error = codex.server.of(EventKind.ERROR)[0].text or ""
    assert "exit code 2" in error and "model overloaded" in error


async def test_stop_ends_a_running_turn(codex):
    bridge = codex.make("slow work")
    task = asyncio.create_task(bridge.run())
    await _until(lambda: codex.server.of(EventKind.PROMPT))
    await asyncio.sleep(0.3)  # the fake codex is mid-turn
    await codex.steering.queue.put(BridgeCommand(id="cmd-3", type="stop", by="nikola"))

    assert await asyncio.wait_for(task, 20) == 0
    assert codex.server.kinds()[-1] == "done"
    assert bridge.driver.returncode is not None
