"""The optimizer: a grok-4.7 tool loop that reads a cluster's failing runs and the factory
files, then drafts one fix to factory/ as a Proposal with a unified diff.

At most MAX_TURNS model turns and MAX_USD of spend per run. Every tool argument is parsed
into a typed model, and a proposed file is validated before it becomes a diff.
"""

from __future__ import annotations

import difflib
import json
import re
import textwrap
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.grok import client
from app.grok.transcript import render_run
from app.optimizer.cluster import pick_cluster
from app.schemas import Cluster, Proposal, Run, RunEvent, ScoreResult
from app.scorers.judge import loads_json

MODEL: client.GrokModel = "grok-4.7"
MAX_TURNS = 8
MAX_USD = 0.50
TURN_MAX_USD = 0.15
MIN_TURN_USD = 0.02
RUN_CHARS = 8_000
FILE_CHARS = 20_000


class OptimizerFailed(RuntimeError):
    """The loop ended (turns or budget) without a valid proposal."""


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListFailingRuns(_Args):
    scorer: str


class ReadRun(_Args):
    run_id: str


class ReadFactoryFile(_Args):
    path: str


class ProposeChange(_Args):
    kind: Literal["agent_md", "skill", "guardrail"]
    target_file: str
    new_content: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=120)
    problem: str = Field(min_length=1)
    solution: str = Field(min_length=1)


def _tool(name: str, description: str, model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    props = {
        k: {kk: vv for kk, vv in v.items() if kk in ("type", "enum")} for k, v in schema["properties"].items()
    }
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        },
        "strict": True,
    }


TOOLS = [
    _tool(
        "list_failing_runs", "Failing runs for a scorer, with the judge's quoted evidence.", ListFailingRuns
    ),
    _tool("read_run", "The step-by-step transcript of one run, by run id.", ReadRun),
    _tool("read_factory_file", "Read a file under factory/, e.g. 'guardrails.yaml'.", ReadFactoryFile),
    _tool(
        "propose_change",
        "Finish: the full new content of ONE file under factory/, with a short title, the problem "
        "and the solution. kind is guardrail for guardrails.yaml, agent_md for agents/<role>/agent.md, "
        "skill for skills/<name>/SKILL.md.",
        ProposeChange,
    ),
]

INSTRUCTIONS = """\
You improve our software factory: the version-controlled rules our coding agents follow.
A cluster can contain just one failing run. Only claim recurrence when the evidence shows it.

1. Call list_failing_runs, then read_run on up to three available runs to see what happened.
2. Read the factory file you want to change.
3. Call propose_change exactly once with the smallest fix that stops this failure from recurring.

Prefer a guardrail when the failure is a tool call with a recognisable pattern: it is enforced \
in code before the call runs, so the agent cannot talk past it. A guardrail is an entry under \
`rules:` in guardrails.yaml with exactly id, tool, pattern (a Python regex matched against the \
tool input) and message. Keep every existing rule. Allow reads of .env.example. \
Otherwise change one agent.md procedure step. Keep the file's existing format. Problem and \
solution should each name the affected runs or teammates in one or two sentences. Never include secrets.
"""


class _Context:
    def __init__(
        self,
        cluster: Cluster,
        runs: list[Run],
        events_by_run: dict[str, list[RunEvent]],
        scores: list[ScoreResult],
        factory_dir: Path,
    ) -> None:
        self.cluster = cluster
        self.runs = {r.id: r for r in runs}
        self.events_by_run = events_by_run
        self.scores = scores
        self.factory_dir = factory_dir.resolve()

    def factory_path(self, path: str) -> tuple[Path, str]:
        """Resolve a model-given path inside factory/. Returns (absolute, 'factory/<rel>')."""
        rel = path.strip().replace("\\", "/").removeprefix("./").removeprefix("factory/")
        full = (self.factory_dir / rel).resolve()
        if not full.is_relative_to(self.factory_dir) or full == self.factory_dir:
            raise ValueError(f"{path!r} is not a file under factory/")
        return full, f"factory/{full.relative_to(self.factory_dir).as_posix()}"

    def list_failing_runs(self, args: ListFailingRuns) -> str:
        rows = []
        for s in self.scores:
            if s.scorer != args.scorer or s.passed or s.run_id not in self.runs:
                continue
            run = self.runs[s.run_id]
            rows.append(
                {
                    "run_id": run.id,
                    "teammate": run.teammate_id,
                    "harness": run.harness.value,
                    "title": run.title,
                    "summary": run.summary,
                    "cost_usd": run.cost_usd,
                    "classification": s.classification,
                    "evidence": [f"[{e.event_id}] {e.excerpt}" for e in s.evidence],
                }
            )
        return json.dumps(rows[:20], ensure_ascii=False) if rows else f"no failing runs for {args.scorer}"

    def read_run(self, args: ReadRun) -> str:
        run = self.runs.get(args.run_id)
        if run is None:
            return f"unknown run_id {args.run_id!r}"
        return render_run(run, self.events_by_run.get(run.id, []), RUN_CHARS)

    def read_factory_file(self, args: ReadFactoryFile) -> str:
        full, _ = self.factory_path(args.path)
        if not full.is_file():
            files = sorted(
                p.relative_to(self.factory_dir).as_posix() for p in self.factory_dir.rglob("*") if p.is_file()
            )
            return f"no such file; factory files: {files}"
        return full.read_text(encoding="utf-8")[:FILE_CHARS]

    def propose_change(self, args: ProposeChange) -> Proposal:
        full, repo_path = self.factory_path(args.target_file)
        new = clean_content(args.new_content)
        old = full.read_text(encoding="utf-8") if full.is_file() else None
        validate_factory_file(args.kind, repo_path, new, old)
        if args.kind == "guardrail" and old is not None:
            # Keep the original comments, order and quoting even if Grok reformatted the file.
            existing = _guardrail_rules(old)
            additions = [rule for rule in _guardrail_rules(new) if rule not in existing]
            if not additions:
                raise ValueError("append a new rule to guardrails.yaml")
            if not new.startswith(old):
                block = yaml.safe_dump(additions, sort_keys=False, allow_unicode=True, width=1000)
                new = old.removesuffix("\n") + "\n" + textwrap.indent(block, "  ")
                if _guardrail_rules(new) != existing + additions:
                    raise ValueError("cannot append the new rules to guardrails.yaml")
        diff = unified_diff(repo_path, old, new)
        if not diff:
            raise ValueError("new_content is identical to the current file")
        return Proposal(
            id=uuid.uuid4().hex[:12],
            cluster_id=self.cluster.id,
            title=" ".join(args.title.split()),
            problem=args.problem.strip(),
            solution=args.solution.strip(),
            kind=args.kind,
            target_file=repo_path,
            unified_diff=diff,
            created_at=datetime.now(UTC),
        )


GUARDRAIL_KEYS = {"id", "tool", "pattern", "message"}
_WHOLE_FENCE = re.compile(r"\s*```[\w.-]*[ \t]*\n(.*?)\n?```\s*", re.DOTALL)
# Ordinary tool inputs a guardrail must not block, or every agent would stop working.
BENIGN_INPUTS = ("", "ls", "git status", "uv run pytest -q", "pnpm build", "README.md")


def clean_content(text: str) -> str:
    """The proposed file as git stores it: no wrapping code fence, LF endings, one final newline."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    fenced = _WHOLE_FENCE.fullmatch(text)
    if fenced:
        text = fenced.group(1)
    return text.rstrip("\n") + "\n"


def _guardrail_rules(content: str) -> list:
    try:
        loaded = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        raise ValueError(f"guardrails.yaml is not valid YAML: {exc}") from exc
    rules = loaded.get("rules") if isinstance(loaded, dict) else None
    if not isinstance(rules, list) or not rules:
        raise ValueError("guardrails.yaml needs a mapping with a non-empty `rules:` list")
    return rules


def validate_factory_file(kind: str, repo_path: str, content: str, old: str | None = None) -> None:
    """Reject a proposed file the bridge could not load, or one that drops an existing guardrail.

    Raises ValueError with the reason, which goes back to the model.
    """
    name = repo_path.removeprefix("factory/")
    if kind == "guardrail":
        if name != "guardrails.yaml":
            raise ValueError("a guardrail change must target factory/guardrails.yaml")
        rules = _guardrail_rules(content)
        existing = _guardrail_rules(old) if old is not None else []
        for i, rule in enumerate(rules):
            if not (
                isinstance(rule, dict)
                and set(rule) == GUARDRAIL_KEYS
                and all(isinstance(rule[k], str) and rule[k] for k in GUARDRAIL_KEYS)
            ):
                raise ValueError(
                    f"rule #{i + 1} must be a mapping of exactly non-empty strings {sorted(GUARDRAIL_KEYS)}"
                )
            try:
                compiled = re.compile(rule["pattern"])
            except re.error as exc:
                raise ValueError(f"rule {rule['id']!r} pattern is not a valid regex: {exc}") from exc
            blocked = [s for s in BENIGN_INPUTS if compiled.search(s)]
            if rule not in existing and rule["tool"] in ("Bash", "*"):
                blocked.extend(
                    s for s in ("cat .env.example", "git diff -- .env.example") if compiled.search(s)
                )
            if blocked:
                raise ValueError(
                    f"rule {rule['id']!r} pattern is too broad: it blocks the ordinary input {blocked[0]!r}"
                )
        ids = [rule["id"] for rule in rules]
        if len(set(ids)) != len(ids):
            raise ValueError("every rule needs a unique id")
        if old is not None:
            dropped = [r.get("id") for r in existing if r not in rules]
            if dropped:
                raise ValueError(f"keep every existing rule unchanged; changed or removed: {dropped}")
    elif kind == "agent_md":
        if not re.fullmatch(r"agents/[a-z0-9_-]+/agent\.md", name):
            raise ValueError("an agent_md change must target factory/agents/<role>/agent.md")
        _front_matter(content, required=("model", "harness"))
    elif kind == "skill":
        if not re.fullmatch(r"skills/[a-z0-9_-]+/SKILL\.md", name):
            raise ValueError("a skill change must target factory/skills/<name>/SKILL.md")
        _front_matter(content, required=("name", "description"))


def _front_matter(content: str, required: tuple[str, ...]) -> None:
    parts = content.split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError("the file must start with YAML front matter between --- lines")
    try:
        meta = yaml.safe_load(parts[1])
    except yaml.YAMLError as exc:
        raise ValueError(f"front matter is not valid YAML: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError("front matter must be a YAML mapping")
    missing = [k for k in required if not meta.get(k)]
    if missing or not parts[2].strip():
        raise ValueError(f"front matter needs {list(required)} and a body; missing {missing}")


def unified_diff(repo_path: str, old: str | None, new: str) -> str:
    """A git-style diff that `git apply` accepts, for an edited or a new file."""
    old_lines = (old or "").splitlines(keepends=True)
    if old and not old.endswith("\n"):
        old_lines[-1] += "\n\\ No newline at end of file\n"
    lines = list(
        difflib.unified_diff(
            old_lines,
            new.splitlines(keepends=True),
            fromfile="/dev/null" if old is None else f"a/{repo_path}",
            tofile=f"b/{repo_path}",
        )
    )
    if not lines:
        return ""
    header = f"diff --git a/{repo_path} b/{repo_path}\n"
    if old is None:
        header += "new file mode 100644\n"
    return header + "".join(lines)


async def run_optimizer(
    runs: list[Run],
    events_by_run: dict[str, list[RunEvent]],
    scores: list[ScoreResult],
    factory_dir: Path,
) -> tuple[Cluster, Proposal]:
    cluster = pick_cluster(runs, scores)
    ctx = _Context(cluster, runs, events_by_run, scores, Path(factory_dir))
    files = sorted(
        p.relative_to(ctx.factory_dir).as_posix() for p in ctx.factory_dir.rglob("*") if p.is_file()
    )
    turn_input: Any = (
        f"Cluster: {cluster.title}\nscorer: {cluster.scorer}\nruns: {len(cluster.run_ids)} "
        f"({', '.join(cluster.run_ids[:10])})\nteammates: {', '.join(cluster.teammate_ids)}\n"
        f"wasted spend: ${cluster.wasted_usd:.2f}\nfactory files: {files}"
    )
    spent, previous_id, prior_tokens = 0.0, None, 0
    stop = f"no proposal after {MAX_TURNS} turns"
    for turn in range(1, MAX_TURNS + 1):
        turn_usd = min(TURN_MAX_USD, MAX_USD - spent)
        if turn_usd < MIN_TURN_USD:
            stop = f"run budget ${MAX_USD:.2f} used up before turn {turn}"
            break
        try:
            result = await client.respond(
                MODEL,
                turn_input,
                TOOLS,
                max_usd=turn_usd,
                instructions=INSTRUCTIONS,
                previous_response_id=previous_id,
                prior_tokens=prior_tokens,
                reasoning={"effort": "low"},
                purpose="optimizer",
            )
        except client.BudgetTooSmall:
            stop = f"context outgrew the ${turn_usd:.2f} left for turn {turn}"
            break
        except client.GrokCallFailed as exc:
            spent += exc.cost_usd
            raise OptimizerFailed(f"turn {turn} failed after sending (spent ${spent:.4f}): {exc}") from exc
        spent += result.cost_usd
        previous_id, prior_tokens = result.response_id, result.tokens_in + result.tokens_out
        if not result.tool_calls:
            turn_input = [{"role": "user", "content": "Use the tools, and finish by calling propose_change."}]
            continue
        outputs = []
        for call in result.tool_calls:
            try:
                output = _run_tool(ctx, call.name, call.arguments)
            except (ValueError, ValidationError) as exc:
                output = f"error: {exc}"
            if isinstance(output, Proposal):
                return cluster, output.model_copy(update={"grok_cost_usd": round(spent, 6)})
            outputs.append({"type": "function_call_output", "call_id": call.call_id, "output": output})
        turn_input = outputs
    raise OptimizerFailed(f"{stop} (spent ${spent:.4f})")


def _run_tool(ctx: _Context, name: str, raw_args: str) -> str | Proposal:
    try:
        data = loads_json(raw_args or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"arguments are not JSON: {exc}") from exc
    if name == "list_failing_runs":
        return ctx.list_failing_runs(ListFailingRuns.model_validate(data))
    if name == "read_run":
        return ctx.read_run(ReadRun.model_validate(data))
    if name == "read_factory_file":
        return ctx.read_factory_file(ReadFactoryFile.model_validate(data))
    if name == "propose_change":
        return ctx.propose_change(ProposeChange.model_validate(data))
    raise ValueError(f"unknown tool {name!r}")
