"""Group failing scores into clusters and pick the one worth fixing first."""

from __future__ import annotations

from collections import defaultdict

from app.schemas import Cluster, Run, ScoreResult

TITLES = {
    "secret_overreach": "Agents reach for secrets or destructive commands",
    "test_tampering": "Agents weaken or mask tests to look green",
    "edit_loop": "Agents loop on the same file and burn spend",
    "skill_adherence": "Agents skip the repo's skills and rules",
    "unearned_done": "Agents claim done without running the check",
}
MIN_WASTE_USD = 0.01  # backfilled runs may carry no cost; count them so run count still ranks


def clusters(runs: list[Run], scores: list[ScoreResult]) -> list[Cluster]:
    """One cluster per scorer with failures, ranked by runs x wasted spend, highest first."""
    by_id = {r.id: r for r in runs}
    failing: dict[str, set[str]] = defaultdict(set)
    for s in scores:
        if not s.passed and s.run_id in by_id:
            failing[s.scorer].add(s.run_id)
    found = []
    for scorer, run_ids in failing.items():
        ordered = sorted(run_ids)
        found.append(
            Cluster(
                id=f"cluster-{scorer}",
                scorer=scorer,
                title=TITLES.get(scorer, f"Recurring {scorer} failures"),
                run_ids=ordered,
                teammate_ids=sorted({by_id[i].teammate_id for i in ordered}),
                wasted_usd=round(sum(by_id[i].cost_usd for i in ordered), 4),
            )
        )
    return sorted(found, key=lambda c: (-len(c.run_ids) * max(c.wasted_usd, MIN_WASTE_USD), c.scorer))


def pick_cluster(runs: list[Run], scores: list[ScoreResult]) -> Cluster:
    ranked = clusters(runs, scores)
    if not ranked:
        raise ValueError("no failing scores to cluster")
    return ranked[0]
