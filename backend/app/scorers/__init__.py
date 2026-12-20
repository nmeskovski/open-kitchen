"""Scorers: deterministic checks and Grok judges over one run (SPEC.md section 5, Scorers).

The server awaits `score_run` (with its own timeout) when a run reaches `done` and for every
backfilled run. Deterministic verdicts never depend on the judge: if `app.scorers.judge` is
missing, fails to import or raises, the error is logged and the deterministic verdicts return.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from types import ModuleType

from pydantic import ValidationError

from app.schemas import Run, RunEvent, ScoreResult
from app.scorers import deterministic

__all__ = ["score_run"]

JUDGE_MODULE = "app.scorers.judge"
JUDGE_TIMEOUT_S = 90  # below the server's own limit, which would drop the deterministic verdicts too

logger = logging.getLogger(__name__)


async def score_run(run: Run, events: list[RunEvent]) -> list[ScoreResult]:
    """All verdicts for one run: secret_overreach, test_tampering, edit_loop, then the judges'."""
    results = deterministic.score(run, events)
    judge = _load_judge()
    if judge is None:
        return results
    try:
        verdicts = await asyncio.wait_for(judge.score(run, events), JUDGE_TIMEOUT_S)
    except Exception:
        logger.exception("judge.score failed for run %s; keeping deterministic verdicts", run.id)
        return results
    return results + _parse_verdicts(run, verdicts)


def _load_judge() -> ModuleType | None:
    """The judge module, or None when it isn't there yet (quietly) or can't be imported (logged)."""
    try:
        return importlib.import_module(JUDGE_MODULE)
    except ModuleNotFoundError as error:
        if error.name == JUDGE_MODULE:
            return None
        logger.exception("%s failed to import; running deterministic scorers only", JUDGE_MODULE)
    except Exception:
        logger.exception("%s failed to import; running deterministic scorers only", JUDGE_MODULE)
    return None


def _parse_verdicts(run: Run, verdicts: object) -> list[ScoreResult]:
    """Judge output parsed into `ScoreResult`s at the boundary; anything else is logged and dropped."""
    if not isinstance(verdicts, list):
        logger.error("judge.score for run %s returned %s, not a list", run.id, type(verdicts).__name__)
        return []
    parsed: list[ScoreResult] = []
    for verdict in verdicts:
        try:
            parsed.append(ScoreResult.model_validate(verdict))
        except ValidationError as error:
            logger.error("dropped invalid judge verdict for run %s: %s", run.id, error)
    return parsed
