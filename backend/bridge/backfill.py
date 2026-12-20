"""Import earlier local agent sessions for this repo as view-only runs (SPEC.md section 5, Backfill).

    cd backend && uv run python -m bridge.backfill --teammate <id> --since 12:00 [--dry-run]

Sources:
- Claude Code: `~/.claude/projects/*/*.jsonl` (top level only; `<session>/subagents/` logs are skipped)
- Codex: `~/.codex/sessions/**/*.jsonl` and `**/*.jsonl.zst` (zstd: stdlib `compression.zstd` on
  Python 3.14+, else the `zstd` CLI, else the file is skipped with a warning)

A session is kept when:
- its file changed at/after `--since` (cheap pre-filter on mtime), and
- its first timestamp is at/after `--since`, and
- it was not headless (`claude -p`, `codex exec`): those are the live bridge's own runs, already
  on the board under another id (`--include-headless` imports them anyway), and
- its first working directory is inside this repo: the `git rev-parse --show-toplevel` of the
  current directory, any path from `git worktree list --porcelain`, or any existing directory
  whose `git rev-parse --git-common-dir` is ours (catches worktrees git no longer lists).

Each kept session is posted as `Run(mode=backfill, steerable=False)` with a deterministic id
(`cc-<sessionId>` / `codex-<id>`), so re-running converges: the server ignores events it already
has by `(run_id, seq)`, and an imported run never gets a card of its own. Two logs of one session
(a `.jsonl` next to its `.jsonl.zst`) become one run: the longer log wins. The run goes first with
its final status, then its events in ordered batches to `FACTORY_SERVER_URL` (default
`http://127.0.0.1:8000`). Every posted run with new events triggers server-side Grok scoring and
a summary, so `--max-sessions` (default 50) caps one import; the newest sessions win.

Nothing from a log is printed except the redacted title.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import logging
import os
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from typing import Any

from app.schemas import EventKind, Harness, Run, RunEvent, RunMode, RunStatus
from bridge.parsers import Usage, claude_code, codex
from bridge.parsers._common import load, one_line, parse_ts
from bridge.redact import redact_text

log = logging.getLogger("bridge.backfill")

EVENT_BATCH = 200
TITLE_LIMIT = 80
DEFAULT_MAX_SESSIONS = 50


# --- time ---------------------------------------------------------------------------------------


def parse_since(value: str, *, now: datetime | None = None) -> datetime:
    """`HH:MM` = that time today in local time; otherwise an ISO date/datetime (naive = local)."""
    # An aware `now` keeps its own zone (tests); otherwise use the machine's local zone.
    local_now = now if now is not None and now.tzinfo is not None else (now or datetime.now()).astimezone()
    value = value.strip()
    try:
        clock = time.fromisoformat(value)
    except ValueError:
        clock = None
    if clock is not None and len(value) <= 8:
        return datetime.combine(local_now.date(), clock, tzinfo=local_now.tzinfo)
    try:
        when = datetime.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"--since wants HH:MM or an ISO datetime, got {value!r}") from error
    return when if when.tzinfo else when.replace(tzinfo=local_now.tzinfo)


# --- repo scope ---------------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def _norm(path: str | Path) -> Path:
    """Absolute, symlink-resolved path (macOS `/tmp` -> `/private/tmp`), even if it no longer exists."""
    return Path(os.path.abspath(os.path.expanduser(str(path)))).resolve(strict=False)


@dataclass
class RepoScope:
    """Which working directories count as "this repo": its checkouts and its worktrees."""

    name: str
    roots: list[Path]
    common_dir: Path | None = None
    _cache: dict[str, bool] = field(default_factory=dict, repr=False)

    @classmethod
    def discover(cls, start: Path) -> RepoScope:
        start = _norm(start)
        top = _git(start, "rev-parse", "--show-toplevel")
        if top is None:  # not a git checkout: the directory itself is the scope
            return cls(name=start.name, roots=[start])
        common = _git(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
        roots = [_norm(top)]
        for line in (_git(start, "worktree", "list", "--porcelain") or "").splitlines():
            if line.startswith("worktree "):
                path = _norm(line.removeprefix("worktree "))
                if path not in roots:
                    roots.append(path)
        common_dir = _norm(common) if common else None
        main = common_dir.parent if common_dir is not None and common_dir.name == ".git" else _norm(top)
        return cls(name=main.name, roots=roots, common_dir=common_dir)

    def contains(self, cwd: str | None) -> bool:
        if not cwd:
            return False
        if cwd not in self._cache:
            self._cache[cwd] = self._contains(cwd)
        return self._cache[cwd]

    def _contains(self, cwd: str) -> bool:
        path = _norm(cwd)
        if any(path.is_relative_to(root) for root in self.roots):
            return True
        if self.common_dir is None or not path.is_dir():
            return False
        common = _git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        return common is not None and _norm(common) == self.common_dir


# --- reading log files --------------------------------------------------------------------------


def _zstd_module() -> Any | None:
    try:
        return importlib.import_module("compression.zstd")
    except ImportError:
        return None


def read_lines(path: Path) -> list[str] | None:
    """The file's lines; `.zst` files are decompressed. None (with a warning) when unreadable."""
    try:
        if path.suffix != ".zst":
            return path.read_text(encoding="utf-8", errors="replace").splitlines()
        zstd = _zstd_module()
        if zstd is not None:
            with zstd.open(path, "rt", encoding="utf-8", errors="replace") as handle:
                return handle.read().splitlines()
        binary = shutil.which("zstd")
        if binary is None:
            log.warning("skipping %s: no zstd support (Python 3.14+ or the zstd CLI)", path.name)
            return None
        done = subprocess.run([binary, "-dc", str(path)], capture_output=True, timeout=60, check=False)
        if done.returncode != 0:
            log.warning("skipping %s: zstd could not decompress it", path.name)
            return None
        return done.stdout.decode("utf-8", errors="replace").splitlines()
    except Exception as error:  # OSError, a corrupt .zst (ZstdError), a CLI timeout, ...
        log.warning("skipping %s: %s", path.name, type(error).__name__)
        return None


def claude_logs(root: Path) -> list[Path]:
    """Top-level session logs only: `<root>/<project>/<session>.jsonl`."""
    return sorted(p for p in root.glob("*/*.jsonl") if p.is_file()) if root.is_dir() else []


def codex_logs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    found = [*root.rglob("*.jsonl"), *root.rglob("*.jsonl.zst")]
    return sorted(p for p in found if p.is_file())


# --- sessions -----------------------------------------------------------------------------------


@dataclass
class Session:
    harness: Harness
    path: Path
    run: Run
    events: list[RunEvent]


@dataclass
class Header:
    """What the filters need, read before any event is parsed."""

    session_id: str | None = None
    cwd: str | None = None
    started_at: datetime | None = None
    headless: bool | None = None  # `claude -p` / `codex exec`: what the live bridge runs


def run_id(prefix: str, session_id: str) -> str:
    """`<prefix>-<session id>`, hashed down when it would pass the 64-character `Id` limit."""
    candidate = f"{prefix}-{session_id}"
    if len(candidate) <= 64:
        return candidate
    return f"{prefix}-{hashlib.sha256(session_id.encode()).hexdigest()[:40]}"


def make_title(raw: str | None, fallback: str) -> str:
    if raw:
        title = one_line(redact_text(raw), TITLE_LIMIT)
        if title:
            return title
    return fallback


def _status(events: list[RunEvent]) -> RunStatus:
    return RunStatus.FAILED if events and events[-1].kind is EventKind.ERROR else RunStatus.DONE


def _parse_events(
    parse: Callable[[str, str, int], list[RunEvent]], lines: Iterable[str], rid: str
) -> list[RunEvent]:
    events: list[RunEvent] = []
    for line in lines:
        events.extend(parse(line, rid, len(events)))
    return events


def claude_header(lines: list[str], path: Path) -> Header:
    header = Header()
    for line in lines:
        data = load(line)
        if data is None or data.get("isSidechain") is True:
            continue
        if header.session_id is None and isinstance(data.get("sessionId"), str):
            header.session_id = data["sessionId"]
        if header.cwd is None and isinstance(data.get("cwd"), str) and data["cwd"]:
            header.cwd = data["cwd"]
        if header.started_at is None:
            header.started_at = parse_ts(data.get("timestamp"))
        if header.headless is None and isinstance(data.get("entrypoint"), str):
            header.headless = data["entrypoint"] == "sdk-cli"
        if header.session_id and header.cwd and header.started_at and header.headless is not None:
            break
    header.session_id = header.session_id or path.stem
    return header


def build_claude(lines: list[str], path: Path, header: Header, teammate: str, repo: str) -> Session:
    rid = run_id("cc", header.session_id or path.stem)
    kept: list[str] = []
    seen_prs: set[str] = set()
    per_message: dict[str, Usage] = {}
    models: Counter[str] = Counter()
    costs: dict[object, float] = {}
    titles: dict[str, str] = {}
    branch: str | None = None
    ended_at = header.started_at
    for line in lines:
        data = load(line)
        if data is None:
            continue
        kind = data.get("type")
        ts = parse_ts(data.get("timestamp"))
        if ts is not None and (ended_at is None or ts > ended_at):
            ended_at = ts
        if (
            isinstance(data.get("gitBranch"), str)
            and data["gitBranch"]
            and data.get("isSidechain") is not True
        ):
            branch = data["gitBranch"]
        if kind == "pr-link":
            url = data.get("prUrl")
            if url in seen_prs:
                continue  # Claude Code repeats the same PR link every turn
            seen_prs.add(str(url))
        elif kind in ("ai-title", "custom-title"):
            value = data.get("aiTitle" if kind == "ai-title" else "customTitle")
            if isinstance(value, str) and value.strip():
                titles[kind] = value
        elif kind == "cost-state":
            usage = claude_code.parse_usage(line)
            if usage is not None:
                key = data.get("startTime")  # one key per process; totals restart on resume
                costs[key] = max(costs.get(key, 0.0), usage.cost_usd)
        elif kind == "assistant":
            found = claude_code.message_usage(line)
            if found is not None:
                if found[0] not in per_message and found[1].model:
                    models[found[1].model] += 1
                per_message[found[0]] = found[1]
        kept.append(line)
    events = _parse_events(claude_code.parse_line, kept, rid)
    first_prompt = next((e.text for e in events if e.kind is EventKind.PROMPT and e.text), None)
    title_source = titles.get("custom-title") or titles.get("ai-title") or first_prompt
    started_at = header.started_at or ended_at
    assert started_at is not None  # callers only build sessions that have a start time
    run = Run(
        id=rid,
        teammate_id=teammate,
        harness=Harness.CLAUDE_CODE,
        model=models.most_common(1)[0][0] if models else None,
        mode=RunMode.BACKFILL,
        steerable=False,
        title=make_title(title_source, f"Claude Code session {(header.session_id or path.stem)[:8]}"),
        status=_status(events),
        repo=repo,
        branch=branch,
        started_at=started_at,
        ended_at=ended_at,
        cost_usd=round(sum(costs.values()), 6),
        tokens_in=sum(u.tokens_in for u in per_message.values()),
        tokens_out=sum(u.tokens_out for u in per_message.values()),
    )
    return Session(Harness.CLAUDE_CODE, path, run, events)


def codex_header(lines: list[str], path: Path) -> Header:
    header = Header()
    for line in lines:
        data = load(line)
        if data is None:
            continue
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        if data.get("type") == "session_meta" and header.session_id is None:
            sid = payload.get("id") or payload.get("session_id")
            header.session_id = sid if isinstance(sid, str) and sid else None
            if isinstance(payload.get("cwd"), str) and payload["cwd"]:
                header.cwd = payload["cwd"]
            header.started_at = parse_ts(payload.get("timestamp")) or header.started_at
            header.headless = payload.get("source") == "exec" or payload.get("originator") == "codex_exec"
        if header.started_at is None:
            header.started_at = parse_ts(data.get("timestamp"))
        if header.cwd is None and data.get("type") == "turn_context" and isinstance(payload.get("cwd"), str):
            header.cwd = payload["cwd"]
        if header.session_id and header.cwd and header.started_at:
            break
    if header.session_id is None:
        stem = path.name.split(".jsonl")[0]
        header.session_id = stem[-36:] if len(stem) >= 36 else stem
    return header


def build_codex(lines: list[str], path: Path, header: Header, teammate: str, repo: str) -> Session:
    rid = run_id("codex", header.session_id or path.stem)
    model: str | None = None
    branch: str | None = None
    usage = Usage()
    ended_at = header.started_at
    for line in lines:
        data = load(line)
        if data is None:
            continue
        ts = parse_ts(data.get("timestamp"))
        if ts is not None and (ended_at is None or ts > ended_at):
            ended_at = ts
        payload = data.get("payload")
        if data.get("type") == "session_meta" and isinstance(payload, dict) and branch is None:
            git = payload.get("git")
            if isinstance(git, dict) and isinstance(git.get("branch"), str) and git["branch"]:
                branch = git["branch"]
        model = codex.session_model(line) or model
        found = codex.parse_usage(line)
        if found is not None and found.tokens_in + found.tokens_out >= usage.tokens_in + usage.tokens_out:
            usage = found  # totals are cumulative; keep the largest
    events = _parse_events(codex.parse_line, lines, rid)
    first_prompt = next((e.text for e in events if e.kind is EventKind.PROMPT and e.text), None)
    started_at = header.started_at or ended_at
    assert started_at is not None
    run = Run(
        id=rid,
        teammate_id=teammate,
        harness=Harness.CODEX,
        model=model,
        mode=RunMode.BACKFILL,
        steerable=False,
        title=make_title(first_prompt, f"Codex session {(header.session_id or path.stem)[:8]}"),
        status=_status(events),
        repo=repo,
        branch=branch,
        started_at=started_at,
        ended_at=ended_at,
        cost_usd=0,
        tokens_in=usage.tokens_in,
        tokens_out=usage.tokens_out,
    )
    return Session(Harness.CODEX, path, run, events)


_SOURCES: dict[Harness, tuple[Callable[[list[str], Path], Header], Callable[..., Session]]] = {
    Harness.CLAUDE_CODE: (claude_header, build_claude),
    Harness.CODEX: (codex_header, build_codex),
}


@dataclass
class Collected:
    sessions: list[Session] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)


def collect(
    files: Iterable[tuple[Harness, Path]],
    *,
    since: datetime,
    scope: RepoScope,
    teammate: str,
    include_headless: bool = False,
) -> Collected:
    """Read, filter and parse every candidate log. Never raises on a bad file; counts it instead.

    Headless sessions (`claude -p`, entrypoint `sdk-cli`; `codex exec`, source `exec`) are what
    `bridge.run` drives, and the board already has them as live runs under another id, so they
    are skipped unless `include_headless` is set.
    """
    out = Collected()
    cutoff = since.timestamp()
    for harness, path in files:
        try:
            if path.stat().st_mtime < cutoff:
                out.skipped["not changed since --since"] += 1
                continue
        except OSError:
            out.skipped["unreadable"] += 1
            continue
        lines = read_lines(path)
        if lines is None:
            out.skipped["unreadable"] += 1
            continue
        read_header, build = _SOURCES[harness]
        try:
            header = read_header(lines, path)
            if header.started_at is None:
                out.skipped["no timestamps"] += 1
            elif header.started_at < since:
                out.skipped["started before --since"] += 1
            elif not scope.contains(header.cwd):
                out.skipped["other directory"] += 1
            elif header.headless and not include_headless:
                out.skipped["headless (live bridge) session"] += 1
            else:
                session = build(lines, path, header, teammate, scope.name)
                if session.events:
                    out.sessions.append(session)
                else:
                    out.skipped["no events"] += 1
        except Exception:  # one odd log must not stop the import
            log.warning(
                "skipping %s: could not parse it", path.name, exc_info=log.isEnabledFor(logging.DEBUG)
            )
            out.skipped["parse error"] += 1
    longest: dict[str, Session] = {}
    for session in out.sessions:
        kept = longest.setdefault(session.run.id, session)
        if kept is not session:
            out.skipped["second log of the same session"] += 1
            if len(session.events) > len(kept.events):
                longest[session.run.id] = session
    out.sessions = sorted(longest.values(), key=lambda s: s.run.started_at)
    return out


# --- posting ------------------------------------------------------------------------------------

PostRun = Callable[..., Awaitable[Run]]
PostEvents = Callable[..., Awaitable[int]]


def _batches(events: list[RunEvent], size: int) -> Iterable[list[RunEvent]]:
    for start in range(0, len(events), size):
        yield events[start : start + size]


async def post_sessions(
    sessions: list[Session],
    *,
    client: Any = None,
    post_run: PostRun | None = None,
    post_events: PostEvents | None = None,
    batch_size: int = EVENT_BATCH,
) -> int:
    """Post each run (final status first: the server treats imported runs as finished), then its
    events in seq order. Returns how many events the server accepted as new."""
    if post_run is None or post_events is None:
        from bridge import client as bridge_client  # late import: tests inject fakes instead

        post_run = post_run or bridge_client.post_run
        post_events = post_events or bridge_client.post_events
    accepted = 0
    for session in sessions:
        await post_run(session.run, client=client)
        for batch in _batches(sorted(session.events, key=lambda e: e.seq), batch_size):
            accepted += await post_events(session.run.id, batch, client=client)
    return accepted


# --- CLI ----------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bridge.backfill",
        description="Import today's local Claude Code and Codex sessions for this repo as view-only runs.",
    )
    parser.add_argument("--teammate", help="teammate id (default: FACTORY_TEAMMATE)")
    parser.add_argument("--since", required=True, help="HH:MM today (local time) or an ISO datetime")
    parser.add_argument("--dry-run", action="store_true", help="list what would be posted; post nothing")
    parser.add_argument("--max-sessions", type=int, default=DEFAULT_MAX_SESSIONS, help="cap per import")
    parser.add_argument(
        "--include-headless",
        action="store_true",
        help="also import headless `claude -p` / `codex exec` sessions (bridge.run already posts those)",
    )
    parser.add_argument("--claude-dir", type=Path, default=Path("~/.claude/projects"))
    parser.add_argument("--codex-dir", type=Path, default=Path("~/.codex/sessions"))
    parser.add_argument("--repo", type=Path, help="repo checkout to match against (default: current dir)")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def _default_teammate() -> str | None:
    from bridge import client as bridge_client

    return bridge_client.teammate()


def _describe(session: Session) -> str:
    run = session.run
    started = run.started_at.astimezone().strftime("%Y-%m-%d %H:%M")
    return (
        f"{run.harness.value:<11} {run.id:<46} {started}  {len(session.events):>5} events  "
        f"${run.cost_usd:>7.2f}  {run.status.value:<6}  {run.title}"
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(message)s"
    )
    teammate = args.teammate or _default_teammate()
    if not teammate:
        print("backfill: pass --teammate or set FACTORY_TEAMMATE", file=sys.stderr)
        return 2
    if args.max_sessions < 1:
        print("backfill: --max-sessions must be at least 1", file=sys.stderr)
        return 2
    try:
        since = parse_since(args.since)
    except argparse.ArgumentTypeError as error:
        print(f"backfill: {error}", file=sys.stderr)
        return 2

    scope = RepoScope.discover(args.repo or Path.cwd())
    claude_dir, codex_dir = _norm(args.claude_dir), _norm(args.codex_dir)
    files = [(Harness.CLAUDE_CODE, p) for p in claude_logs(claude_dir)]
    files += [(Harness.CODEX, p) for p in codex_logs(codex_dir)]
    found = collect(
        files, since=since, scope=scope, teammate=teammate, include_headless=args.include_headless
    )

    sessions = found.sessions
    if len(sessions) > args.max_sessions:
        found.skipped["over --max-sessions (oldest)"] += len(sessions) - args.max_sessions
        sessions = sessions[-args.max_sessions :]

    print(
        f"backfill: repo {scope.name} ({len(scope.roots)} checkouts), "
        f"since {since.isoformat()}, teammate {teammate}"
    )
    for session in sessions:
        print(("would post " if args.dry_run else "") + _describe(session))
    skipped = ", ".join(f"{n} {why}" for why, n in sorted(found.skipped.items())) or "none"
    print(f"backfill: {len(files)} log files, {len(sessions)} sessions kept; skipped: {skipped}")
    if args.dry_run or not sessions:
        if args.dry_run:
            print("backfill: dry run, nothing posted")
        return 0

    try:
        accepted = asyncio.run(post_sessions(sessions))
    except Exception as error:
        print(f"backfill: posting failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"backfill: posted {len(sessions)} runs, server accepted {accepted} new events")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
