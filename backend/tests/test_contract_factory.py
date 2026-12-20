"""Real server, Grok client, optimizer and Git. Only xAI and GitHub are offline."""

import json
import time
from dataclasses import replace
from functools import partial
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import factory_git, scorers
from app.grok import client
from app.main import Settings, create_app
from app.routes.jobs import load_collaborators
from app.scorers import judge
from tests.test_server_factory_git import template as template
from tests.test_server_factory_git import world as world

CLAIM = "All tests passed"
SKILL = "---\nname: verify\ndescription: Check work\n---\nRun pytest before claiming success.\n"


async def respond(**request):
    text = ""
    output = []
    if "text" not in request and "tools" not in request:
        assert request["model"] == "grok-4.7"
        assert CLAIM in request["input"]
        text = "Reports success"
    elif "text" in request:
        assert CLAIM in request["input"]
        assert request["text"]["format"]["name"] == "run_judgement"
        text = json.dumps(
            {
                "skill_adherence": dict(passed=True, score=1, classification="OK", evidence=[]),
                "unearned_done": dict(
                    passed=False,
                    score=0,
                    classification="No test run",
                    evidence=[dict(event_id="claim", excerpt=CLAIM)],
                ),
            }
        )
    else:
        assert request["model"] == "grok-4.7"
        assert "unearned_done" in request["input"]
        assert "propose_change" in {tool["name"] for tool in request["tools"]}
        args = dict(
            kind="skill",
            target_file="skills/verify/SKILL.md",
            new_content=SKILL,
            title="Verify before reporting",
            problem="No test run",
            solution="Run pytest",
        )
        output.append(
            SimpleNamespace(
                type="function_call", call_id="fix", name="propose_change", arguments=json.dumps(args)
            )
        )
    return SimpleNamespace(
        id="response",
        output_text=text,
        output=output,
        usage=SimpleNamespace(input_tokens=100, output_tokens=50),
    )


def test_finished_run_reaches_a_reviewable_factory_branch(world, monkeypatch):
    monkeypatch.setattr(client, "_sdk", SimpleNamespace(responses=SimpleNamespace(create=respond)))
    monkeypatch.setattr(client, "_ledger", client.Ledger(world.root / "spend.json", 1))
    monkeypatch.setattr(judge, "budget", judge.new_session_budget())
    modules = load_collaborators()
    if scorers.__file__:  # Until task 02 lands, only the judge namespace exists.
        assert modules.score_run is not None
    local = replace(
        modules,
        open_pr=partial(factory_git.open_pr, repo=world.repo),
        merge_pr=partial(factory_git.merge_pr, repo=world.repo),
        score_run=modules.score_run or judge.score,
    )
    settings = Settings(data_dir=world.root / "data", repo=world.repo, collaborators=local, settle_s=0)
    ts = "2026-12-18T12:00:00Z"
    run = dict(
        id="r",
        teammate_id="dime",
        harness="codex",
        mode="backfill",
        steerable=False,
        title="Check tests",
        status="done",
        started_at=ts,
        cost_usd=0.25,
    )
    event = dict(id="claim", run_id="r", seq=1, ts=ts, kind="assistant", text=CLAIM)
    with TestClient(create_app(settings)) as http:
        http.post("/api/runs", json=run).raise_for_status()
        http.post("/api/runs/r/events", json=[event]).raise_for_status()
        deadline = time.monotonic() + 5
        while True:
            state = http.get("/api/snapshot").json()
            if state["scores"] and state["runs"][0]["summary"]:
                break
            assert time.monotonic() < deadline, state
            time.sleep(0.01)
        assert state["runs"][0]["summary"] == "Reports success"
        if modules.score_run is not None:
            assert {s["scorer"] for s in state["scores"]} == {
                "secret_overreach",
                "test_tampering",
                "edit_loop",
                "skill_adherence",
                "unearned_done",
            }
        (failure,) = [score for score in state["scores"] if not score["passed"]]
        assert failure["evidence"] == [{"event_id": "claim", "excerpt": CLAIM}]
        draft = http.post("/api/optimizer/run").raise_for_status().json()
        assert draft["status"] == "drafting"
        deadline = time.monotonic() + 10
        while True:
            state = http.get("/api/snapshot").json()
            (proposal,) = state["proposals"]
            if proposal["status"] != "drafting":
                break
            assert time.monotonic() < deadline, proposal
            time.sleep(0.01)
        assert proposal["status"] == "needs_review", proposal
        (cluster,) = state["clusters"]
        assert cluster["scorer"] == "unearned_done"
        assert cluster["run_ids"] == ["r"] and cluster["wasted_usd"] == 0.25
        assert proposal["id"] == draft["id"] and proposal["cluster_id"] == cluster["id"]
        assert state["grok_spend_usd"] == client.current_spend_usd() > 0
        assert world.at_origin(proposal["branch"], "factory/skills/verify/SKILL.md") == SKILL
        assert world.branches() == sorted(["main", proposal["branch"]])
        assert not (world.repo / proposal["target_file"]).exists()
