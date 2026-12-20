"""Offline pass/fail checks for a synthetic stage recording."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_server_replay import _make_event, _make_snapshot

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/preflight.py"


def check(path):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--check-replay", str(path)],
        capture_output=True,
        text=True,
        timeout=10,
    )


def header(title="Review task-123"):
    snapshot = _make_snapshot()
    snapshot.tasks[0].title = title
    return json.dumps({"snapshot": snapshot.model_dump(mode="json"), "events": []})


def step(text, seq=1):
    event = _make_event(seq=seq)
    event.args = {"output": [text]}
    return json.dumps({"t": seq, "message": {"type": "event", "data": event.model_dump(mode="json")}})


def test_offline_scan_validates_a_clean_recording(tmp_path):
    path = tmp_path / "take.jsonl"
    path.write_text(header() + "\n" + step("[REDACTED:email] ~/work") + "\n")
    result = check(path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout and "FAIL" not in result.stdout
    assert "GitHub" not in result.stdout


def test_scan_reports_every_affected_line_without_echoing_content(tmp_path):
    values = [
        prefix + "dummy123" for prefix in ("xai-", "sk-", "ghp_", "gho_", "github_pat_", "pk-lf-", "sk-lf-")
    ] + [
        "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        "bEaReR\tdummy123",
        "/Users/private-person/project",
        "private-person+demo@example.test",
        "apify_api_" + "a" * 36,
        "dtn_" + "a" * 36,
        "ghs_" + "a" * 36,
        "AIza" + "a" * 36,
    ]
    lines = [header(values[0]), step("clean")]
    lines.extend(step(value, i) for i, value in enumerate(values[1:], 2))
    path = tmp_path / "take.jsonl"
    path.write_text("\n".join(lines).replace("/", r"\/").replace("@", r"\u0040"))
    result = check(path)
    assert result.returncode == 1
    assert "FAIL" in result.stdout and "line 2:" not in result.stdout
    for i in [1, *range(3, len(lines) + 1)]:
        assert f"line {i}:" in result.stdout
    for value in [*values, "private-person", "dummy123"]:
        assert value not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "tail",
    [
        b'{"t":',
        b"\xff",
        b"",
        b"NaN",
        b'{"bad":"private-content"}',
        step("late", 0).encode(),
        b'{"t":1,"message":{"type":"spend","data":{"grok_spend_usd":' + b"9" * 500 + b"}}}",
    ],
)
def test_scan_rejects_broken_last_line_and_invalid_replay_data(tmp_path, tail):
    path = tmp_path / "take.jsonl"
    path.write_bytes((header() + "\n" + step("first") + "\n").encode() + tail + b"\n")
    result = check(path)
    assert result.returncode == 1
    assert "line 3:" in result.stdout
    assert "private-content" not in result.stdout + result.stderr


def test_scan_fails_closed_for_missing_empty_or_header_only_take(tmp_path):
    path = tmp_path / "take.jsonl"
    for content in (None, "", header()):
        if content is not None:
            path.write_text(content)
        result = check(path)
        assert result.returncode == 1
        assert "FAIL" in result.stdout and not result.stderr


def test_scan_catches_hidden_duplicate_field_and_continues_after_corrupt_line(tmp_path):
    path = tmp_path / "take.jsonl"
    hidden = step("clean").replace('"output":', '"output": "hidden@example.test", "output":')
    path.write_text("\n".join([header(), hidden, "{", step("/Users/private")]))
    result = check(path)
    assert result.returncode == 1
    for i in (2, 3, 4):
        assert f"line {i}:" in result.stdout
    assert "hidden@" not in result.stdout + result.stderr


def test_scan_checks_named_secrets_and_allows_redaction_markers(tmp_path):
    path = tmp_path / "take.jsonl"
    redacted = step("").replace('"output": [""]', '"api_key": "[REDACTED:secret]"')
    leaked = step("", 2).replace('"output": [""]', r'"api\u005fkey": "synthetic-value"')
    path.write_text("\n".join([header(), redacted, leaked]))
    result = check(path)
    assert result.returncode == 1
    assert "line 3:" in result.stdout and "line 2:" not in result.stdout
    assert "synthetic-value" not in result.stdout + result.stderr
