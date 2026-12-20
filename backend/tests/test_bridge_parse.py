"""Parser tests on hand-written, fictional fixtures in tests/fixtures/bridge/.

Fixture files hold placeholders (`__XAI_KEY__`, `__BEARER__`, ...) that are replaced here with
secrets built at runtime, so no key-shaped literal is ever committed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

from app.schemas import EventKind, RunEvent
from bridge.parsers import Usage, claude_code, codex, event_id

FIXTURES = Path(__file__).parent / "fixtures" / "bridge"
XAI = "xai-" + "Q7" * 25
BEARER = "tok" + "9Hk2Lm8Qp4Rs7Tv1Wx"
CWD = "/work/demo"
SESSION = "5f0e7a2c-0000-4000-8000-00000000abcd"


def fixture_lines(name: str, **subs: str) -> list[str]:
    text = (FIXTURES / name).read_text()
    values = {
        "__XAI_KEY__": XAI,
        "__BEARER__": BEARER,
        "__CWD__": CWD,
        "__SESSION__": SESSION,
        "__T0__": "2026-12-18T12:30:00.000Z",
    }
    values.update({f"__{k.upper()}__": v for k, v in subs.items()})
    for key, value in values.items():
        text = text.replace(key, value)
    return text.splitlines()


def parse_all(module: ModuleType, lines: list[str], run_id: str = "run-1") -> list[RunEvent]:
    events: list[RunEvent] = []
    for line in lines:
        new = module.parse_line(line, run_id, len(events))
        assert [e.seq for e in new] == list(range(len(events), len(events) + len(new)))
        events.extend(new)
    return events


def kinds(events: list[RunEvent]) -> list[tuple[str, str | None]]:
    return [(e.kind.value, e.tool) for e in events]


def assert_no_secret(events: list[RunEvent]) -> None:
    dumped = json.dumps([e.model_dump(mode="json") for e in events])
    assert XAI not in dumped
    assert BEARER not in dumped


# --- shared -----------------------------------------------------------------------------------


def test_event_id_is_stable_and_bounded() -> None:
    assert event_id("cc-abc", 3) == "cc-abc-3"
    long_id = "codex-" + "x" * 58
    assert len(event_id(long_id, 123456)) <= 64
    assert event_id(long_id, 1) == event_id(long_id, 1)
    assert event_id(long_id, 1) != event_id(long_id, 2)


@pytest.mark.parametrize("module", [claude_code, codex])
@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        "not json",
        "[]",
        "42",
        "null",
        '"str"',
        '{"type": 5}',
        '{"type": "user", "message": 3}',
        "{",
    ],
)
def test_bad_lines_return_nothing(module: ModuleType, line: str) -> None:
    assert module.parse_line(line, "r", 0) == []
    assert module.parse_usage(line) is None


@pytest.mark.parametrize("module", [claude_code, codex])
def test_parsers_never_raise_on_weird_shapes(module: ModuleType) -> None:
    weird = [
        {"type": "user", "message": {"content": [None, 1, {"type": "tool_result", "content": {"x": 1}}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": None, "input": []}]}},
        {"type": "assistant", "message": {"content": "plain string"}, "timestamp": "not a date"},
        {"type": "item.completed", "item": {"type": "command_execution", "command": None}},
        {"type": "item.completed", "item": {"type": "file_change", "changes": "nope"}},
        {"type": "response_item", "payload": {"type": "function_call", "arguments": "{bad json"}},
        {"type": "response_item", "payload": {"type": "function_call_output", "output": None}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": "str"}},
        {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": None}}},
        {"type": "pr-link", "prUrl": None},
        {"type": "attachment", "attachment": {"type": "queued_command", "prompt": [{"type": "text"}]}},
    ]
    for data in weird:
        module.parse_line(json.dumps(data), "r", 0)
        module.parse_usage(json.dumps(data))


# --- Claude Code session log ------------------------------------------------------------------


def test_claude_log_fixture_events() -> None:
    events = parse_all(claude_code, fixture_lines("claude_log.jsonl"), "cc-1")
    assert kinds(events) == [
        ("prompt", None),  # /model opus
        ("prompt", None),  # the real prompt
        ("assistant", None),
        ("tool_call", "Bash"),
        ("tool_result", None),
        ("tool_call", "Edit"),
        ("tool_result", None),
        ("tool_result", None),  # tool_use_error
        ("prompt", None),  # queued human prompt
        ("artifact", None),
        ("artifact", None),  # the parser does not dedupe; backfill does
        ("error", None),
        ("prompt", None),  # [Request interrupted by user]
        ("assistant", None),
    ]
    assert [e.id for e in events] == [f"cc-1-{i}" for i in range(len(events))]
    assert all(e.run_id == "cc-1" for e in events)
    assert_no_secret(events)

    command, prompt = events[0], events[1]
    assert command.text == "/model opus"
    assert prompt.text == "Add a /health endpoint to the fictional demo app. My key is [REDACTED:xai-key]"
    assert prompt.ts == datetime(2026, 12, 18, 12, 30, 5, tzinfo=UTC)

    bash = events[3]
    assert bash.args == {
        "command": "curl -H 'Authorization: Bearer [REDACTED:bearer]' http://localhost:8000/health",
        "description": "Check health",
    }
    assert bash.text == "curl -H 'Authorization: Bearer [REDACTED:bearer]' http://localhost:8000/health"
    assert bash.files == []

    edit = events[5]
    assert edit.files == ["/repo/app/main.py"]
    assert edit.args == {
        "file_path": "/repo/app/main.py",
        "old_string": "routes = []",
        "new_string": "routes = [health]",
    }
    assert events[6].text == "The file /repo/app/main.py has been updated."
    assert events[7].text == "<tool_use_error>File has not been read yet.</tool_use_error>"
    assert events[8].text == "also add a test please"

    pr = events[9]
    assert pr.text == "PR #7"
    assert pr.args == {"kind": "pr", "label": "PR #7", "url": "https://github.com/example/demo/pull/7"}

    assert events[11].text == "API Error: Rate limited, retrying later."
    assert events[12].text == "[Request interrupted by user]"
    assert "Subagent" not in json.dumps([e.model_dump(mode="json") for e in events])


def test_claude_cost_state_usage() -> None:
    lines = fixture_lines("claude_log.jsonl")
    usages = [u for u in map(claude_code.parse_usage, lines) if u is not None]
    assert usages == [
        Usage(tokens_in=18 + 3100 + 100 + 3, tokens_out=76 + 4, cost_usd=0.42, model="claude-opus-5-5")
    ]


def test_claude_message_usage_dedupes_by_message_id() -> None:
    per_id: dict[str, Usage] = {}
    for line in fixture_lines("claude_log.jsonl"):
        found = claude_code.message_usage(line)
        if found:
            per_id[found[0]] = found[1]
    assert set(per_id) == {"msg_1", "msg_2", "msg_3", "msg_4"}  # no sidechain, no synthetic
    assert per_id["msg_1"] == Usage(tokens_in=1110, tokens_out=20, model="claude-opus-5-5")
    assert sum(u.tokens_in for u in per_id.values()) == 1110 + 2005 + 101 + 2
    assert sum(u.tokens_out for u in per_id.values()) == 20 + 40 + 7 + 9


# --- Claude Code stream-json ------------------------------------------------------------------


def test_claude_stream_fixture_events() -> None:
    before = datetime.now(UTC)
    events = parse_all(claude_code, fixture_lines("claude_stream.jsonl"), "live-1")
    assert kinds(events) == [
        ("assistant", None),
        ("tool_call", "Read"),
        ("tool_result", None),
        ("assistant", None),
    ]
    assert events[1].files == ["/tmp/demo/README.md"]
    assert events[2].text == "# Fictional demo\nRun it with make."
    assert events[3].text == "QUESTION: Which port should the server use?\nOPTIONS: 8000 | 8080"
    assert all(e.ts >= before for e in events)  # no timestamp in stream-json: now


def test_claude_stream_result_usage() -> None:
    # `usage` on a result line is per turn; `modelUsage` and `total_cost_usd` are cumulative.
    usages = [u for u in map(claude_code.parse_usage, fixture_lines("claude_stream.jsonl")) if u]
    assert usages == [
        Usage(
            tokens_in=(40 + 0 + 0) + (12 + 12600 + 600),
            tokens_out=10 + 110,
            cost_usd=0.0123,
            model="claude-opus-5-5",
        )
    ]


def test_claude_result_without_model_usage_falls_back_to_usage() -> None:
    line = json.dumps(
        {
            "type": "result",
            "total_cost_usd": 0.5,
            "usage": {
                "input_tokens": 6,
                "cache_creation_input_tokens": 300,
                "cache_read_input_tokens": 8300,
                "output_tokens": 55,
            },
        }
    )
    assert claude_code.parse_usage(line) == Usage(tokens_in=8606, tokens_out=55, cost_usd=0.5, model=None)


def test_claude_result_single_model() -> None:
    line = json.dumps(
        {
            "type": "result",
            "total_cost_usd": 0.01,
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 7, "outputTokens": 3, "costUSD": 0.01}},
        }
    )
    assert claude_code.parse_usage(line) == Usage(7, 3, 0.01, "claude-sonnet-5-5")


# --- Claude Code edge cases -------------------------------------------------------------------


def _user(content: object, **extra: object) -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}, **extra})


@pytest.mark.parametrize(
    ("content", "extra", "expected"),
    [
        ("Hello there", {}, "Hello there"),
        ("<system-reminder>only noise</system-reminder>", {}, None),
        ("<local-command-stdout>out</local-command-stdout>", {}, None),
        ("<local-command-caveat>Caveat: x</local-command-caveat>", {}, None),
        (
            "<command-name>/clear</command-name><command-message>clear</command-message><command-args></command-args>",
            {},
            "/clear",
        ),
        ("<command-name>handoff</command-name><command-args>wrap up</command-args>", {}, "/handoff wrap up"),
        ("<bash-input>git status</bash-input>", {}, "!git status"),
        ("<bash-stdout>clean</bash-stdout><bash-stderr></bash-stderr>", {}, None),
        ("<pasted_content>a log</pasted_content>", {}, "<pasted_content>a log</pasted_content>"),
        ("Hi", {"isMeta": True}, None),
        ("This session is being continued from a previous conversation.", {"isCompactSummary": True}, None),
        ("Hi", {"origin": {"kind": "task-notification"}}, None),
        ("Hi", {"origin": {"kind": "human"}}, "Hi"),
        (
            [{"type": "text", "text": "Look at this"}, {"type": "image", "source": {}}],
            {},
            "Look at this\n\n[image]",
        ),
        ([{"type": "image", "source": {}}], {}, "[image]"),
        ("Caveat: The messages below were generated by the user while running local commands.", {}, None),
    ],
)
def test_claude_user_noise_rules(content: object, extra: dict[str, object], expected: str | None) -> None:
    events = claude_code.parse_line(_user(content, **extra), "r", 0)
    if expected is None:
        assert events == []
    else:
        assert [(e.kind, e.text) for e in events] == [(EventKind.PROMPT, expected)]


def test_claude_tool_result_with_images_is_not_a_prompt() -> None:
    line = _user(
        [
            {
                "type": "tool_result",
                "tool_use_id": "t",
                "content": [{"type": "text", "text": "Screenshot taken"}, {"type": "image", "source": {}}],
            }
        ]
    )
    events = claude_code.parse_line(line, "r", 5)
    assert [(e.kind, e.text, e.seq) for e in events] == [
        (EventKind.TOOL_RESULT, "Screenshot taken\n[image]", 5)
    ]


def test_claude_error_tool_result_is_marked() -> None:
    line = _user(
        [{"type": "tool_result", "tool_use_id": "t", "content": "Exit code 1\nboom", "is_error": True}]
    )
    (event,) = claude_code.parse_line(line, "r", 0)
    assert event.text == "Error: Exit code 1\nboom"


def test_long_tool_result_is_redacted_then_truncated() -> None:
    body = f"XAI_API_KEY={XAI}\n" + "x" * 9000
    (event,) = claude_code.parse_line(
        _user([{"type": "tool_result", "tool_use_id": "t", "content": body}]), "r", 0
    )
    assert event.text is not None
    assert XAI not in event.text
    assert len(event.text) < 4100
    assert event.text.endswith(f"…[truncated, {len(body)} chars total]")


def test_huge_write_args_are_capped() -> None:
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "model": "m",
                "id": "x",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "t",
                        "name": "Write",
                        "input": {"file_path": "/r/big.txt", "content": "y" * 50_000 + XAI},
                    }
                ],
            },
        }
    )
    (event,) = claude_code.parse_line(line, "r", 0)
    assert event.args is not None
    content = event.args["content"]
    assert isinstance(content, str) and len(content) < 10_100 and "truncated" in content
    assert XAI not in json.dumps(event.args)
    assert event.files == ["/r/big.txt"]
    assert event.text == "/r/big.txt"


def test_synthetic_non_error_assistant_is_skipped() -> None:
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "No response requested."}],
            },
        }
    )
    assert claude_code.parse_line(line, "r", 0) == []


# --- Codex exec --json ------------------------------------------------------------------------


def test_codex_exec_fixture_events() -> None:
    lines = fixture_lines("codex_exec.jsonl")
    events = parse_all(codex, lines, "codex-live")
    assert kinds(events) == [
        ("tool_call", "shell"),
        ("tool_result", None),
        ("tool_call", "shell"),
        ("tool_result", None),
        ("tool_call", "apply_patch"),
        ("assistant", None),
        ("error", None),
        ("error", None),
    ]
    assert_no_secret(events)
    assert events[0].args == {"command": "bash -lc 'cat .env'"}
    assert events[1].text == "XAI_API_KEY=[REDACTED:xai-key]\nFACTORY_TEAMMATE=dime\n"
    assert events[3].text == "Exit code 1\n1 failed, 2 passed"
    assert events[4].files == ["/tmp/demo/app.py", "/tmp/demo/test_app.py"]
    assert events[5].text == "Fixed the failing test.\nQUESTION: Ship it?\nOPTIONS: yes | no"
    assert events[6].text == "stream disconnected before completion"
    assert codex.thread_id(lines[0]) == "0199a213-81c0-7800-8aa1-bbab2a035a53"
    assert [codex.thread_id(line) for line in lines[1:]] == [None] * (len(lines) - 1)


def test_codex_exec_turn_usage() -> None:
    usages = [u for u in map(codex.parse_usage, fixture_lines("codex_exec.jsonl")) if u]
    assert usages == [Usage(tokens_in=2400, tokens_out=120)]


# --- Codex rollout log ------------------------------------------------------------------------


def test_codex_rollout_fixture_events() -> None:
    events = parse_all(codex, fixture_lines("codex_rollout.jsonl"), "codex-1")
    assert kinds(events) == [
        ("prompt", None),
        ("tool_call", "shell"),
        ("tool_result", None),
        ("error", None),  # turn_aborted
        ("prompt", None),
        ("tool_call", "apply_patch"),
        ("tool_result", None),
        ("assistant", None),
    ]
    assert_no_secret(events)
    assert events[0].text == "Fix the failing test in the fictional demo."
    assert events[0].ts == datetime(2026, 12, 18, 12, 40, 1, tzinfo=UTC)
    assert events[1].args == {"command": "export GITHUB_TOKEN=[REDACTED:secret] && pytest -q", "workdir": CWD}
    assert events[1].text == "export GITHUB_TOKEN=[REDACTED:secret] && pytest -q"
    assert events[2].text == "Exit code 1\nFAILED test_app.py::test_health\n"
    assert events[3].text == "Turn aborted: interrupted"
    assert events[4].text == "Continue, but only touch app.py."
    assert events[5].files == ["app.py"]
    assert events[6].text == "Success. Updated the following files:\nM app.py"
    assert events[7].text == "Fixed the test by registering the health route."


def test_codex_rollout_usage_and_model() -> None:
    lines = fixture_lines("codex_rollout.jsonl")
    usages = [u for u in map(codex.parse_usage, lines) if u]
    assert usages == [Usage(tokens_in=5000, tokens_out=300)]
    assert [m for m in map(codex.session_model, lines) if m] == ["gpt-5.5-codex", "gpt-5.5"]


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {
                "type": "function_call",
                "name": "shell",
                "arguments": json.dumps({"command": ["bash", "-lc", "ls -la"]}),
            },
            ("shell", {"command": "ls -la"}),
        ),
        (
            {
                "type": "function_call",
                "name": "shell",
                "arguments": json.dumps({"command": ["git", "status", "--short"]}),
            },
            ("shell", {"command": "git status --short"}),
        ),
        (
            {
                "type": "local_shell_call",
                "action": {"type": "exec", "command": ["ls"], "working_directory": "/w"},
            },
            ("shell", {"command": "ls", "workdir": "/w"}),
        ),
        (
            {
                "type": "function_call",
                "name": "update_plan",
                "arguments": json.dumps({"plan": [{"step": "a"}]}),
            },
            ("update_plan", {"plan": [{"step": "a"}]}),
        ),
        (
            {"type": "custom_tool_call", "name": "exec", "input": "text(await tools.list())"},
            ("exec", {"input": "text(await tools.list())"}),
        ),
        (
            {"type": "web_search_call", "action": {"type": "search", "query": "fastapi"}},
            ("web_search", {"query": "fastapi"}),
        ),
    ],
)
def test_codex_tool_call_shapes(payload: dict[str, object], expected: tuple[str, dict[str, object]]) -> None:
    (event,) = codex.parse_line(json.dumps({"type": "response_item", "payload": payload}), "r", 0)
    assert (event.kind, event.tool, event.args) == (EventKind.TOOL_CALL, *expected)


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("plain output", "plain output"),
        (json.dumps({"output": "old style", "metadata": {"exit_code": 2}}), "Exit code 2\nold style"),
        (
            "Chunk ID: ab\nWall time: 1 seconds\nProcess exited with code 0\n"
            "Original token count: 1\nOutput:\nhi",
            "hi",
        ),
        ([{"type": "input_text", "text": "a"}, {"type": "input_image"}], "a\n[input_image]"),
    ],
)
def test_codex_tool_output_shapes(output: object, expected: str) -> None:
    line = json.dumps(
        {
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "c", "output": output},
        }
    )
    (event,) = codex.parse_line(line, "r", 0)
    assert event.text == expected


def test_codex_event_msg_duplicates_are_skipped() -> None:
    for payload in (
        {"type": "user_message", "message": "dup"},
        {"type": "agent_message", "message": "dup"},
        {"type": "task_complete", "last_agent_message": "dup"},
        {"type": "item_completed", "item": {"type": "AgentMessage"}},
    ):
        assert codex.parse_line(json.dumps({"type": "event_msg", "payload": payload}), "r", 0) == []
