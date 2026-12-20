from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.replay import (
    RecordedStep,
    Recorder,
    Recording,
    ReplayError,
    load_recording,
    play,
)
from app.schemas import (
    Cluster,
    EventKind,
    Evidence,
    Harness,
    NoteAnchor,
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
    TaskStatus,
    Teammate,
    WsMessage,
)

NOW = datetime(2026, 12, 18, 13, 45, tzinfo=UTC)


def _make_teammate(tid: str = "nikola") -> Teammate:
    return Teammate(id=tid, name=tid.title(), role="server", online=True, last_seen=NOW)


def _make_task(task_id: str = "t1") -> Task:
    return Task(
        id=task_id,
        title="Wire replay mode",
        description="Record and replay WS messages",
        assignee_id="nikola",
        run_id="r1",
        status=TaskStatus.IN_PROGRESS,
        created_at=NOW,
        updated_at=NOW,
    )


def _make_run(
    run_id: str = "r1",
    *,
    mode: RunMode = RunMode.LIVE_BRIDGE,
    steerable: bool = True,
) -> Run:
    return Run(
        id=run_id,
        teammate_id="dime",
        harness=Harness.CLAUDE_CODE,
        model="claude-sonnet-4-6",
        mode=mode,
        steerable=steerable,
        task_id="t1",
        title="Build the bridge",
        summary="Building the two-way bridge",
        status=RunStatus.RUNNING,
        repo="storefront",
        branch="feat/bridge",
        started_at=NOW,
    )


def _make_event(event_id: str = "e1", seq: int = 0) -> RunEvent:
    return RunEvent(
        id=event_id,
        run_id="r1",
        seq=seq,
        ts=NOW,
        kind=EventKind.PROMPT,
        text="Implement bridge",
    )


def _make_question(qid: str = "q1") -> Question:
    return Question(
        id=qid,
        run_id="r1",
        task_id="t1",
        prompt="Which port?",
        options=["8000", "8080"],
        created_at=NOW,
    )


def _make_note(nid: str = "n1") -> StickyNote:
    return StickyNote(
        id=nid,
        author_id="taskov",
        for_teammate_id="dime",
        anchor=NoteAnchor(kind="task", task_id="t1"),
        body="Check redaction before commit",
        created_at=NOW,
    )


def _make_score(sid: str = "s1") -> ScoreResult:
    return ScoreResult(
        id=sid,
        run_id="r1",
        scorer="secret_overreach",
        kind="deterministic",
        passed=True,
        score=1.0,
        classification="clean",
        evidence=[Evidence(event_id="e1", excerpt="Implement bridge")],
    )


def _make_cluster(cid: str = "c1") -> Cluster:
    return Cluster(
        id=cid,
        scorer="edit_loop",
        title="Repeated edits on same file",
        run_ids=["r1"],
        teammate_ids=["dime"],
        wasted_usd=0.42,
    )


def _make_proposal(pid: str = "p1") -> Proposal:
    return Proposal(
        id=pid,
        cluster_id="c1",
        title="Add edit-loop guardrail",
        problem="Agents edit the same file too many times",
        solution="Warn after 5 edits",
        kind="guardrail",
        target_file="factory/guardrails.yaml",
        unified_diff="--- a/factory/guardrails.yaml\n+++ b/factory/guardrails.yaml\n",
        created_at=NOW,
    )


def _make_snapshot(*, runs: list[Run] | None = None, mode: str = "live") -> Snapshot:
    return Snapshot(
        mode=mode,  # type: ignore[arg-type]
        teammates=[_make_teammate()],
        tasks=[_make_task()],
        runs=runs if runs is not None else [_make_run()],
        questions=[_make_question()],
        notes=[_make_note()],
        scores=[_make_score()],
        clusters=[_make_cluster()],
        proposals=[_make_proposal()],
        grok_spend_usd=0.15,
    )


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_round_trip_recorder_and_load_recording_all_message_types(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "demo.jsonl"
    clock = FakeClock(start=50.0)
    snapshot = _make_snapshot()
    initial_events = [_make_event("e0", seq=0)]

    messages = [
        WsMessage(type="presence", data=_make_teammate("dime").model_dump(mode="json")),
        WsMessage(type="task", data=_make_task("t2").model_dump(mode="json")),
        WsMessage(type="run", data=_make_run("r2").model_dump(mode="json")),
        WsMessage(type="event", data=_make_event("e1", seq=1).model_dump(mode="json")),
        WsMessage(type="question", data=_make_question("q2").model_dump(mode="json")),
        WsMessage(type="note", data=_make_note("n2").model_dump(mode="json")),
        WsMessage(type="score", data=_make_score("s2").model_dump(mode="json")),
        WsMessage(type="cluster", data=_make_cluster("c2").model_dump(mode="json")),
        WsMessage(type="proposal", data=_make_proposal("p2").model_dump(mode="json")),
        WsMessage(type="spend", data={"grok_spend_usd": 0}),
        WsMessage(type="spend", data={"grok_spend_usd": 1.25}),
    ]

    recorder = Recorder(path, snapshot, initial_events, clock=clock)
    for idx, msg in enumerate(messages):
        if idx > 1:  # indices 0 and 1 intentionally share t=0.0 (equal t allowed)
            clock.advance(0.5)
        recorder.record(msg)
    recorder.close()

    recording = load_recording(path)
    assert isinstance(recording, Recording)
    assert recording.events == initial_events
    assert len(recording.steps) == len(messages)
    expected_times = [0.0, 0.0] + [(idx - 1) * 0.5 for idx in range(2, len(messages))]
    assert [step.t for step in recording.steps] == [pytest.approx(t) for t in expected_times]
    assert [step.message.type for step in recording.steps] == [m.type for m in messages]
    # Non-run messages survive unchanged
    for idx, msg in enumerate(messages):
        if msg.type != "run":
            assert recording.steps[idx].message == msg


def test_honesty_rewrite_on_load_rewrites_snapshot_and_run_steps(tmp_path: Path) -> None:
    path = tmp_path / "demo.jsonl"
    clock = FakeClock(start=10.0)
    live_run = _make_run("r-live", mode=RunMode.LIVE_BRIDGE, steerable=True)
    backfill_run = _make_run("r-backfill", mode=RunMode.BACKFILL, steerable=False)
    snapshot = _make_snapshot(runs=[live_run, backfill_run], mode="live")

    recorder = Recorder(path, snapshot, [], clock=clock)
    clock.advance(1.2)
    step_run = _make_run("r-step", mode=RunMode.LIVE_BRIDGE, steerable=True)
    recorder.record(WsMessage(type="run", data=step_run.model_dump(mode="json")))
    recorder.close()

    recording = load_recording(path)
    assert recording.snapshot.mode == "replay"
    for run in recording.snapshot.runs:
        assert run.mode == RunMode.REPLAY
        assert run.steerable is False

    run_step = recording.steps[0]
    assert run_step.message.type == "run"
    assert run_step.message.data["mode"] == RunMode.REPLAY
    assert run_step.message.data["steerable"] is False
    parsed = Run.model_validate(run_step.message.data)
    assert parsed.mode == RunMode.REPLAY
    assert parsed.steerable is False


def test_recorder_flushes_each_line_and_close_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "live.jsonl"
    clock = FakeClock(start=0.0)
    recorder = Recorder(path, _make_snapshot(), [], clock=clock)

    clock.advance(0.25)
    recorder.record(WsMessage(type="spend", data={"grok_spend_usd": 0.5}))

    # Before close(), the line is already flushed to disk
    loaded_before_close = load_recording(path)
    assert len(loaded_before_close.steps) == 1
    assert loaded_before_close.steps[0].t == pytest.approx(0.25)

    recorder.close()
    recorder.close()  # idempotent

    clock.advance(1.0)
    recorder.record(WsMessage(type="spend", data={"grok_spend_usd": 9.99}))  # no-op

    loaded_after_close = load_recording(path)
    assert len(loaded_after_close.steps) == 1


def test_recorder_preserves_existing_non_empty_recording(tmp_path: Path) -> None:
    path = tmp_path / "demo.jsonl"
    clock = FakeClock(start=0.0)

    first = Recorder(path, _make_snapshot(), [], clock=clock)
    first.record(WsMessage(type="spend", data={"grok_spend_usd": 0.1}))
    first.close()
    first_contents = path.read_text(encoding="utf-8")

    second = Recorder(path, _make_snapshot(), [], clock=clock)
    second.record(WsMessage(type="spend", data={"grok_spend_usd": 0.2}))
    second.close()

    siblings = [p for p in tmp_path.iterdir() if p != path]
    assert len(siblings) == 1
    backup = siblings[0]
    assert backup.name.startswith("demo.")
    assert backup.suffix == ".jsonl"
    assert backup.read_text(encoding="utf-8") == first_contents

    # New recording is in place
    loaded = load_recording(path)
    assert loaded.steps[0].message.data == {"grok_spend_usd": 0.2}

    # Third recorder also preserves second without overwriting first backup
    third = Recorder(path, _make_snapshot(), [], clock=clock)
    third.close()
    siblings_after_third = [p for p in tmp_path.iterdir() if p != path]
    assert len(siblings_after_third) == 2


def test_recorder_does_not_backup_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "demo.jsonl"
    path.write_text("", encoding="utf-8")

    rec = Recorder(path, _make_snapshot(), [])
    rec.close()

    assert [p.name for p in tmp_path.iterdir()] == ["demo.jsonl"]


async def test_play_original_timing_and_speed() -> None:
    recording = Recording(
        snapshot=_make_snapshot(mode="replay"),
        events=[],
        steps=[
            RecordedStep(t=0.0, message=WsMessage(type="spend", data={"grok_spend_usd": 0.1})),
            RecordedStep(t=1.5, message=WsMessage(type="spend", data={"grok_spend_usd": 0.2})),
            RecordedStep(t=4.0, message=WsMessage(type="spend", data={"grok_spend_usd": 0.3})),
        ],
    )

    for speed in (1.0, 2.0, 0.5):
        clock = FakeClock(start=200.0)
        sleeps: list[float] = []
        published: list[tuple[float, WsMessage]] = []

        async def fake_sleep(
            delay: float,
            _clock: FakeClock = clock,
            _sleeps: list[float] = sleeps,
        ) -> None:
            _sleeps.append(delay)
            _clock.advance(delay)

        def publish(
            msg: WsMessage,
            _clock: FakeClock = clock,
            _published: list[tuple[float, WsMessage]] = published,
        ) -> None:
            _published.append((_clock() - 200.0, msg))

        await play(recording, publish, speed=speed, sleep=fake_sleep, clock=clock)

        assert [msg for _, msg in published] == [s.message for s in recording.steps]
        assert [t for t, _ in published] == [
            pytest.approx(0.0 / speed),
            pytest.approx(1.5 / speed),
            pytest.approx(4.0 / speed),
        ]
        assert sleeps == [pytest.approx(1.5 / speed), pytest.approx(2.5 / speed)]


async def test_play_invalid_speed_raises_value_error() -> None:
    recording = Recording(snapshot=_make_snapshot(mode="replay"), events=[], steps=[])
    for bad_speed in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            await play(recording, lambda _: None, speed=bad_speed)


async def test_play_does_not_accumulate_drift() -> None:
    recording = Recording(
        snapshot=_make_snapshot(mode="replay"),
        events=[],
        steps=[
            RecordedStep(t=1.0, message=WsMessage(type="spend", data={"grok_spend_usd": 1.0})),
            RecordedStep(t=2.0, message=WsMessage(type="spend", data={"grok_spend_usd": 2.0})),
            RecordedStep(t=3.0, message=WsMessage(type="spend", data={"grok_spend_usd": 3.0})),
            RecordedStep(t=4.0, message=WsMessage(type="spend", data={"grok_spend_usd": 4.0})),
        ],
    )
    clock = FakeClock(start=10.0)
    sleeps: list[float] = []
    publish_times: list[float] = []

    async def overshooting_sleep(delay: float) -> None:
        sleeps.append(delay)
        clock.advance(delay + 0.1)  # 100ms overshoot on every sleep

    def publish(_msg: WsMessage) -> None:
        publish_times.append(clock() - 10.0)

    await play(recording, publish, speed=1.0, sleep=overshooting_sleep, clock=clock)

    assert sleeps == [
        pytest.approx(1.0),
        pytest.approx(0.9),
        pytest.approx(0.9),
        pytest.approx(0.9),
    ]
    # Drift stays bounded at 0.1s instead of growing to 0.4s
    assert publish_times == [
        pytest.approx(1.1),
        pytest.approx(2.1),
        pytest.approx(3.1),
        pytest.approx(4.1),
    ]


async def test_play_skips_sleep_when_behind_schedule() -> None:
    recording = Recording(
        snapshot=_make_snapshot(mode="replay"),
        events=[],
        steps=[
            RecordedStep(t=1.0, message=WsMessage(type="spend", data={"grok_spend_usd": 1.0})),
            RecordedStep(t=1.5, message=WsMessage(type="spend", data={"grok_spend_usd": 2.0})),
        ],
    )
    clock = FakeClock(start=0.0)
    sleeps: list[float] = []
    published: list[WsMessage] = []

    async def slow_sleep(delay: float) -> None:
        sleeps.append(delay)
        clock.advance(delay + 1.0)  # overshoots past step 2's target (1.5)

    await play(recording, published.append, sleep=slow_sleep, clock=clock)

    assert sleeps == [pytest.approx(1.0)]
    assert len(published) == 2


async def test_play_cancellation_propagates_cleanly() -> None:
    recording = Recording(
        snapshot=_make_snapshot(mode="replay"),
        events=[],
        steps=[
            RecordedStep(t=0.0, message=WsMessage(type="spend", data={"grok_spend_usd": 1.0})),
            RecordedStep(t=5.0, message=WsMessage(type="spend", data={"grok_spend_usd": 2.0})),
        ],
    )
    entered_sleep = asyncio.Event()
    never = asyncio.Event()
    published: list[WsMessage] = []

    async def blocking_sleep(_delay: float) -> None:
        entered_sleep.set()
        await never.wait()

    task = asyncio.create_task(play(recording, published.append, sleep=blocking_sleep, clock=FakeClock(0.0)))
    await entered_sleep.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(published) == 1


def test_load_recording_tolerates_truncated_last_line_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "crashed.jsonl"
    clock = FakeClock(start=0.0)
    recorder = Recorder(path, _make_snapshot(), [], clock=clock)
    clock.advance(1.0)
    recorder.record(WsMessage(type="spend", data={"grok_spend_usd": 0.5}))
    recorder.close()

    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"t": 2.0, "message": {"type": "event", "data": {"id": "e')

    with caplog.at_level(logging.WARNING):
        recording = load_recording(path)

    assert len(recording.steps) == 1
    assert recording.steps[0].t == pytest.approx(1.0)
    assert any(str(path) in rec.getMessage() and "3" in rec.getMessage() for rec in caplog.records)

    # Also tolerate a mid-UTF-8-character truncation on the final line
    utf8_path = tmp_path / "crashed_utf8.jsonl"
    rec2 = Recorder(utf8_path, _make_snapshot(), [], clock=FakeClock(0.0))
    rec2.close()
    with utf8_path.open("ab") as fh:
        fh.write(b'{"t": 1.0, "message": {"type": "event", "data": {"text": "\xe2\x9c')

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        recording2 = load_recording(utf8_path)
    assert recording2.steps == []
    assert any(str(utf8_path) in rec.getMessage() and "2" in rec.getMessage() for rec in caplog.records)


def test_load_recording_bad_middle_line_raises_with_line_number(tmp_path: Path) -> None:
    path = tmp_path / "broken_middle.jsonl"
    clock = FakeClock(start=0.0)
    recorder = Recorder(path, _make_snapshot(), [], clock=clock)
    clock.advance(1.0)
    recorder.record(WsMessage(type="spend", data={"grok_spend_usd": 0.5}))
    clock.advance(1.0)
    recorder.record(WsMessage(type="spend", data={"grok_spend_usd": 1.0}))
    recorder.close()

    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(2, '{"t": 1.5, "message": truncated')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(ReplayError) as exc_info:
        load_recording(path)

    msg = str(exc_info.value)
    assert str(path) in msg
    assert "3" in msg


def test_load_recording_missing_empty_and_bad_header_raise(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.jsonl"
    with pytest.raises(ReplayError) as missing_exc:
        load_recording(missing)
    assert str(missing) in str(missing_exc.value)

    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ReplayError) as empty_exc:
        load_recording(empty)
    assert str(empty) in str(empty_exc.value)
    assert "1" in str(empty_exc.value)

    bad_header = tmp_path / "bad_header.jsonl"
    bad_header.write_text('{"snapshot": {"mode": "live"\n', encoding="utf-8")
    with pytest.raises(ReplayError) as header_exc:
        load_recording(bad_header)
    assert str(bad_header) in str(header_exc.value)
    assert "1" in str(header_exc.value)


def test_load_recording_rejects_backwards_and_negative_t(tmp_path: Path) -> None:
    header = json.dumps({"snapshot": _make_snapshot().model_dump(mode="json"), "events": []})

    backwards = tmp_path / "backwards.jsonl"
    step1 = RecordedStep(t=2.0, message=WsMessage(type="spend", data={"grok_spend_usd": 0.1}))
    step2 = RecordedStep(t=1.5, message=WsMessage(type="spend", data={"grok_spend_usd": 0.2}))
    backwards.write_text(
        "\n".join([header, step1.model_dump_json(), step2.model_dump_json()]) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ReplayError) as exc_info:
        load_recording(backwards)
    assert str(backwards) in str(exc_info.value)
    assert "3" in str(exc_info.value)

    negative = tmp_path / "negative.jsonl"
    negative.write_text(
        "\n".join(
            [
                header,
                json.dumps({"t": -0.5, "message": {"type": "spend", "data": {"grok_spend_usd": 0.0}}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ReplayError) as neg_exc:
        load_recording(negative)
    assert str(negative) in str(neg_exc.value)
    assert "2" in str(neg_exc.value)


def test_load_recording_rejects_snapshot_step(tmp_path: Path) -> None:
    path = tmp_path / "snapshot_step.jsonl"
    header = json.dumps({"snapshot": _make_snapshot().model_dump(mode="json"), "events": []})
    bad_step = RecordedStep(
        t=0.5,
        message=WsMessage(type="snapshot", data=_make_snapshot().model_dump(mode="json")),
    )
    path.write_text(f"{header}\n{bad_step.model_dump_json()}\n", encoding="utf-8")

    with pytest.raises(ReplayError) as exc_info:
        load_recording(path)
    assert str(path) in str(exc_info.value)
    assert "2" in str(exc_info.value)


@pytest.mark.parametrize(
    ("msg_type", "bad_data"),
    [
        ("task", {"id": "t1"}),
        ("run", {"id": "r1"}),
        ("event", {"id": "e1", "run_id": "r1", "seq": -1}),
        ("question", {"id": "q1"}),
        ("note", {"id": "n1"}),
        ("score", {"id": "s1"}),
        ("cluster", {"id": "c1"}),
        ("proposal", {"id": "p1"}),
        ("presence", {"id": "nikola"}),
        ("spend", {"grok_spend_usd": -0.1}),
        ("spend", {"grok_spend_usd": "free"}),
        ("spend", {"grok_spend_usd": True}),
        ("spend", {"grok_spend_usd": 1.0, "extra": 2}),
        ("spend", {}),
    ],
)
def test_load_recording_rejects_bad_message_payload(
    tmp_path: Path, msg_type: str, bad_data: dict[str, object]
) -> None:
    path = tmp_path / f"bad_{msg_type}.jsonl"
    header = json.dumps({"snapshot": _make_snapshot().model_dump(mode="json"), "events": []})
    bad_step = json.dumps({"t": 1.0, "message": {"type": msg_type, "data": bad_data}})
    path.write_text(f"{header}\n{bad_step}\n", encoding="utf-8")

    with pytest.raises(ReplayError) as exc_info:
        load_recording(path)
    assert str(path) in str(exc_info.value)
    assert "2" in str(exc_info.value)
