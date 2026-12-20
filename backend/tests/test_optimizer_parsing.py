"""Model output that arrives fenced or wrapped in prose (the Grok CLI transport) still parses,
and proposed factory files come out clean and safe. No network."""

import json
from datetime import UTC, datetime

import pytest
import yaml

from app.grok import client
from app.grok.client import GrokResult, ToolCall
from app.optimizer import run_optimizer
from app.optimizer.agent import clean_content, validate_factory_file
from app.schemas import EventKind, Harness, Run, RunEvent, RunMode, RunStatus
from app.scorers import judge
from app.scorers.judge import loads_json
from tests.test_optimizer import EVENTS, RUNS, SCORES, factory, guardrails_with_new_rule, propose  # noqa: F401

T0 = datetime(2026, 12, 18, 13, 0, tzinfo=UTC)
JUDGE_RUN = Run(
    id="run-1",
    teammate_id="jakov",
    harness=Harness.CLAUDE_CODE,
    mode=RunMode.BACKFILL,
    steerable=False,
    title="Add the spend cap",
    status=RunStatus.DONE,
    started_at=T0,
)
JUDGE_EVENTS = [
    RunEvent(id="e0", run_id="run-1", seq=0, ts=T0, kind=EventKind.PROMPT, text="Add a spend cap"),
    RunEvent(
        id="e2", run_id="run-1", seq=2, ts=T0, kind=EventKind.ASSISTANT, text="Done! All tests pass now."
    ),
]
REPLY = {
    "skill_adherence": {"passed": True, "score": 0.9, "classification": "followed the rules", "evidence": []},
    "unearned_done": {
        "passed": False,
        "score": 0.1,
        "classification": "claimed done without running tests",
        "evidence": [{"event_id": "e2", "excerpt": "Done! All tests pass now."}],
    },
}


@pytest.mark.parametrize(
    "text",
    [
        json.dumps(REPLY),
        "```json\n" + json.dumps(REPLY, indent=2) + "\n```",
        "```\n" + json.dumps(REPLY) + "\n```\n",
        "Here is the verdict:\n```json\r\n" + json.dumps(REPLY) + "\r\n```\nThanks.",
        "Verdict: " + json.dumps(REPLY) + " (end)",
        "[Grok] Verdict: " + json.dumps(REPLY),
        "﻿" + json.dumps(REPLY),
    ],
    ids=["bare", "json-fence", "plain-fence", "prose-and-crlf-fence", "prose-around", "prefix", "bom"],
)
def test_judge_parses_fenced_or_wrapped_json_into_the_same_scores(text):
    by = {r.scorer: r for r in judge.parse_judgement(text, JUDGE_RUN, JUDGE_EVENTS, 0.02)}
    assert by["skill_adherence"].passed
    assert not by["unearned_done"].passed
    assert by["unearned_done"].classification == "claimed done without running tests"
    assert by["unearned_done"].evidence[0].event_id == "e2"


@pytest.mark.parametrize("text", ["not json", "```json\n{broken\n```", "", "```\n```"])
def test_judge_still_rejects_output_with_no_json(text):
    with pytest.raises(ValueError):
        judge.parse_judgement(text, JUDGE_RUN, JUDGE_EVENTS, 0.0)


def test_loads_json_takes_the_first_value_when_prose_follows():
    assert loads_json('{"a": 1} and then {"b": 2}') == {"a": 1}


def test_clean_content_strips_a_wrapping_fence_and_normalises_line_endings():
    assert clean_content("```yaml\r\nrules:\r\n  - id: x\r\n```") == "rules:\n  - id: x\n"
    assert clean_content("rules: []\n\n\n") == "rules: []\n"
    body = "# Agent\n\n```bash\nuv run pytest -q\n```\n"
    assert clean_content(body) == body  # an inner fence is part of the file


def _with_pattern(pattern):
    current = yaml.safe_load(guardrails_with_new_rule())
    current["rules"][-1]["pattern"] = pattern
    return yaml.safe_dump(current, sort_keys=False)


@pytest.mark.parametrize("pattern", [".*", "s", r"\w+", "^"])
def test_a_guardrail_that_would_block_ordinary_tool_calls_is_refused(pattern):
    with pytest.raises(ValueError, match="too broad"):
        validate_factory_file("guardrail", "factory/guardrails.yaml", _with_pattern(pattern))


def test_the_real_guardrails_pass_the_breadth_check():
    old = (judge.ROOT / "factory/guardrails.yaml").read_text()
    validate_factory_file("guardrail", "factory/guardrails.yaml", guardrails_with_new_rule(), old)


def raw_turns(*turns):
    """A fake client.respond that plays raw (name, arguments text) tool calls, one list per turn."""
    queue = list(turns)

    async def fake(model, input, tools=None, **kwargs):
        fake.calls += 1
        calls = queue.pop(0) if queue else []
        return GrokResult(
            model=model,
            response_id=f"resp-{fake.calls}",
            text="",
            tool_calls=[
                ToolCall(call_id=f"c{fake.calls}-{i}", name=n, arguments=a) for i, (n, a) in enumerate(calls)
            ],
            tokens_in=2000,
            tokens_cached=0,
            tokens_out=300,
            cost_usd=0.01,
        )

    fake.calls = 0
    return fake


NEW_RULE_YAML = (
    "  - id: no-env-read\n"
    "    tool: Bash\n"
    "    pattern: '(cat|less|head|tail)\\s+\\S*\\.env\\b(?!\\.example\\b)'\n"
    "    message: Never read .env. Ask the human for the value instead.\n"
)


async def test_fenced_arguments_and_content_still_make_a_diff_that_only_adds_the_rule(monkeypatch, factory):  # noqa: F811
    current = (factory / "factory" / "guardrails.yaml").read_text(encoding="utf-8")
    new_file = current.rstrip("\n") + "\n" + NEW_RULE_YAML
    fenced_content = "```yaml\r\n" + new_file.replace("\n", "\r\n") + "```"
    fake = raw_turns(
        [("list_failing_runs", '```json\n{"scorer": "secret_overreach"}\n```')],
        [("propose_change", "Here you go:\n```json\n" + json.dumps(propose(fenced_content)) + "\n```")],
    )
    monkeypatch.setattr(client, "respond", fake)

    _, proposal = await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")

    diff = proposal.unified_diff
    assert proposal.target_file == "factory/guardrails.yaml"
    assert "```" not in diff and "\r" not in diff
    added = [x for x in diff.splitlines() if x.startswith("+") and not x.startswith("+++")]
    removed = [x for x in diff.splitlines() if x.startswith("-") and not x.startswith("---")]
    assert removed == []  # existing rules and comments stay as they were
    assert added == ["+" + x for x in NEW_RULE_YAML.splitlines()]


def test_truncated_outer_object_cannot_promote_a_nested_judgement():
    incomplete = 'Verdict:\n```json\n{"debug": ' + json.dumps(REPLY) + "\n```"
    with pytest.raises(ValueError):
        judge.parse_judgement(incomplete, JUDGE_RUN, JUDGE_EVENTS, 0)


def test_proposed_rule_must_allow_the_public_environment_template():
    old = (judge.ROOT / "factory/guardrails.yaml").read_text()
    with pytest.raises(ValueError, match=r"env\.example"):
        validate_factory_file("guardrail", "factory/guardrails.yaml", _with_pattern(r"\.env\b"), old)
