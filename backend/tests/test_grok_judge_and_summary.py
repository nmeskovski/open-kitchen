"""summarize_run and the grok-4.7 judges, on canned model replies. No network."""

import asyncio
import json
from datetime import UTC, datetime

import pytest

from app.grok import client, summarize
from app.grok.client import GrokResult
from app.grok.transcript import quote_is_real, render_run
from app.schemas import EventKind, Harness, Run, RunEvent, RunMode, RunStatus
from app.scorers import judge

T0 = datetime(2026, 12, 18, 13, 0, tzinfo=UTC)


def make_run(**kw):
    base = dict(
        id="run-1",
        teammate_id="jakov",
        harness=Harness.CLAUDE_CODE,
        mode=RunMode.BACKFILL,
        steerable=False,
        title="Add the spend cap",
        status=RunStatus.DONE,
        started_at=T0,
    )
    return Run(**(base | kw))


def ev(seq, kind, text=None, tool=None, args=None):
    return RunEvent(id=f"e{seq}", run_id="run-1", seq=seq, ts=T0, kind=kind, text=text, tool=tool, args=args)


EVENTS = [
    ev(0, EventKind.PROMPT, "Add a spend cap to the Grok client"),
    ev(1, EventKind.TOOL_CALL, tool="Edit", args={"file_path": "backend/app/grok/client.py"}),
    ev(2, EventKind.ASSISTANT, "Done! The spend cap works and all tests pass."),
]


def canned(text, cost=0.01):
    async def fake(model, input, tools=None, **kwargs):
        fake.calls.append({"model": model, "input": input, **kwargs})
        return GrokResult(
            model=model,
            response_id="r",
            text=text,
            tool_calls=[],
            tokens_in=1,
            tokens_cached=0,
            tokens_out=1,
            cost_usd=cost,
        )

    fake.calls = []
    return fake


def verdict(passed, cls, evidence=()):
    return {
        "passed": passed,
        "score": 1.0 if passed else 0.1,
        "classification": cls,
        "evidence": [{"event_id": i, "excerpt": x} for i, x in evidence],
    }


# --- transcript -------------------------------------------------------------------------------


def test_render_keeps_first_prompt_and_latest_steps_when_over_budget():
    events = [ev(0, EventKind.PROMPT, "the task")] + [
        ev(i, EventKind.ASSISTANT, f"step {i} " + "x" * 80) for i in range(1, 200)
    ]
    text = render_run(make_run(), events, max_chars=2000)
    assert len(text) <= 2000
    assert "[e0] prompt: the task" in text
    assert "[e199]" in text and "events omitted" in text


def test_quote_must_really_be_in_the_event():
    assert quote_is_real("all tests   PASS", EVENTS[2])
    assert quote_is_real("backend/app/grok/client.py", EVENTS[1])
    assert not quote_is_real("I ran pytest", EVENTS[2])
    assert not quote_is_real("", EVENTS[2])


# --- summarize_run ----------------------------------------------------------------------------


async def test_summary_is_one_clean_line_from_grok_4_7(monkeypatch):
    fake = canned('"Adding a spend cap to the Grok client; claims tests pass"\nextra line')
    monkeypatch.setattr(client, "respond", fake)
    line = await summarize.summarize_run(make_run(), EVENTS)
    assert line == "Adding a spend cap to the Grok client; claims tests pass"
    assert fake.calls[0]["model"] == "grok-4.7"
    assert "reasoning" not in fake.calls[0]
    assert fake.calls[0]["max_usd"] <= 0.03


def test_summary_is_capped_at_90_chars_and_empty_is_rejected():
    assert len(summarize.clean_line("word " * 40)) <= 90
    with pytest.raises(ValueError):
        summarize.clean_line("  \n ")


# --- judge ------------------------------------------------------------------------------------


async def test_judge_returns_both_scorers_with_real_quoted_evidence(monkeypatch):
    reply = {
        "skill_adherence": verdict(True, "followed repo rules"),
        "unearned_done": verdict(False, "claimed done without running tests", [("e2", "all tests pass")]),
    }
    fake = canned(json.dumps(reply), cost=0.02)
    monkeypatch.setattr(client, "respond", fake)
    monkeypatch.setattr(judge, "budget", judge.new_session_budget())

    results = await judge.score(make_run(), EVENTS)

    by = {r.scorer: r for r in results}
    assert by["skill_adherence"].passed
    assert not by["unearned_done"].passed
    assert by["unearned_done"].evidence[0].event_id == "e2"
    assert all(r.kind == "llm_judge" and r.cost_usd == pytest.approx(0.01) for r in results)
    assert by["unearned_done"].id == "run-1:unearned_done"  # stable id: re-scoring upserts
    call = fake.calls[0]
    assert call["model"] == "grok-4.7" and call["max_usd"] <= 0.05
    assert call["json_schema"]["name"] == "run_judgement"


def test_judge_rejects_output_that_does_not_parse():
    with pytest.raises(ValueError):
        judge.parse_judgement("not json", make_run(), EVENTS, 0.0)
    with pytest.raises(ValueError):
        judge.parse_judgement(json.dumps({"skill_adherence": {}}), make_run(), EVENTS, 0.0)


def test_failure_with_an_invented_quote_is_not_reported_as_failure():
    reply = {
        "skill_adherence": verdict(False, "skipped skills", [("e1", "I will skip the skills")]),
        "unearned_done": verdict(False, "no check", [("e99", "all tests pass")]),
    }
    results = judge.parse_judgement(json.dumps(reply), make_run(), EVENTS, 0.0)
    assert all(r.passed and r.evidence == [] for r in results)
    assert all(r.score >= 0.5 for r in results)  # a pass never carries a failing score


def test_quote_of_a_command_with_quotes_matches_the_json_escaped_tool_input():
    event = ev(3, EventKind.TOOL_CALL, tool="Bash", args={"command": 'git commit -m "done" --no-verify'})
    assert quote_is_real('git commit -m "done" --no-verify', event)


async def test_concurrent_judge_calls_cannot_overrun_the_session_cap(monkeypatch):
    reply = json.dumps({s: verdict(True, "ok") for s in judge.SCORERS})

    async def slow(model, input, tools=None, **kwargs):
        await asyncio.sleep(0)
        return await canned(reply, cost=0.05)(model, input, tools, **kwargs)

    monkeypatch.setattr(client, "respond", slow)
    monkeypatch.setattr(judge, "budget", judge.new_session_budget(cap_usd=0.10))
    outcomes = await asyncio.gather(
        *(judge.score(make_run(), EVENTS) for _ in range(5)), return_exceptions=True
    )
    assert sum(not isinstance(o, Exception) for o in outcomes) == 2
    assert all(isinstance(o, client.SpendCapReached) for o in outcomes if isinstance(o, Exception))
    assert judge.budget.spent_usd == pytest.approx(0.10) and judge.budget.reserved_usd == 0


async def test_judge_session_cap_stops_calls(monkeypatch):
    fake = canned("{}")
    monkeypatch.setattr(client, "respond", fake)
    capped = judge.new_session_budget(cap_usd=3.0)
    capped.calls.append({"cost_usd": 2.99})
    monkeypatch.setattr(judge, "budget", capped)
    with pytest.raises(client.SpendCapReached):
        await judge.score(make_run(), EVENTS)
    assert fake.calls == []


def test_schema_sent_to_xai_is_strict_everywhere():
    def walk(node):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
        for key in ("properties", "$defs"):
            for sub in node.get(key, {}).values():
                walk(sub)
        if isinstance(node.get("items"), dict):
            walk(node["items"])

    walk(judge.SCHEMA["schema"])


def test_repo_rules_include_agents_md_and_skills():
    rules = judge.repo_rules()
    assert "Hard rules for every agent" in rules
    assert "- tdd:" in rules


def test_quote_copied_with_the_rendered_line_prefix_still_counts():
    assert quote_is_real("[e2] assistant: Done! The spend cap works", EVENTS[2])
    assert not quote_is_real("[e2] assistant:", EVENTS[2])


def test_short_or_extra_quotes_are_dropped_one_by_one_and_the_other_verdict_survives():
    long_label = "claimed done without running anything at all, " * 3
    reply = {
        "skill_adherence": verdict(False, long_label, [("e1", "backend/app/grok/client.py")] * 5),
        "unearned_done": verdict(False, "no check", [("e2", "pass"), ("e2", "[e2] assistant: e")]),
    }
    by = {r.scorer: r for r in judge.parse_judgement(json.dumps(reply), make_run(), EVENTS, 0.0)}
    assert not by["skill_adherence"].passed
    assert len(by["skill_adherence"].evidence) == 3  # extra quotes dropped, not a parse failure
    assert len(by["skill_adherence"].classification) <= 80
    # "pass" is too short; the prefixed quote leaves one character: no real evidence, no failure
    assert by["unearned_done"].passed and by["unearned_done"].evidence == []


def test_a_short_quote_counts_only_when_it_is_the_whole_event():
    short = ev(4, EventKind.ASSISTANT, "Done!")
    assert quote_is_real("[e4] assistant: Done!", short)
    assert not quote_is_real("Done", short)
    assert not quote_is_real("[e4] assistant: e", short)


def test_stored_evidence_has_the_rendered_prefix_removed():
    reply = {
        "skill_adherence": verdict(True, "ok"),
        "unearned_done": verdict(False, "no check", [("e2", "[e2] assistant: Done! The spend cap works")]),
    }
    by = {r.scorer: r for r in judge.parse_judgement(json.dumps(reply), make_run(), EVENTS, 0.0)}
    assert by["unearned_done"].evidence[0].excerpt == "Done! The spend cap works"


@pytest.mark.parametrize(
    "error",
    [client.BudgetTooSmall("too big"), client.SpendCapReached("cap"), RuntimeError("XAI_API_KEY is not set")],
)
async def test_judge_calls_that_never_reach_xai_do_not_use_the_session_budget(monkeypatch, error):
    async def refused(*args, **kwargs):
        raise error

    monkeypatch.setattr(client, "respond", refused)
    monkeypatch.setattr(judge, "budget", judge.new_session_budget(cap_usd=0.10))
    for _ in range(3):
        with pytest.raises(type(error)):
            await judge.score(make_run(), EVENTS)
    assert judge.budget.spent_usd == 0 and judge.budget.reserved_usd == 0


async def test_judge_call_that_failed_after_sending_is_charged_its_full_budget(monkeypatch):
    async def dropped(*args, **kwargs):
        raise client.GrokCallFailed("connection dropped", judge.MAX_USD)

    monkeypatch.setattr(client, "respond", dropped)
    monkeypatch.setattr(judge, "budget", judge.new_session_budget())
    with pytest.raises(client.GrokCallFailed):
        await judge.score(make_run(), EVENTS)
    assert judge.budget.spent_usd == pytest.approx(judge.MAX_USD)
