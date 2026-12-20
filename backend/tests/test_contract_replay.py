"""Record once, verify the on-disk take and play it twice."""

import json

from app.replay import Recorder, load_recording, play
from app.schemas import WsMessage
from app.state import Store
from tests.test_server_replay import FakeClock, _make_event, _make_snapshot


def test_recording_scrubs_snapshot_history_and_live_events(tmp_path, monkeypatch):
    path = tmp_path / "demo.jsonl"
    raw = 'test-"opaque"\ncredential-123'
    monkeypatch.setenv("XAI_API_KEY", raw)
    snapshot = _make_snapshot()
    snapshot.tasks[0].title = "Check " + raw
    history = _make_event()
    history.text = "Bearer " + "abc123" * 5
    event = _make_event("e2", seq=1)
    event.text = "Token " + "ghp_" + "b" * 32
    event.args = {"input": [{"password": "unmarked-value", "command": raw}]}
    message = WsMessage(type="event", data=event.model_dump(mode="json"))
    with Recorder(path, snapshot, [history]) as recorder:
        recorder.record(message)
    header, step = map(json.loads, path.read_bytes().splitlines())
    for secret in (raw, history.text, event.text, "unmarked-value"):
        assert json.dumps(secret)[1:-1] not in json.dumps([header, step])
    assert message.data["args"] == event.args
    assert len(load_recording(path).steps) == 1


async def test_repeated_take_publishes_each_event_once_per_pass_without_drift(tmp_path):
    path = tmp_path / "demo.jsonl"
    clock = FakeClock()
    first = _make_event()
    with Recorder(path, _make_snapshot(), [first], clock=clock) as recorder:
        for event in (first, _make_event("e2", 1), _make_event("e2", 1), _make_event("e3", 2)):
            clock.advance(1)
            recorder.record(WsMessage(type="event", data=event.model_dump(mode="json")))

    async def late_sleep(delay):
        clock.advance(delay + 0.125)

    take = load_recording(path)
    for _ in range(2):
        start = clock()
        seen = []
        store = Store(lambda msg, seen=seen, start=start: seen.append((msg.data["id"], clock() - start)))
        store.start_replay(take.snapshot, take.events)
        await play(take, store.replay, sleep=late_sleep, clock=clock)
        assert [e.id for e in store.events("r1")] == ["e1", "e2", "e3"]
        assert seen == [("e2", 2.125), ("e3", 4.125)]
