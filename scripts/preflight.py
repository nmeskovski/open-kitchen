#!/usr/bin/env -S uv run --project backend --no-sync python
"""Run ./scripts/preflight.py from the repo root on the server laptop."""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / "backend/.venv"
if (
    __name__ == "__main__"
    and Path(sys.prefix).resolve() != VENV.resolve()
    and (VENV / "bin/python").is_file()
):
    # Also use the server's dependencies when invoked as python3 scripts/preflight.py.
    os.execv(VENV / "bin/python", [str(VENV / "bin/python"), *sys.argv])

import httpx  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

sys.path.insert(0, str(ROOT / "backend"))
from app.replay import ReplayError, parse_recording  # noqa: E402
from app.schemas import Snapshot, WsMessage  # noqa: E402
from bridge.redact import is_secret_name, redact_text  # noqa: E402

DEFAULT_REPLAY = ROOT / "data/replay/demo.jsonl"
PRIVATE = {
    "API key": re.compile(r"(?:xai-|sk-lf-|pk-lf-|(?<![A-Za-z0-9])sk-|ghp_|gho_|github_pat_)[\w-]+"),
    "private key": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", re.I),
    "Bearer token": re.compile(r"\bBearer\s+[a-z0-9._~+/-]+", re.I),
    "home path": re.compile(r"/Users/", re.I),
    "email": re.compile(r"[\w.+%-]@[\w-]+(?:\.[\w-]+)+"),
}


def reject_constant(_):
    raise ValueError("non-JSON number")


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


def scan_line(line):
    findings = set()

    def inspect_fields(pairs):
        for key, value in pairs:
            if value and value != "[REDACTED:secret]" and is_secret_name(key):
                findings.add("unredacted secret field")
        return pairs  # Retain values hidden by duplicate keys.

    try:
        value = json.loads(
            line.decode("utf-8"), object_pairs_hook=inspect_fields, parse_constant=reject_constant
        )
        text = "\0".join(strings(value))
    except (ValueError, RecursionError):
        findings.add("invalid JSON or UTF-8")
        text = line.decode("utf-8", errors="replace")
    findings.update(label for label, pattern in PRIVATE.items() if pattern.search(text))
    if not findings and redact_text(text) != text:
        findings.add("unredacted sensitive data")
    return sorted(findings)


def check_replay(path):
    try:
        raw = path.read_bytes()
    except OSError:
        print("FAIL  Cannot read recording")
        return 1

    failed = False
    for number, line in enumerate(raw.splitlines(), 1):
        if findings := scan_line(line):
            print(f"FAIL  line {number}: {', '.join(findings)}")
            failed = True
    if failed:
        return 1

    try:
        take = parse_recording(path, raw)
    except ReplayError as error:
        print(f"FAIL  line {error.line}: invalid recording")
        return 1
    if not take.steps:
        print("FAIL  line 1: recording has no playback steps")
        return 1
    print("PASS  Valid replay, no suspected secrets or PII")
    return 0


async def http_check(url, snapshot=False):
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.get(url)
        if response.status_code != 200:
            return f"FAIL  HTTP {response.status_code}"
        if snapshot:
            return f"PASS  {Snapshot.model_validate_json(response.content).mode} snapshot"
        return "PASS  HTTP 200"


async def socket_check(backend):
    url = backend.replace("http", "ws", 1) + "/ws"
    async with connect(url, close_timeout=0.25, max_size=16 << 20) as ws:
        message = WsMessage.model_validate_json(await ws.recv())
        if message.type != "snapshot":
            return "FAIL  Expected snapshot first"
        return f"PASS  {Snapshot.model_validate(message.data).mode} snapshot"


async def github():
    result = await asyncio.to_thread(
        subprocess.run,
        ["gh", "auth", "status", "--hostname", "github.com", "--active"],
        capture_output=True,
        timeout=6,
        stdin=subprocess.DEVNULL,
    )
    return "FAIL  Run gh auth login" if result.returncode else "PASS  Signed in to github.com"


async def recording(path):
    if not path.exists():
        return "WARN  No recording yet"
    if not path.is_file() or not path.stat().st_size:
        return "FAIL  Missing or empty file"
    return f"PASS  Found {path.name}"


async def check(probe):
    try:
        async with asyncio.timeout(7):
            return await probe
    except (TimeoutError, subprocess.TimeoutExpired, httpx.TimeoutException):
        return "FAIL  Timed out"
    except FileNotFoundError:
        return "FAIL  Install GitHub CLI (gh)"
    except Exception as error:
        return f"FAIL  {type(error).__name__}"


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", default="http://127.0.0.1:8000")
    parser.add_argument("--frontend", help="board URL; default: the backend's own / (one process)")
    parser.add_argument("--recording", type=Path, default=DEFAULT_REPLAY)
    parser.add_argument(
        "--check-replay",
        nargs="?",
        const=DEFAULT_REPLAY,
        type=Path,
        metavar="PATH",
        help="check only the recording for integrity and privacy (default: data/replay/demo.jsonl)",
    )
    args = parser.parse_args()
    if args.check_replay is not None:
        return check_replay(args.check_replay)
    backend = args.backend.rstrip("/")
    probes = {
        "Backend /api/snapshot": http_check(backend + "/api/snapshot", snapshot=True),
        "Board UI /": http_check(args.frontend or backend + "/"),
        "WebSocket /ws": socket_check(backend),
        "GitHub auth": github(),
        "Replay file": recording(args.recording),
    }
    results = await asyncio.gather(*(check(probe) for probe in probes.values()))
    print(f"{'Check':<23}Result")
    for label, result in zip(probes, results, strict=True):
        print(f"{label:<23}{result}")
    return int(any(result.startswith("FAIL") for result in results))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
