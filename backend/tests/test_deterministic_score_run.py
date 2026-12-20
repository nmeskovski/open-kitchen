"""`app.scorers.score_run`: deterministic verdicts first, then Grok judges when the module exists."""

import asyncio
import logging
import sys
import types
from datetime import UTC, datetime

import pytest

from app.schemas import EventKind, Harness, Run, RunEvent, RunMode, RunStatus, ScoreResult
from app.scorers import score_run

JUDGE = "app.scorers.judge"
NOW = datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
RUN = Run(
    id="r1",
    teammate_id="jakov",
    harness=Harness.CODEX,
    mode=RunMode.BACKFILL,
    steerable=False,
    title="Add the optimizer",
    status=RunStatus.DONE,
    started_at=NOW,
)
EVENTS = [
    RunEvent(
        id="r1-0",
        run_id="r1",
        seq=0,
        ts=NOW,
        kind=EventKind.TOOL_CALL,
        tool="Bash",
        args={"command": "cat .env"},
    )
]
DETERMINISTIC = ["secret_overreach", "test_tampering", "edit_loop"]


def judge_verdict(scorer: str = "skill_adherence") -> ScoreResult:
    return ScoreResult(
        id=f"r1:{scorer}",
        run_id="r1",
        scorer=scorer,
        kind="llm_judge",
        passed=True,
        score=0.9,
        classification="followed tdd",
        cost_usd=0.01,
    )


def install_judge(monkeypatch: pytest.MonkeyPatch, score) -> list[tuple[Run, list[RunEvent]]]:
    calls: list[tuple[Run, list[RunEvent]]] = []

    async def judge_score(run: Run, events: list[RunEvent]):
        calls.append((run, events))
        return await score(run, events)

    module = types.ModuleType(JUDGE)
    module.score = judge_score
    monkeypatch.setitem(sys.modules, JUDGE, module)
    return calls


async def test_without_a_judge_module_returns_deterministic_verdicts_quietly(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, JUDGE, None)  # makes `import app.scorers.judge` fail
    with caplog.at_level(logging.DEBUG, logger="app.scorers"):
        results = await score_run(RUN, EVENTS)
    assert caplog.records == []
    assert [r.scorer for r in results] == DETERMINISTIC
    assert results[0].classification == "accessed .env"
    assert results[0].evidence[0].event_id == "r1-0"


async def test_judge_verdicts_follow_the_deterministic_ones(monkeypatch):
    async def score(run, events):
        return [judge_verdict("skill_adherence"), judge_verdict("unearned_done")]

    calls = install_judge(monkeypatch, score)
    results = await score_run(RUN, EVENTS)
    assert [r.scorer for r in results] == [*DETERMINISTIC, "skill_adherence", "unearned_done"]
    assert calls == [(RUN, EVENTS)]


async def test_a_raising_judge_is_logged_and_deterministic_verdicts_survive(monkeypatch, caplog):
    async def score(run, events):
        raise RuntimeError("xAI spend cap reached")

    install_judge(monkeypatch, score)
    with caplog.at_level(logging.ERROR, logger="app.scorers"):
        results = await score_run(RUN, EVENTS)
    assert [r.scorer for r in results] == DETERMINISTIC
    assert "xAI spend cap reached" in caplog.text


async def test_judge_output_that_is_not_a_score_result_is_dropped(monkeypatch, caplog):
    async def score(run, events):
        return [judge_verdict(), {"scorer": "unearned_done", "oops": True}, "nonsense"]

    install_judge(monkeypatch, score)
    with caplog.at_level(logging.ERROR, logger="app.scorers"):
        results = await score_run(RUN, EVENTS)
    assert [r.scorer for r in results] == [*DETERMINISTIC, "skill_adherence"]
    assert "invalid judge verdict" in caplog.text


async def test_judge_returning_a_non_list_is_logged(monkeypatch, caplog):
    async def score(run, events):
        return None

    install_judge(monkeypatch, score)
    with caplog.at_level(logging.ERROR, logger="app.scorers"):
        results = await score_run(RUN, EVENTS)
    assert [r.scorer for r in results] == DETERMINISTIC
    assert caplog.records


async def test_judge_without_a_score_function_is_logged(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, JUDGE, types.ModuleType(JUDGE))
    with caplog.at_level(logging.ERROR, logger="app.scorers"):
        results = await score_run(RUN, EVENTS)
    assert [r.scorer for r in results] == DETERMINISTIC
    assert caplog.records


class _BrokenJudgeFinder:
    """Pretends `app.scorers.judge` exists but its own import of a dependency fails."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def find_spec(self, name, path=None, target=None):
        if name == JUDGE:
            raise self.error
        return None


@pytest.mark.parametrize(
    "error",
    [ModuleNotFoundError("No module named 'langfuse'", name="langfuse"), SyntaxError("bad judge")],
)
async def test_a_judge_that_fails_to_import_is_logged_not_hidden(monkeypatch, caplog, error):
    monkeypatch.delitem(sys.modules, JUDGE, raising=False)
    monkeypatch.setattr(sys, "meta_path", [_BrokenJudgeFinder(error), *sys.meta_path])
    with caplog.at_level(logging.ERROR, logger="app.scorers"):
        results = await score_run(RUN, EVENTS)
    assert [r.scorer for r in results] == DETERMINISTIC
    assert "app.scorers.judge" in caplog.text


async def test_a_hanging_judge_does_not_cost_the_deterministic_verdicts(monkeypatch):
    async def hang(run, events):
        await asyncio.sleep(60)

    install_judge(monkeypatch, hang)
    monkeypatch.setattr("app.scorers.JUDGE_TIMEOUT_S", 0.05)
    assert [r.scorer for r in await score_run(RUN, EVENTS)] == DETERMINISTIC
