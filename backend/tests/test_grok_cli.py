"""Unit tests for the sandboxed Grok Build CLI transport. Fake executable only; zero spend."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from app.grok import cli_transport, client, summarize
from app.grok.cli_transport import DENIED_TOOLS, GrokCliClient, find_grok_binary, find_sandbox_exec
from app.schemas import EventKind, Harness, Run, RunEvent, RunMode, RunStatus
from app.scorers import judge

HAS_SANDBOX_EXEC = Path("/usr/bin/sandbox-exec").is_file()


def make_fake_grok(path: Path, body: str, *, use_sys_python: bool = True) -> Path:
    shebang = f"#!{sys.executable}" if use_sys_python else "#!/bin/sh"
    script = f"{shebang}\n{textwrap.dedent(body).lstrip()}"
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def make_fake_sandbox(path: Path) -> Path:
    """Pass-through sandbox stand-in for hosts without /usr/bin/sandbox-exec."""
    body = """\
        #!/bin/sh
        # Expect: -f <profile> <cmd> [args...]
        shift 2
        exec "$@"
    """
    path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def sandbox_path(tmp_path: Path) -> Path:
    return Path("/usr/bin/sandbox-exec") if HAS_SANDBOX_EXEC else make_fake_sandbox(tmp_path / "sb")


@pytest.fixture
def isolated_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> client.Ledger:
    book = client.Ledger(tmp_path / "spend.jsonl", cap_usd=1.0)
    monkeypatch.setattr(client, "_ledger", book)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    return book


async def test_plain_text_success_token_accounting_and_cli_flags(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    capture = tmp_path / "captured.json"
    real_home = tmp_path / "real_home"
    (real_home / ".grok").mkdir(parents=True)
    monkeypatch.setenv("SECRET_LEAK_TEST", "top-secret-value")

    fake = make_fake_grok(
        tmp_path / "fake-grok",
        f"""\
        import json, os, sys
        from pathlib import Path

        args = sys.argv[1:]
        prompt_file = args[args.index("--prompt-file") + 1]
        Path({str(capture)!r}).write_text(json.dumps({{
            "argv": args,
            "cwd": os.getcwd(),
            "cwd_entries": os.listdir("."),
            "home_entries": os.listdir(os.environ["HOME"]),
            "env": dict(os.environ),
            "prompt": Path(prompt_file).read_text(encoding="utf-8"),
        }}), encoding="utf-8")
        print(json.dumps({{
            "text": "Added retries to upload.py; 14 tests passed.",
            "result": "Added retries to upload.py; 14 tests passed.",
            "stopReason": "end_turn",
            "sessionId": "sess-plain-1",
            "is_error": False,
            "num_turns": 1,
            "duration_ms": 4200,
            "usage": {{
                "input_tokens": 6000,
                "cache_read_input_tokens": 7000,
                "output_tokens": 120,
                "reasoning_tokens": 40,
            }},
        }}))
        """,
    )
    cli_sdk = GrokCliClient(binary=fake, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    monkeypatch.setattr(client, "_sdk", cli_sdk)

    result = await client.respond(
        "grok-4.7",
        "transcript body",
        instructions="Summarize in one line.",
        max_usd=0.05,
        reasoning={"effort": "low"},
        purpose="summarize_run",
    )

    assert result.text == "Added retries to upload.py; 14 tests passed."
    assert result.response_id == "sess-plain-1"
    # input_tokens MUST include cache_read_input_tokens (6000 + 7000 = 13000)
    assert result.tokens_in == 13_000
    assert result.tokens_cached == 7_000
    assert result.tokens_out == 120
    assert result.cost_usd == pytest.approx(client.cost_usd("grok-4.7", 13_000, 7_000, 120))
    assert isolated_ledger.spent_usd == pytest.approx(result.cost_usd)

    seen = json.loads(capture.read_text(encoding="utf-8"))
    argv = seen["argv"]
    assert argv[argv.index("-m") : argv.index("-m") + 2] == ["-m", "grok-4.7"]
    assert "--output-format" in argv and argv[argv.index("--output-format") + 1] == "json"
    assert "--max-turns" in argv and argv[argv.index("--max-turns") + 1] == "1"
    assert "--permission-mode" in argv and argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "--sandbox" in argv and argv[argv.index("--sandbox") + 1] == "disabled"
    for flag in ("--disable-web-search", "--no-subagents", "--no-memory", "--no-plan"):
        assert flag in argv
    denied_seen = [argv[i + 1] for i, a in enumerate(argv) if a == "--deny"]
    assert denied_seen == list(DENIED_TOOLS)

    # Minimal environment: only PATH, HOME, GROK_HOME (no leaked env vars).
    assert seen["env"]["PATH"] == "/usr/bin:/bin"
    assert seen["env"]["GROK_HOME"] == str((real_home / ".grok").resolve())
    assert "SECRET_LEAK_TEST" not in seen["env"]
    assert "XAI_API_KEY" not in seen["env"]
    assert seen["cwd_entries"] == []
    assert seen["home_entries"] == []
    # Both temporary cwd and HOME directories must be deleted after the call.
    assert not Path(seen["cwd"]).exists()
    assert not Path(seen["env"]["HOME"]).exists()
    assert seen["prompt"].startswith("Summarize in one line.")
    assert "transcript body" in seen["prompt"]


@pytest.mark.skipif(not HAS_SANDBOX_EXEC, reason="macOS sandbox-exec required")
async def test_real_sandbox_exec_blocks_home_read_and_write_but_allows_grok_home(tmp_path: Path):
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    secret_file = real_home / "secret.txt"
    secret_file.write_text("do-not-read", encoding="utf-8")
    grok_dir = real_home / ".grok"
    grok_dir.mkdir()
    (grok_dir / "marker").write_text("ok", encoding="utf-8")
    write_target = real_home / "pwned.txt"

    fake = make_fake_grok(
        tmp_path / "probe-grok",
        f"""\
        import json
        from pathlib import Path

        results = {{}}
        try:
            Path({str(secret_file)!r}).read_text()
            results["read_home"] = "ALLOWED"
        except PermissionError:
            results["read_home"] = "DENIED"
        try:
            Path({str(write_target)!r}).write_text("x")
            results["write_home"] = "ALLOWED"
        except PermissionError:
            results["write_home"] = "DENIED"
        results["read_grok_home"] = Path({str(grok_dir / "marker")!r}).read_text()
        print(json.dumps({{
            "text": json.dumps(results),
            "sessionId": "sess-sb",
            "usage": {{"input_tokens": 10, "cache_read_input_tokens": 0, "output_tokens": 5}},
        }}))
        """,
    )
    cli_sdk = GrokCliClient(binary=fake, real_home=real_home)
    response = await cli_sdk.responses.create(model="grok-4.7", input="probe")
    observed = json.loads(response.output_text)
    assert observed == {"read_home": "DENIED", "write_home": "DENIED", "read_grok_home": "ok"}
    assert not write_target.exists()


async def test_json_schema_response_strips_code_fences_for_judges(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    verdict_json = {
        "skill_adherence": {
            "passed": True,
            "score": 1.0,
            "classification": "followed repo rules",
            "evidence": [],
        },
        "unearned_done": {
            "passed": False,
            "score": 0.1,
            "classification": "claimed done without tests",
            "evidence": [{"event_id": "e1", "excerpt": "All tests passed"}],
        },
    }
    fenced = f"Here is the JSON:\n```json\n{json.dumps(verdict_json)}\n```"
    fake = make_fake_grok(
        tmp_path / "fake-judge-grok",
        f"""\
        import json
        print(json.dumps({{
            "text": {fenced!r},
            "sessionId": "sess-judge-1",
            "usage": {{"input_tokens": 500, "cache_read_input_tokens": 200, "output_tokens": 90}},
        }}))
        """,
    )
    real_home = tmp_path / "home"
    real_home.mkdir()
    cli_sdk = GrokCliClient(binary=fake, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    monkeypatch.setattr(client, "_sdk", cli_sdk)
    monkeypatch.setattr(judge, "budget", judge.new_session_budget())

    from datetime import UTC, datetime

    t0 = datetime(2026, 12, 18, 14, 0, tzinfo=UTC)
    run = Run(
        id="r-judge",
        teammate_id="nikola",
        harness=Harness.CLAUDE_CODE,
        mode=RunMode.BACKFILL,
        steerable=False,
        title="Judge test",
        status=RunStatus.DONE,
        started_at=t0,
    )
    events = [
        RunEvent(id="e1", run_id="r-judge", seq=1, ts=t0, kind=EventKind.ASSISTANT, text="All tests passed")
    ]
    results = await judge.score(run, events)
    by_scorer = {r.scorer: r for r in results}
    assert by_scorer["skill_adherence"].passed is True
    assert by_scorer["unearned_done"].passed is False
    assert by_scorer["unearned_done"].evidence[0].excerpt == "All tests passed"


async def test_tool_calls_and_multiturn_previous_response_id_with_eviction(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    prompts_seen = tmp_path / "prompts.jsonl"
    counter_file = tmp_path / "turn.txt"
    counter_file.write_text("0", encoding="utf-8")

    fake = make_fake_grok(
        tmp_path / "fake-opt-grok",
        f"""\
        import json, sys
        from pathlib import Path

        args = sys.argv[1:]
        prompt = Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8")
        with Path({str(prompts_seen)!r}).open("a", encoding="utf-8") as f:
            f.write(json.dumps(prompt) + "\\n")
        turn = int(Path({str(counter_file)!r}).read_text()) + 1
        Path({str(counter_file)!r}).write_text(str(turn))
        if turn == 1:
            obj = {{"name": "list_failing_runs", "arguments": {{"scorer": "secret_overreach"}}}}
            reply = json.dumps(obj)
        elif turn == 2:
            obj = {{"name": "read_run", "arguments": {{"run_id": "r1"}}}}
            reply = "```json\\n" + json.dumps(obj) + "\\n```"
        else:
            reply = "I should think about this first."
        print(json.dumps({{
            "text": reply,
            "sessionId": f"sess-{{turn}}",
            "usage": {{"input_tokens": 1000, "cache_read_input_tokens": 500, "output_tokens": 60}},
        }}))
        """,
    )
    real_home = tmp_path / "home"
    real_home.mkdir()
    cli_sdk = GrokCliClient(
        binary=fake,
        sandbox_exec=sandbox_path(tmp_path),
        real_home=real_home,
        max_conversations=2,
    )
    monkeypatch.setattr(client, "_sdk", cli_sdk)

    tools = [
        {
            "type": "function",
            "name": "list_failing_runs",
            "description": "List",
            "parameters": {"type": "object"},
        },
        {"type": "function", "name": "read_run", "description": "Read", "parameters": {"type": "object"}},
    ]

    r1 = await client.respond(
        "grok-4.7", "Cluster: secret_overreach", tools, max_usd=0.15, instructions="Opt"
    )
    assert len(r1.tool_calls) == 1
    assert r1.tool_calls[0].name == "list_failing_runs"
    assert json.loads(r1.tool_calls[0].arguments) == {"scorer": "secret_overreach"}
    assert r1.text == ""

    r2 = await client.respond(
        "grok-4.7",
        [
            {
                "type": "function_call_output",
                "call_id": r1.tool_calls[0].call_id,
                "output": '[{"run_id":"r1"}]',
            }
        ],
        tools,
        max_usd=0.15,
        instructions="Opt",
        previous_response_id=r1.response_id,
    )
    assert len(r2.tool_calls) == 1
    assert r2.tool_calls[0].name == "read_run"
    assert json.loads(r2.tool_calls[0].arguments) == {"run_id": "r1"}

    # Turn 2 prompt must include turn 1's input, tool call, and turn 2's tool output.
    prompts = [json.loads(line) for line in prompts_seen.read_text(encoding="utf-8").splitlines()]
    assert "Cluster: secret_overreach" in prompts[1]
    assert "list_failing_runs" in prompts[1]
    assert '[{"run_id":"r1"}]' in prompts[1]

    # Turn 3: non-JSON text falls back to empty tool_calls + text so optimizer can nudge the model.
    r3 = await client.respond(
        "grok-4.7",
        [{"type": "function_call_output", "call_id": r2.tool_calls[0].call_id, "output": "transcript"}],
        tools,
        max_usd=0.15,
        instructions="Opt",
        previous_response_id=r2.response_id,
    )
    assert r3.tool_calls == []
    assert r3.text == "I should think about this first."

    # max_conversations=2 evicted r1 once r3 was stored.
    with pytest.raises(client.GrokCallFailed) as exc_info:
        await client.respond(
            "grok-4.7",
            "continue",
            tools,
            max_usd=0.15,
            previous_response_id=r1.response_id,
        )
    assert "unknown or evicted previous_response_id" in str(exc_info.value)


async def test_rejects_non_4_7_model_without_silent_fallback(tmp_path: Path):
    fake = make_fake_grok(tmp_path / "unused-grok", "import sys; sys.exit(99)")
    real_home = tmp_path / "home"
    real_home.mkdir()
    cli_sdk = GrokCliClient(binary=fake, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    with pytest.raises(ValueError, match=r"grok-4\.7"):
        await cli_sdk.responses.create(model="grok-4.3", input="hi")


async def test_nonzero_exit_and_signed_out_cli(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    real_home = tmp_path / "home"
    real_home.mkdir()
    signed_out = make_fake_grok(
        tmp_path / "signed-out-grok",
        """\
        import json, sys
        print(json.dumps({"type": "error", "message": "Not logged in. Run `grok login`."}))
        sys.exit(1)
        """,
    )
    cli_sdk = GrokCliClient(binary=signed_out, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    monkeypatch.setattr(client, "_sdk", cli_sdk)

    with pytest.raises(client.GrokCallFailed, match="not signed in"):
        await client.respond("grok-4.7", "hi", max_usd=0.03)
    # Booked at max_usd, not retried.
    assert isolated_ledger.spent_usd == pytest.approx(0.03)
    assert len(isolated_ledger.calls) == 1


async def test_broken_json_and_error_payload_fail_loudly(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    real_home = tmp_path / "home"
    real_home.mkdir()
    broken = make_fake_grok(tmp_path / "broken-grok", 'print("{not valid json")')
    cli_sdk = GrokCliClient(binary=broken, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    monkeypatch.setattr(client, "_sdk", cli_sdk)
    with pytest.raises(client.GrokCallFailed, match="invalid JSON"):
        await client.respond("grok-4.7", "hi", max_usd=0.02)

    is_err = make_fake_grok(
        tmp_path / "err-grok",
        'import json; print(json.dumps({"is_error": True, "result": "rate limited"}))',
    )
    cli_sdk2 = GrokCliClient(binary=is_err, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    monkeypatch.setattr(client, "_sdk", cli_sdk2)
    with pytest.raises(client.GrokCallFailed, match="rate limited"):
        await client.respond("grok-4.7", "hi", max_usd=0.02)


async def test_timeout_kills_whole_process_group_and_cleans_up(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    real_home = tmp_path / "home"
    real_home.mkdir()
    pid_file = tmp_path / "child.pid"
    hang = make_fake_grok(
        tmp_path / "hang-grok",
        f"""\
        import subprocess, sys, time
        from pathlib import Path
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path({str(pid_file)!r}).write_text(str(child.pid))
        time.sleep(60)
        """,
    )
    cli_sdk = GrokCliClient(
        binary=hang, sandbox_exec=sandbox_path(tmp_path), real_home=real_home, timeout_s=0.8
    )
    monkeypatch.setattr(client, "_sdk", cli_sdk)

    with pytest.raises(client.GrokCallFailed, match="timed out"):
        await client.respond("grok-4.7", "hi", max_usd=0.03)
    assert isolated_ledger.spent_usd == pytest.approx(0.03)

    assert pid_file.exists(), "grandchild pid file was not written before timeout"
    grandchild_pid = int(pid_file.read_text().strip())
    for _ in range(20):
        try:
            os.kill(grandchild_pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild_pid, 0)


async def test_cancellation_kills_process_group(tmp_path: Path):
    real_home = tmp_path / "home"
    real_home.mkdir()
    pid_file = tmp_path / "cancel_child.pid"
    hang = make_fake_grok(
        tmp_path / "cancel-grok",
        f"""\
        import subprocess, sys, time
        from pathlib import Path
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path({str(pid_file)!r}).write_text(str(child.pid))
        time.sleep(60)
        """,
    )
    cli_sdk = GrokCliClient(
        binary=hang, sandbox_exec=sandbox_path(tmp_path), real_home=real_home, timeout_s=30
    )
    task = asyncio.create_task(cli_sdk.responses.create(model="grok-4.7", input="hi"))
    for _ in range(50):
        if pid_file.exists():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pid_file.exists(), "grandchild pid file was not written before cancel"
    grandchild_pid = int(pid_file.read_text().strip())
    for _ in range(20):
        try:
            os.kill(grandchild_pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild_pid, 0)


def test_missing_sandbox_exec_refuses_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake = make_fake_grok(tmp_path / "fake-grok", "print('hi')")
    missing = tmp_path / "no-such-sandbox-exec"
    with pytest.raises(RuntimeError, match="sandbox-exec"):
        GrokCliClient(binary=fake, sandbox_exec=missing)

    monkeypatch.setattr(cli_transport, "SANDBOX_EXEC_DEFAULT", missing)
    monkeypatch.setattr(cli_transport.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="sandbox-exec"):
        find_sandbox_exec()


def test_make_sdk_selection_and_pytest_safety_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # 1. Under pytest without GROK_CLI_BIN, auto-discovery is off so real grok never runs.
    monkeypatch.delenv("GROK_CLI_BIN", raising=False)
    monkeypatch.delenv("GROK_CLI_DISABLE", raising=False)
    assert find_grok_binary() is None

    # 2. Without XAI_API_KEY and without grok CLI, _make_sdk raises naming both options.
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("PATH", "")
    empty_home = tmp_path / "empty_home"
    empty_home.mkdir()
    monkeypatch.setenv("HOME", str(empty_home))
    with pytest.raises(RuntimeError, match=r"XAI_API_KEY.*grok"):
        client._make_sdk()

    # 3. With grok installed in ~/.local/bin (not on PATH), _make_sdk picks GrokCliClient.
    local_bin = empty_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    fake_local = make_fake_grok(local_bin / "grok", "print('ok')", use_sys_python=False)
    if not HAS_SANDBOX_EXEC:
        sb = make_fake_sandbox(tmp_path / "sb")
        monkeypatch.setattr(cli_transport, "SANDBOX_EXEC_DEFAULT", sb)
    sdk = client._make_sdk()
    assert isinstance(sdk, GrokCliClient)
    assert sdk._binary == fake_local.resolve()

    # 4. With XAI_API_KEY set, API path is chosen even when grok CLI exists.
    monkeypatch.setenv("XAI_API_KEY", "xai-test-key")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    api_sdk = client._make_sdk()
    assert not isinstance(api_sdk, GrokCliClient)
    assert str(api_sdk.base_url).startswith(client.XAI_BASE_URL)


def test_summarize_constants_updated_for_grok_4_7():
    assert summarize.MODEL == "grok-4.7"
    assert summarize.MAX_USD == 0.03


def test_fenced_tool_call_with_embedded_backticks_and_prose_brackets():
    payload = {
        "name": "propose_change",
        "arguments": {
            "kind": "skill",
            "target_file": "skills/check/SKILL.md",
            "new_content": "---\nname: check\ndescription: Run tests\n---\n\n```bash\npytest -q\n```\n",
            "title": "Run pytest",
            "problem": "Skipped tests",
            "solution": "Run pytest first",
        },
    }
    raw = f"Based on [1] and [2], calling propose_change:\n```json\n{json.dumps(payload)}\n```"
    calls = cli_transport._parse_tool_calls(raw, {"propose_change"})
    assert len(calls) == 1
    assert calls[0].name == "propose_change"
    parsed_args = json.loads(calls[0].arguments)
    assert "```bash\npytest -q\n```" in parsed_args["new_content"]

    verdict_raw = 'See [1] for details:\n{"skill_adherence": {"passed": true}}'
    extracted = cli_transport._extract_json_text(verdict_raw, require_object=True)
    assert json.loads(extracted) == {"skill_adherence": {"passed": True}}


async def test_single_turn_calls_do_not_evict_active_tool_conversation(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    turn_file = tmp_path / "calls.txt"
    turn_file.write_text("0", encoding="utf-8")
    fake = make_fake_grok(
        tmp_path / "mixed-grok",
        f"""\
        import json
        from pathlib import Path
        n = int(Path({str(turn_file)!r}).read_text()) + 1
        Path({str(turn_file)!r}).write_text(str(n))
        if n == 1:
            text = json.dumps({{"name": "list_failing_runs", "arguments": {{"scorer": "edit_loop"}}}})
        else:
            text = "Short summary line."
        print(json.dumps({{
            "text": text,
            "sessionId": f"sess-mix-{{n}}",
            "usage": {{"input_tokens": 100, "cache_read_input_tokens": 0, "output_tokens": 20}},
        }}))
        """,
    )
    real_home = tmp_path / "home"
    real_home.mkdir()
    cli_sdk = GrokCliClient(
        binary=fake,
        sandbox_exec=sandbox_path(tmp_path),
        real_home=real_home,
        max_conversations=1,
    )
    monkeypatch.setattr(client, "_sdk", cli_sdk)
    tools = [{"type": "function", "name": "list_failing_runs", "parameters": {"type": "object"}}]

    r1 = await client.respond("grok-4.7", "Cluster", tools, max_usd=0.15)
    # Single-turn summaries must NOT evict r1 from _history.
    await client.respond("grok-4.7", "Run A", max_usd=0.03)
    await client.respond("grok-4.7", "Run B", max_usd=0.03)
    r2 = await client.respond(
        "grok-4.7",
        [{"type": "function_call_output", "call_id": r1.tool_calls[0].call_id, "output": "[]"}],
        tools,
        max_usd=0.15,
        previous_response_id=r1.response_id,
    )
    assert r2.text == "Short summary line."


async def test_empty_usage_dict_is_rejected(
    tmp_path: Path, isolated_ledger: client.Ledger, monkeypatch: pytest.MonkeyPatch
):
    real_home = tmp_path / "home"
    real_home.mkdir()
    empty_usage = make_fake_grok(
        tmp_path / "empty-usage-grok",
        'import json; print(json.dumps({"text": "ok", "sessionId": "s1", "usage": {}}))',
    )
    cli_sdk = GrokCliClient(binary=empty_usage, sandbox_exec=sandbox_path(tmp_path), real_home=real_home)
    monkeypatch.setattr(client, "_sdk", cli_sdk)
    with pytest.raises(client.GrokCallFailed, match="missing usage"):
        await client.respond("grok-4.7", "hi", max_usd=0.02)
    assert isolated_ledger.spent_usd == pytest.approx(0.02)
