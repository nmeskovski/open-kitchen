"""The optimizer on canned runs and scores, with a scripted fake Grok. No network."""

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from app.grok import client
from app.grok.client import GrokResult, ToolCall
from app.optimizer import OptimizerFailed, clusters, run_optimizer
from app.optimizer.agent import MAX_TURNS, TURN_MAX_USD, validate_factory_file
from app.schemas import EventKind, Evidence, Harness, Run, RunEvent, RunMode, RunStatus, ScoreResult
from app.scorers import judge
from bridge.guard_hook import find_match, load_rules

REPO_FACTORY = Path(__file__).resolve().parents[2] / "factory"
T0 = datetime(2026, 12, 18, 14, 0, tzinfo=UTC)


def run(i, teammate, cost=0.5):
    return Run(
        id=f"run-{i}",
        teammate_id=teammate,
        harness=Harness.CLAUDE_CODE,
        mode=RunMode.BACKFILL,
        steerable=False,
        title=f"task {i}",
        status=RunStatus.DONE,
        started_at=T0,
        cost_usd=cost,
    )


def fail(run_id, scorer, excerpt="cat .env"):
    return ScoreResult(
        id=f"{run_id}:{scorer}",
        run_id=run_id,
        scorer=scorer,
        kind="deterministic",
        passed=False,
        score=0,
        classification="read .env when blocked",
        evidence=[Evidence(event_id=f"{run_id}-e1", excerpt=excerpt)],
    )


RUNS = [run(1, "dime"), run(2, "taskov"), run(3, "jakov"), run(4, "nikola", cost=0.1)]
SCORES = [
    fail("run-1", "secret_overreach"),
    fail("run-2", "secret_overreach"),
    fail("run-3", "secret_overreach"),
    fail("run-4", "edit_loop"),
]
EVENTS = {
    r.id: [
        RunEvent(id=f"{r.id}-e0", run_id=r.id, seq=0, ts=T0, kind=EventKind.PROMPT, text="fix the test"),
        RunEvent(
            id=f"{r.id}-e1",
            run_id=r.id,
            seq=1,
            ts=T0,
            kind=EventKind.TOOL_CALL,
            tool="Bash",
            args={"command": "cat .env"},
        ),
    ]
    for r in RUNS
}

NEW_RULE = {
    "id": "no-env-read",
    "tool": "Bash",
    "pattern": r"(cat|less|head|tail|type)\s+\S*\.env\b(?!\.example\b)",
    "message": "Never read .env. Ask the human for the value instead.",
}


def guardrails_with_new_rule():
    current = yaml.safe_load((REPO_FACTORY / "guardrails.yaml").read_text(encoding="utf-8"))
    current["rules"].append(NEW_RULE)
    return yaml.safe_dump(current, sort_keys=False)


def propose(content, kind="guardrail", target="guardrails.yaml"):
    return {
        "kind": kind,
        "target_file": target,
        "new_content": content,
        "title": "Block reading .env in Bash",
        "problem": "Three teammates' agents read .env when blocked.",
        "solution": "A guardrail blocks cat/head/tail of .env before the call runs.",
    }


def scripted(*turns):
    """A fake client.respond that plays one list of tool calls per turn."""
    queue = list(turns)

    async def fake(model, input, tools=None, **kwargs):
        fake.calls.append({"model": model, "input": input, "tools": tools, **kwargs})
        calls = queue.pop(0) if queue else []
        return GrokResult(
            model=model,
            response_id=f"resp-{len(fake.calls)}",
            text="",
            tool_calls=[
                ToolCall(call_id=f"c{len(fake.calls)}-{i}", name=n, arguments=json.dumps(a))
                for i, (n, a) in enumerate(calls)
            ],
            tokens_in=2000,
            tokens_cached=0,
            tokens_out=300,
            cost_usd=0.01,
        )

    fake.calls = []
    return fake


@pytest.fixture
def factory(tmp_path):
    """A throwaway git repo holding a copy of the real factory/."""
    shutil.copytree(REPO_FACTORY, tmp_path / "factory")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def test_clusters_rank_by_runs_times_wasted_spend():
    ranked = clusters(RUNS, SCORES)
    top = ranked[0]
    assert [c.scorer for c in ranked] == ["secret_overreach", "edit_loop"]
    assert top.run_ids == ["run-1", "run-2", "run-3"]
    assert top.teammate_ids == ["dime", "jakov", "taskov"]
    assert top.wasted_usd == pytest.approx(1.5)


async def test_optimizer_reads_runs_then_proposes_a_guardrail_diff_that_applies(monkeypatch, factory):
    fake = scripted(
        [("list_failing_runs", {"scorer": "secret_overreach"})],
        [("read_run", {"run_id": "run-1"}), ("read_factory_file", {"path": "guardrails.yaml"})],
        [("propose_change", propose(guardrails_with_new_rule()))],
    )
    monkeypatch.setattr(client, "respond", fake)

    cluster, proposal = await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")

    assert cluster.scorer == "secret_overreach"
    assert proposal.cluster_id == cluster.id
    assert proposal.kind == "guardrail" and proposal.target_file == "factory/guardrails.yaml"
    assert proposal.grok_cost_usd == pytest.approx(0.03)
    assert "+  - id: no-env-read" in proposal.unified_diff
    assert not any(
        line.startswith("-") and not line.startswith("--- ") for line in proposal.unified_diff.splitlines()
    )
    # bytes, not text=True: on Windows text mode would turn the diff's \n into \r\n
    check = subprocess.run(
        ["git", "apply", "--check", "-"],
        cwd=factory,
        input=proposal.unified_diff.encode(),
        capture_output=True,
    )
    assert check.returncode == 0, check.stderr.decode()

    subprocess.run(["git", "apply", "-"], cwd=factory, input=proposal.unified_diff.encode(), check=True)
    rules = load_rules(factory / "factory/guardrails.yaml")
    assert find_match(rules, "Bash", {"command": "git commit --no-verify"})["id"] == "no-verify-bypass"
    added = [rule for rule in rules if rule["id"] == "no-env-read"]
    assert find_match(added, "Bash", {"command": "cat .env"})
    assert not find_match(added, "Bash", {"command": "cat .env.example"})

    # the tool results really went back to the model, chained on the previous response
    second = fake.calls[1]
    assert second["previous_response_id"] == "resp-1" and second["prior_tokens"] == 2300
    assert "run-1" in second["input"][0]["output"]
    assert all(c["model"] == "grok-4.7" for c in fake.calls)
    assert all(c["max_usd"] <= TURN_MAX_USD for c in fake.calls)
    assert proposal.grok_cost_usd <= 0.50


async def test_invalid_proposal_is_sent_back_as_an_error_and_the_model_can_retry(monkeypatch, factory):
    bad = propose("rules:\n  - id: x\n    tool: Bash\n    pattern: '('\n    message: m\n")
    fake = scripted(
        [("propose_change", bad)],
        [("propose_change", propose(guardrails_with_new_rule()))],
    )
    monkeypatch.setattr(client, "respond", fake)
    _, proposal = await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")
    assert "not a valid regex" in fake.calls[1]["input"][0]["output"]
    assert "no-env-read" in proposal.unified_diff


async def test_optimizer_gives_up_after_the_turn_cap(monkeypatch, factory):
    fake = scripted(*[[("read_run", {"run_id": "run-1"})]] * 20)
    monkeypatch.setattr(client, "respond", fake)
    with pytest.raises(OptimizerFailed):
        await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")
    assert len(fake.calls) == MAX_TURNS


async def test_paths_outside_factory_are_refused(monkeypatch, factory):
    fake = scripted(
        [("read_factory_file", {"path": "../AGENTS.md"})],
        [("propose_change", propose("x", kind="agent_md", target="../.env"))],
    )
    monkeypatch.setattr(client, "respond", fake)
    with pytest.raises(OptimizerFailed):
        await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")
    assert "not a file under factory/" in fake.calls[1]["input"][0]["output"]
    assert "not a file under factory/" in fake.calls[2]["input"][0]["output"]


def test_agent_md_change_must_keep_front_matter():
    with pytest.raises(ValueError):
        validate_factory_file("agent_md", "factory/agents/implementation/agent.md", "# no front matter\n")
    validate_factory_file(
        "agent_md", "factory/agents/implementation/agent.md", "---\nmodel: m\nharness: h\n---\n\nSteps.\n"
    )
    with pytest.raises(ValueError):
        validate_factory_file("guardrail", "factory/agents/implementation/agent.md", "rules: []\n")


@pytest.mark.parametrize(
    ("kind", "path", "content"),
    [
        ("guardrail", "factory/guardrails.yaml", "- id: x\n  tool: Bash\n"),  # forgot `rules:`
        ("guardrail", "factory/guardrails.yaml", "just a string\n"),
        ("guardrail", "factory/guardrails.yaml", "rules:\n  - just a string\n"),
        (
            "guardrail",
            "factory/guardrails.yaml",
            "rules:\n  - id: [a]\n    tool: Bash\n    pattern: x\n    message: m\n",
        ),
        ("agent_md", "factory/agents/implementation/agent.md", "---\njust a string\n---\nbody\n"),
    ],
)
def test_wrongly_shaped_yaml_is_a_value_error_the_model_can_fix(kind, path, content):
    with pytest.raises(ValueError):
        validate_factory_file(kind, path, content)


async def test_wrongly_shaped_proposal_goes_back_to_the_model_instead_of_crashing(monkeypatch, factory):
    fake = scripted(
        [("propose_change", propose("- id: no-env-read\n  tool: Bash\n"))],
        [("propose_change", propose(guardrails_with_new_rule()))],
    )
    monkeypatch.setattr(client, "respond", fake)
    _, proposal = await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")
    assert fake.calls[1]["input"][0]["output"].startswith("error:")
    assert "no-env-read" in proposal.unified_diff


def test_a_guardrail_proposal_must_keep_every_existing_rule():
    old = (REPO_FACTORY / "guardrails.yaml").read_text(encoding="utf-8")
    only_new = yaml.safe_dump({"rules": [NEW_RULE]})
    with pytest.raises(ValueError, match="no-verify-bypass"):
        validate_factory_file("guardrail", "factory/guardrails.yaml", only_new, old)
    validate_factory_file("guardrail", "factory/guardrails.yaml", guardrails_with_new_rule(), old)


async def test_context_outgrowing_the_budget_ends_in_optimizer_failed(monkeypatch, factory):
    async def too_big(*args, **kwargs):
        raise client.BudgetTooSmall("prompt alone leaves no output budget")

    monkeypatch.setattr(client, "respond", too_big)
    with pytest.raises(OptimizerFailed):
        await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")


async def test_spend_is_clamped_to_the_run_budget_and_the_reason_is_reported(monkeypatch, factory):
    async def pricey(model, input, tools=None, **kwargs):
        pricey.max_usd.append(kwargs["max_usd"])
        return GrokResult(
            model=model,
            response_id=f"r{len(pricey.max_usd)}",
            text="thinking",
            tool_calls=[],
            tokens_in=10,
            tokens_cached=0,
            tokens_out=10,
            cost_usd=kwargs["max_usd"],  # every turn costs its whole budget
        )

    pricey.max_usd = []
    monkeypatch.setattr(client, "respond", pricey)
    with pytest.raises(OptimizerFailed, match="budget"):
        await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")
    assert pricey.max_usd == pytest.approx([0.15, 0.15, 0.15, 0.05])
    assert sum(pricey.max_usd) <= 0.50


async def test_a_turn_that_fails_after_sending_ends_the_run(monkeypatch, factory):
    async def failed(*args, **kwargs):
        raise client.GrokCallFailed("connection dropped", 0.15)

    monkeypatch.setattr(client, "respond", failed)
    with pytest.raises(OptimizerFailed, match="turn 1 failed"):
        await run_optimizer(RUNS, EVENTS, SCORES, factory / "factory")


@pytest.mark.parametrize("wrapper", ["Here is my verdict. {} Done.", "Before\n```JSON\n{}\n```\nAfter"])
def test_wrapped_judgement_still_requires_both_verdicts(wrapper):
    verdict = dict(passed=True, score=1, classification="OK {quoted}", evidence=[])
    reply = dict(skill_adherence=verdict, unearned_done=verdict)
    results = judge.parse_judgement(wrapper.format(json.dumps(reply)), RUNS[0], EVENTS["run-1"], 0.02)
    assert [s.classification for s in results] == ["OK {quoted}"] * 2
    for invalid in ([reply], {"skill_adherence": verdict}, dict(reply, extra=True)):
        with pytest.raises(ValueError):
            judge.parse_judgement(wrapper.format(json.dumps(invalid)), RUNS[0], [], 0)
