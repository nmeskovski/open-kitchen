"""Drive the demo over TCP with two board clients and a synthetic bridge."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from websockets.sync.client import connect

SERVER = """
import os
import sys
from pathlib import Path

import uvicorn

from app.main import Settings, create_app
from app.routes.jobs import Collaborators

def offline(proposal):
    raise AssertionError("unexpected GitHub operation")

data = Path(os.environ["FACTORY_DATA_DIR"])
path = data / "recording.jsonl"
mode, fd = sys.argv[1:]
settings = Settings(
    data_dir=data,
    record_file=path if mode == "record" else None,
    replay_file=path if mode == "replay" else None,
    collaborators=Collaborators(open_pr=offline, merge_pr=offline),
)
uvicorn.run(create_app(settings), fd=int(fd), log_level="warning")
"""


@contextmanager
def server(data, mode):
    env = dict(os.environ, FACTORY_DATA_DIR=str(data), XAI_API_KEY="")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        host, port = listener.getsockname()
        fd = listener.fileno()
        proc = subprocess.Popen([sys.executable, "-c", SERVER, mode, str(fd)], pass_fds=(fd,), env=env)
    try:
        with httpx.Client(base_url=f"http://{host}:{port}/api/", trust_env=False, timeout=4) as http:
            http.get("snapshot").raise_for_status()
            yield http, f"ws://{host}:{port}/ws"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise


def receive(ws, kind, status=None):
    deadline = time.monotonic() + 2
    while True:
        msg = json.loads(ws.recv(timeout=deadline - time.monotonic()))
        if msg["type"] == kind and (status is None or msg["data"]["status"] == status):
            return msg["data"]


def test_answer_survives_disconnect_restart_and_replay(tmp_path):
    ts = "2026-12-18T12:00:00Z"
    run = dict(
        id="r",
        teammate_id="dime",
        harness="codex",
        mode="live_bridge",
        steerable=True,
        title="Check tests",
        status="running",
        started_at=ts,
    )
    question = dict(
        id="q", run_id="r", seq=1, ts=ts, kind="question", text="QUESTION: Run tests?\nOPTIONS: Yes | No"
    )
    with server(tmp_path, "live") as (http, ws):
        http.post("runs", json=run).raise_for_status()
        with (
            connect(ws + "?teammate=dime") as first,
            connect(ws + "?teammate=nikola") as second,
            connect(ws + "/bridge/r") as bridge,
        ):
            for browser in (first, second):
                assert receive(browser, "snapshot")["mode"] == "live"
            assert http.post("runs/r/events", json=[question]).json() == {"accepted": 1}
            for browser in (first, second):
                card = receive(browser, "question")
                assert card["options"] == ["Yes", "No"]
                assert receive(browser, "task", "needs_input")["run_id"] == "r"
            answer = dict(answer=card["options"][0], by="nikola")
            http.post(f"questions/{card['id']}/answer", json=answer).raise_for_status()
            command = json.loads(bridge.recv(timeout=2))
            assert command["id"] and command["question_id"] == card["id"]
            assert (command["type"], command["text"], command["by"]) == ("answer", "Yes", "nikola")
            for browser in (first, second):
                assert receive(browser, "task", "in_progress")["run_id"] == "r"
            bridge.socket.shutdown(socket.SHUT_RDWR)
        with connect(ws + "/bridge/r") as retry:
            assert json.loads(retry.recv(timeout=2)) == command

    with server(tmp_path, "record") as (http, ws), connect(ws + "/bridge/r") as bridge:
        assert json.loads(bridge.recv(timeout=2)) == command
        assert http.get("snapshot").json()["questions"][0]["answer"] == "Yes"
        event = dict(id="a", run_id="r", seq=2, ts=ts, kind="assistant", text="Tests passed")
        assert http.post("runs/r/events", json=[event]).json() == {"accepted": 1}
        events = http.get("runs/r/events").json()
        assert [e["id"] for e in events] == ["q", "a"]

    with server(tmp_path, "replay") as (http, ws):
        snapshot = http.get("snapshot").json()
        assert snapshot["mode"] == snapshot["runs"][0]["mode"] == "replay"
        assert not snapshot["runs"][0]["steerable"]
        assert snapshot["questions"][0]["answer"] == "Yes"
        deadline = time.monotonic() + 2
        while http.get("runs/r/events").json() != events:
            assert time.monotonic() < deadline, "recorded event never replayed"
            time.sleep(0.01)
        assert http.post("runs/r/events", json=[event]).status_code == 409


def test_stage_preflight_checks_real_socket_and_handles_missing_recording(tmp_path, monkeypatch):
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\necho private-output\ntest "$1 $2" = "auth status"\n')
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    script = Path(__file__).resolve().parents[2] / "scripts/preflight.py"
    recording = tmp_path / "recording.jsonl"
    with server(tmp_path, "live") as (http, _):
        base = str(http.base_url).removesuffix("/api/")
        args = [
            sys.executable,
            str(script),
            "--backend",
            base,
            "--frontend",
            base + "/api/snapshot",
            "--recording",
            str(recording),
        ]
        check = subprocess.run(args, capture_output=True, text=True, timeout=10)
        assert check.returncode == 0, check.stderr + check.stdout
        assert check.stdout.count("PASS") == 4 and "WARN" in check.stdout
        assert "private-output" not in check.stdout + check.stderr
    gh.write_text("#!/bin/sh\nexit 1\n")
    check = subprocess.run(args, capture_output=True, text=True, timeout=10)
    assert check.returncode == 1 and check.stdout.count("FAIL") == 4
