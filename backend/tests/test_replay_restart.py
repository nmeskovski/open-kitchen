"""Restart a recording through the same HTTP and WebSocket interfaces as the board."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from websockets.sync.client import connect

from app.replay import Recorder
from app.schemas import WsMessage
from tests.test_e2e_board import server
from tests.test_server_replay import FakeClock, _make_event, _make_snapshot


def test_live_restart_rejected_without_changing_board(tmp_path):
    with server(tmp_path, "live") as (http, _):
        before = http.get("snapshot").json()
        response = http.post("replay/restart")
        assert response.status_code == 409
        assert "replay" in response.json()["detail"].lower()
        assert http.get("snapshot").json() == before


def test_finished_and_double_restart_reset_history_and_broadcast_one_pass(tmp_path):
    clock = FakeClock()
    with Recorder(tmp_path / "recording.jsonl", _make_snapshot(), [_make_event()], clock=clock) as take:
        clock.advance(0.6)
        take.record(WsMessage(type="event", data=_make_event("e2", 1).model_dump(mode="json")))
        take.record(WsMessage(type="spend", data={"grok_spend_usd": 1.0}))

    with server(tmp_path, "replay") as (http, url), connect(url) as first, connect(url) as second:
        for ws in (first, second):
            snapshot = json.loads(ws.recv(timeout=2))
            assert snapshot["type"] == "snapshot"
            if snapshot["data"]["grok_spend_usd"] != 1.0:
                assert json.loads(ws.recv(timeout=2))["type"] == "event"
                assert json.loads(ws.recv(timeout=2))["type"] == "spend"

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(http.post, ["replay/restart"] * 2))
        assert [r.status_code for r in responses] == [200, 200]
        assert [e["id"] for e in http.get("runs/r1/events").json()] == ["e1"]
        initial = http.get("snapshot").json()
        assert initial["mode"] == "replay"
        assert initial["grok_spend_usd"] == 0.15
        assert all(r.json() == initial for r in responses)

        for ws in (first, second):
            assert json.loads(ws.recv(timeout=2)) == {"type": "snapshot", "data": initial}
            event = json.loads(ws.recv(timeout=2))
            assert event["type"] == "event" and event["data"]["id"] == "e2"
            assert json.loads(ws.recv(timeout=2))["type"] == "spend"
            with pytest.raises(TimeoutError):
                ws.recv(timeout=0.1)
        assert [e["id"] for e in http.get("runs/r1/events").json()] == ["e1", "e2"]


def test_restart_interrupts_boot_playback_and_orders_zero_time_step_after_snapshot(tmp_path):
    clock = FakeClock()
    with Recorder(tmp_path / "recording.jsonl", _make_snapshot(), [], clock=clock) as take:
        take.record(WsMessage(type="spend", data={"grok_spend_usd": 0.25}))
        clock.advance(0.75)
        take.record(WsMessage(type="event", data=_make_event().model_dump(mode="json")))

    with server(tmp_path, "replay") as (http, url), connect(url) as ws:
        assert json.loads(ws.recv(timeout=2))["data"]["grok_spend_usd"] == 0.25
        assert http.post("replay/restart").status_code == 200
        reset = json.loads(ws.recv(timeout=2))
        assert reset["type"] == "snapshot"
        assert reset["data"]["grok_spend_usd"] == 0.15
        assert json.loads(ws.recv(timeout=2))["type"] == "spend"
        assert http.post("replay/restart").json() == reset["data"]
        assert json.loads(ws.recv(timeout=2))["type"] == "event"
        with pytest.raises(TimeoutError):
            ws.recv(timeout=0.25)
