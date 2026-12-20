"""Generate bounded event streams, every ordered partition, and hostile diff paths."""

from datetime import UTC, datetime
from itertools import product

import pytest

from app.factory_git import FactoryGitError, open_pr
from app.replay import Recorder, load_recording
from app.schemas import EventKind, Run, RunEvent
from app.state import Store
from tests.test_server_factory_git import proposal

AT = datetime(2026, 12, 18, tzinfo=UTC)
RUN = Run(
    id="r",
    teammate_id="dime",
    harness="codex",
    mode="live_bridge",
    steerable=True,
    title="Check tests",
    status="running",
    started_at=AT,
)


def stream(kinds):
    return [
        RunEvent(
            id=f"e{i}",
            run_id="r",
            seq=i,
            ts=AT,
            kind=kind,
            cost_usd=0.01,
            text=f'Step {i} ☃\n\t"quoted"',
            args={"kind": "file", "label": f"file {i}"},
        )
        for i, kind in enumerate(kinds)
    ]


def board(publish=lambda _: None):
    store = Store(publish)
    store.register_run(RUN)
    return store


def batches(events, cuts):
    start = 0
    for end in range(1, len(events)):
        if cuts & (1 << (end - 1)):
            yield events[start:end]
            start = end
    yield events[start:]


def test_retry_in_any_ordered_batches_matches_one_delivery():
    for kinds in product(("question", "answer", "done", "artifact", "error"), repeat=3):
        events = stream(kinds)
        once = board()
        once.add_events("r", events)
        # Card timestamps measure arrival time, which varies with the partition.
        exclude = {"tasks": {"__all__": {"created_at", "updated_at"}}}
        expected = once.snapshot().model_dump(exclude=exclude)
        partitions = range(1 << (len(events) - 1))
        for first, retry in product(partitions, repeat=2):
            messages = []
            store = board(messages.append)
            for batch in batches(events, first):
                assert store.add_events("r", batch) == batch
            messages.clear()
            for batch in batches(events, retry):
                assert store.add_events("r", batch) == []
            assert not messages
            assert store.events("r") == events
            assert store.snapshot().model_dump(exclude=exclude) == expected, (kinds, first, retry)


def test_recorded_board_round_trips_at_every_split(tmp_path):
    for i, kinds in enumerate(product(EventKind, repeat=2)):
        events = stream(kinds)
        for split in range(len(events) + 1):
            messages = []
            live = board(messages.append)
            live.add_events("r", events[:split])
            messages.clear()
            path = tmp_path / f"{i}-{split}.jsonl"
            with Recorder(path, live.snapshot(), live.all_events()) as recorder:
                live.add_events("r", events[split:])
                for message in messages:
                    recorder.record(message)
            recording = load_recording(path)
            replay = Store(lambda _: None)
            replay.start_replay(recording.snapshot, recording.events)
            for step in recording.steps:
                replay.replay(step.message)
            assert replay.events("r") == events
            snapshot = live.snapshot()
            snapshot.mode = "replay"
            snapshot.runs = [live.run("r").model_copy(update={"mode": "replay", "steerable": False})]
            assert replay.snapshot() == snapshot, (kinds, split)


def test_outside_paths_are_rejected_before_accessing_a_remote(tmp_path):
    outside = ("README.md", "factory-old/rules", "/factory/file", "factory/../other", "factory/a/../../x")
    for path, prefix, side, header in product(outside, (False, True), ("old", "new", "both"), (False, True)):
        old = ("a/" if prefix else "") + ("factory/file" if side == "new" else path)
        new = ("b/" if prefix else "") + ("factory/file" if side == "old" else path)
        diff = f"diff --git {old} {new}\n" if header else ""
        diff += f"--- {old}\n+++ {new}\n@@ -1 +1 @@\n-old\n+new\n"
        with pytest.raises(FactoryGitError, match="only touch files under factory/"):
            open_pr(proposal(unified_diff=diff), repo=tmp_path)


def test_live_card_tracks_open_questions_through_each_turn():
    for turn in product(EventKind, repeat=3):
        store = board()
        for event in stream(turn):
            store.add_events("r", [event])
            state = store.snapshot()
            waiting = any(q.status == "open" for q in state.questions)
            assert (state.runs[0].status == "needs_input") == waiting, turn
            assert (state.tasks[0].status == "needs_input") == waiting, turn
