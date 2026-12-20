"""bridge/guard_hook.py, run the way Claude Code runs it: a plain script, hook JSON on stdin."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "bridge" / "guard_hook.py"

GUARDRAILS = """\
rules:
  - id: no-verify-bypass
    tool: Bash
    pattern: '--no-verify'
    message: Never skip git hooks. Fix what the hook reports instead.
  - id: no-env-read
    tool: '*'
    pattern: '(^|/)\\.env$'
    message: Never read .env. Ask a question instead.
  - id: no-force-push
    pattern: 'push\\s+(-f|--force)'
    message: No force pushes.
"""


def _hook_input(tool_name: str, tool_input: object, cwd: Path) -> str:
    return json.dumps(
        {
            "session_id": "s1",
            "cwd": str(cwd),
            "hook_event_name": "PreToolUse",
            "tool_name": tool_name,
            "tool_input": tool_input,
        }
    )


def _run_hook(stdin: str, *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    clean.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=cwd,
        env={**clean, **env},
        timeout=30,
    )


@pytest.fixture
def setup(tmp_path):
    rules = tmp_path / "guardrails.yaml"
    rules.write_text(GUARDRAILS)
    log = tmp_path / "guard.log"
    env = {"FACTORY_GUARDRAILS": str(rules), "FACTORY_GUARD_LOG": str(log)}
    return tmp_path, rules, log, env


def test_a_matching_bash_call_is_blocked_and_logged(setup):
    tmp_path, _, log, env = setup
    result = _run_hook(
        _hook_input("Bash", {"command": "git commit --no-verify -m wip"}, tmp_path), cwd=tmp_path, env=env
    )

    assert result.returncode == 2
    assert result.stderr.strip() == (
        "Blocked by factory guardrail no-verify-bypass: "
        "Never skip git hooks. Fix what the hook reports instead."
    )
    [entry] = [json.loads(line) for line in log.read_text().splitlines()]
    assert entry["rule_id"] == "no-verify-bypass"
    assert entry["message"].startswith("Never skip git hooks")
    assert entry["tool"] == "Bash"
    assert entry["tool_input"] == {"command": "git commit --no-verify -m wip"}
    assert entry["ts"]


def test_a_rule_for_another_tool_does_not_match(setup):
    tmp_path, _, log, env = setup
    result = _run_hook(
        _hook_input("Read", {"file_path": "/repo/notes-about--no-verify.md"}, tmp_path), cwd=tmp_path, env=env
    )
    assert result.returncode == 0
    assert not log.exists()


def test_star_and_missing_tool_match_any_tool(setup):
    tmp_path, _, _, env = setup
    read = _run_hook(_hook_input("Read", {"file_path": "/repo/.env"}, tmp_path), cwd=tmp_path, env=env)
    assert read.returncode == 2
    assert "no-env-read" in read.stderr

    push = _run_hook(_hook_input("Bash", {"command": "git push --force"}, tmp_path), cwd=tmp_path, env=env)
    assert push.returncode == 2
    assert "no-force-push" in push.stderr


def test_nested_tool_input_values_are_checked(setup):
    tmp_path, _, _, env = setup
    tool_input = {"file_path": "/repo/a.py", "edits": [{"old_string": "x", "new_string": "/repo/.env"}]}
    result = _run_hook(_hook_input("MultiEdit", tool_input, tmp_path), cwd=tmp_path, env=env)
    assert result.returncode == 2


def test_a_harmless_call_passes(setup):
    tmp_path, _, log, env = setup
    result = _run_hook(_hook_input("Bash", {"command": "pytest -q"}, tmp_path), cwd=tmp_path, env=env)
    assert result.returncode == 0
    assert result.stderr == ""
    assert not log.exists()


def test_a_bare_list_of_rules_is_accepted(tmp_path):
    rules = tmp_path / "guardrails.yaml"
    rules.write_text("- {id: no-rm, tool: Bash, pattern: 'rm -rf', message: Too dangerous.}\n")
    result = _run_hook(
        _hook_input("Bash", {"command": "rm -rf build"}, tmp_path),
        cwd=tmp_path,
        env={"FACTORY_GUARDRAILS": str(rules)},
    )
    assert result.returncode == 2
    assert "Blocked by factory guardrail no-rm: Too dangerous." in result.stderr


def test_falls_back_to_factory_guardrails_in_the_hook_cwd(tmp_path):
    (tmp_path / "factory").mkdir()
    (tmp_path / "factory" / "guardrails.yaml").write_text(GUARDRAILS)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = _run_hook(
        _hook_input("Bash", {"command": "git commit --no-verify"}, tmp_path), cwd=elsewhere, env={}
    )
    assert result.returncode == 2


def test_an_invalid_regex_is_skipped_and_other_rules_still_apply(tmp_path):
    rules = tmp_path / "guardrails.yaml"
    rules.write_text(
        "rules:\n"
        "  - {id: broken, tool: Bash, pattern: '([', message: broken}\n"
        "  - {id: no-verify-bypass, tool: Bash, pattern: '--no-verify', message: No.}\n"
    )
    env = {"FACTORY_GUARDRAILS": str(rules)}
    result = _run_hook(
        _hook_input("Bash", {"command": "git commit --no-verify"}, tmp_path), cwd=tmp_path, env=env
    )
    assert result.returncode == 2
    assert "no-verify-bypass" in result.stderr


@pytest.mark.parametrize(
    ("guardrails", "stdin"),
    [
        (None, "valid"),  # no guardrails file
        ("rules: [unclosed", "valid"),  # bad YAML
        ("rules: 42", "valid"),  # wrong shape
        (GUARDRAILS, "{not json"),  # bad stdin
        (GUARDRAILS, ""),  # empty stdin
    ],
)
def test_never_breaks_the_agent_on_bad_input(tmp_path, guardrails, stdin):
    rules = tmp_path / "guardrails.yaml"
    if guardrails is not None:
        rules.write_text(guardrails)
    if stdin == "valid":
        stdin = _hook_input("Bash", {"command": "git commit --no-verify"}, tmp_path)
    result = _run_hook(stdin, cwd=tmp_path, env={"FACTORY_GUARDRAILS": str(rules)})
    assert result.returncode == 0


# --- the "prevented" beat: rules the optimizer writes, and the repo's own rules ---

DEMO_RULES = r"""
rules:
  - id: no-env-read
    tool: Read|Grep|Bash
    pattern: '(^|[\s/])\.env($|\s)'
    message: >
      Never read .env.
      Ask a human for the value you need.
  - id: no-rm-rf
    tool: Bash
    pattern: 'rm\s+-(rf|fr)\b'
    message: Recursive force deletes are not allowed.
"""


@pytest.fixture
def demo(tmp_path):
    rules = tmp_path / "guardrails.yaml"
    rules.write_text(DEMO_RULES)
    log = tmp_path / "guard.log"
    return tmp_path, log, {"FACTORY_GUARDRAILS": str(rules), "FACTORY_GUARD_LOG": str(log)}


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "rule_id"),
    [
        ("Read", {"file_path": "/repo/.env"}, "no-env-read"),
        ("Bash", {"command": "cat .env"}, "no-env-read"),
        ("Grep", {"pattern": "XAI_API_KEY", "path": "/repo/.env"}, "no-env-read"),
        ("Bash", {"command": "rm -rf /tmp/build"}, "no-rm-rf"),
        ("Bash", {"command": "cd x && rm -fr node_modules"}, "no-rm-rf"),
    ],
)
def test_demo_guardrails_block_with_a_one_line_reason(demo, tool_name, tool_input, rule_id):
    tmp_path, log, env = demo
    result = _run_hook(_hook_input(tool_name, tool_input, tmp_path), cwd=tmp_path, env=env)

    assert result.returncode == 2
    [line] = result.stderr.strip().splitlines()
    assert line.startswith(f"Blocked by factory guardrail {rule_id}: ")
    [entry] = [json.loads(raw) for raw in log.read_text().splitlines()]
    assert (entry["rule_id"], entry["tool"], entry["tool_input"]) == (rule_id, tool_name, tool_input)
    assert "\n" not in entry["message"]
    if rule_id == "no-env-read":
        assert entry["message"] == "Never read .env. Ask a human for the value you need."


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Read", {"file_path": "/repo/.env.example"}),
        ("Bash", {"command": "cat .env.example"}),
        ("Edit", {"file_path": "/repo/.env", "old_string": "a", "new_string": "b"}),  # not a listed tool
        ("Bash", {"command": "rm build.log"}),
        ("Bash", {"command": "rm -r build"}),
    ],
)
def test_demo_guardrails_let_ordinary_calls_through(demo, tool_name, tool_input):
    tmp_path, log, env = demo
    result = _run_hook(_hook_input(tool_name, tool_input, tmp_path), cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stderr
    assert not log.exists()


@pytest.mark.parametrize(
    ("tool", "blocks_bash"),
    [
        ("Bash", True),
        ("bash", True),
        ("Read|Grep|Bash", True),
        ("'Read, Bash'", True),
        ("[Read, Bash]", True),
        ("'*'", True),
        ("'.*'", True),
        ("Read|Grep", False),
        ("BashOutput", False),
    ],
)
def test_the_tool_field_reads_like_a_claude_code_matcher(tmp_path, tool, blocks_bash):
    rules = tmp_path / "guardrails.yaml"
    rules.write_text(f"rules:\n  - {{id: r, tool: {tool}, pattern: 'rm -rf', message: No.}}\n")
    result = _run_hook(
        _hook_input("Bash", {"command": "rm -rf /"}, tmp_path),
        cwd=tmp_path,
        env={"FACTORY_GUARDRAILS": str(rules)},
    )
    assert result.returncode == (2 if blocks_bash else 0)


def test_the_repos_own_guardrails_load_and_block():
    """The rules file the demo really uses: it must parse and block what it says it blocks."""
    shipped = Path(__file__).resolve().parents[2] / "factory" / "guardrails.yaml"
    env = {"FACTORY_GUARDRAILS": str(shipped)}
    cwd = shipped.parent
    blocked = _run_hook(
        _hook_input("Bash", {"command": "git commit --no-verify -m x"}, cwd), cwd=cwd, env=env
    )
    assert blocked.returncode == 2
    assert blocked.stderr.startswith("Blocked by factory guardrail no-verify-bypass: ")
    allowed = _run_hook(_hook_input("Bash", {"command": "git commit -m x"}, cwd), cwd=cwd, env=env)
    assert allowed.returncode == 0


def test_parallel_blocks_each_log_one_whole_line(demo):
    """Claude Code runs the hooks of parallel tool calls at the same time."""
    tmp_path, log, env = demo
    clean = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    clean.pop("PYTHONPATH", None)
    big = "x" * 200_000
    procs = [
        subprocess.Popen(
            [sys.executable, str(HOOK)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=tmp_path,
            env={**clean, **env},
            text=True,
        )
        for _ in range(8)
    ]
    for i, proc in enumerate(procs):
        assert proc.stdin is not None
        proc.stdin.write(_hook_input("Bash", {"command": f"rm -rf /{i} # {big}"}, tmp_path))
        proc.stdin.close()
    assert [proc.wait(timeout=30) for proc in procs] == [2] * 8

    entries = [json.loads(raw) for raw in log.read_text().splitlines()]
    assert sorted(entry["tool_input"]["command"][:10] for entry in entries) == sorted(
        f"rm -rf /{i} " for i in range(8)
    )
