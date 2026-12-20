from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schemas import (
    EventKind,
    Harness,
    NoteAnchor,
    Run,
    RunEvent,
    RunMode,
    RunStatus,
    Snapshot,
    StickyNote,
)

NOW = datetime(2026, 12, 18, 13, 30, tzinfo=UTC)


def test_run_round_trips_through_json():
    run = Run(
        id="r1",
        teammate_id="dime",
        harness=Harness.CLAUDE_CODE,
        mode=RunMode.LIVE_BRIDGE,
        steerable=True,
        title="Build the bridge",
        status=RunStatus.RUNNING,
        started_at=NOW,
    )
    assert Run.model_validate_json(run.model_dump_json()) == run


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        RunEvent.model_validate(
            {"id": "e1", "run_id": "r1", "seq": 0, "ts": NOW, "kind": "prompt", "oops": 1}
        )


def test_negative_seq_is_rejected():
    with pytest.raises(ValidationError):
        RunEvent(id="e1", run_id="r1", seq=-1, ts=NOW, kind=EventKind.PROMPT)


def test_sticky_note_pins_to_a_diff_line():
    note = StickyNote(
        id="n1",
        author_id="taskov",
        for_teammate_id="dime",
        body="Use the shared redactor here",
        anchor=NoteAnchor(kind="diff_line", file="bridge/redact.py", line=12),
        created_at=NOW,
    )
    assert note.anchor.line == 12 and note.seen_at is None


def test_empty_snapshot_is_valid():
    snap = Snapshot(
        mode="live",
        teammates=[],
        tasks=[],
        runs=[],
        questions=[],
        notes=[],
        scores=[],
        clusters=[],
        proposals=[],
        grok_spend_usd=0,
    )
    assert snap.mode == "live"
