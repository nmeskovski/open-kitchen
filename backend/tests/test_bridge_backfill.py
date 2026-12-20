"""Backfill tests: real temporary git repos and worktrees, hand-written fictional session logs,
and an httpx.MockTransport server. Nothing here reads the developer's real logs."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import Settings, create_app
from app.routes.jobs import Collaborators
from app.schemas import EventKind, Harness, Proposal, Run, RunEvent, RunMode, RunStatus, Snapshot
from bridge import backfill
from bridge import client as bridge_client
from bridge.backfill import RepoScope, Session, collect, parse_since, post_sessions, read_lines

FIXTURES = Path(__file__).parent / "fixtures" / "bridge"
XAI = "xai-" + "Q7" * 25
BEARER = "tok" + "9Hk2Lm8Qp4Rs7Tv1Wx"
CC_SESSION = "5f0e7a2c-0000-4000-8000-00000000abcd"
CODEX_SESSION = "0199a213-81c0-7800-8aa1-0000000000cd"
SINCE = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
END = datetime(2026, 12, 18, 12, 45, tzinfo=UTC)


def fixture_text(name: str, *, cwd: str, session: str, t0: str = "2026-12-18T12:30:00.000Z") -> str:
    text = (FIXTURES / name).read_text()
    for key, value in {
        "__XAI_KEY__": XAI,
        "__BEARER__": BEARER,
        "__CWD__": cwd,
        "__SESSION__": session,
        "__T0__": t0,
    }.items():
        text = text.replace(key, value)
    return text


def _touch(path: Path, when: datetime) -> Path:
    os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def write_claude(
    root: Path,
    cwd: Path | str,
    session: str = CC_SESSION,
    *,
    extra: list[dict[str, object]] | None = None,
    t0: str = "2026-12-18T12:30:00.000Z",
    mtime: datetime = END,
) -> Path:
    project = root / ("-" + str(cwd).strip("/").replace("/", "-"))
    project.mkdir(parents=True, exist_ok=True)
    text = fixture_text("claude_log.jsonl", cwd=str(cwd), session=session, t0=t0)
    text += "".join(json.dumps(line) + "\n" for line in extra or [])
    path = project / f"{session}.jsonl"
    path.write_text(text)
    return _touch(path, mtime)


def write_codex(
    root: Path,
    cwd: Path | str,
    session: str = CODEX_SESSION,
    *,
    compress: bool = False,
    headless: bool = False,
) -> Path:
    day = root / "2026" / "12" / "18"
    day.mkdir(parents=True, exist_ok=True)
    text = fixture_text("codex_rollout.jsonl", cwd=str(cwd), session=session)
    if headless:  # what `codex exec` (and so the live bridge) writes
        text = text.replace('"originator":"codex-tui"', '"originator":"codex_exec"')
        text = text.replace('"source":"cli"', '"source":"exec"')
    data = text.encode()
    name = f"rollout-2026-12-18T12-30-00-{session}.jsonl"
    if compress:
        zstd = pytest.importorskip("compression.zstd")
        path = day / (name + ".zst")
        path.write_bytes(zstd.compress(data))
    else:
        path = day / name
        path.write_bytes(data)
    return _touch(path, END)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repos(tmp_path: Path) -> dict[str, Path]:
    """A main checkout with a subdir, a linked worktree, and an unrelated repo."""
    main = tmp_path / "demo-repo"
    (main / "backend").mkdir(parents=True)
    git(main, "init", "-q", "-b", "main")
    git(main, "commit", "-q", "--allow-empty", "-m", "init")
    git(main, "worktree", "add", "-q", str(tmp_path / "demo-wt"), "-b", "feat/wt")
    other = tmp_path / "other-repo"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    return {
        "main": main,
        "sub": main / "backend",
        "wt": tmp_path / "demo-wt",
        "other": other,
        "tmp": tmp_path,
    }


def kept_ids(found: backfill.Collected) -> list[str]:
    return [s.run.id for s in found.sessions]


# --- --since ----------------------------------------------------------------------------------


def test_parse_since_clock_time_is_today_local() -> None:
    cet = timezone(timedelta(hours=1))
    now = datetime(2026, 12, 18, 15, 30, tzinfo=cet)
    assert parse_since("12:00", now=now) == datetime(2026, 12, 18, 12, 0, tzinfo=cet)
    assert parse_since("09:05", now=now) == datetime(2026, 12, 18, 9, 5, tzinfo=cet)


def test_parse_since_iso() -> None:
    cet = timezone(timedelta(hours=1))
    now = datetime(2026, 12, 18, 15, 30, tzinfo=cet)
    assert parse_since("2026-12-18T11:00:00Z", now=now) == datetime(2026, 12, 18, 11, 0, tzinfo=UTC)
    assert parse_since("2026-12-18T11:00:00+00:00", now=now) == datetime(2026, 12, 18, 11, 0, tzinfo=UTC)
    assert parse_since("2026-12-17T08:00", now=now) == datetime(2026, 12, 17, 8, 0, tzinfo=cet)
    assert parse_since("2026-12-01", now=now) == datetime(2026, 12, 1, tzinfo=cet)
    with pytest.raises(argparse.ArgumentTypeError):
        parse_since("noon", now=now)


# --- repo scope -------------------------------------------------------------------------------


def test_repo_scope_finds_checkout_and_worktrees(repos: dict[str, Path]) -> None:
    scope = RepoScope.discover(repos["sub"])
    assert scope.name == "demo-repo"
    assert repos["main"].resolve() in scope.roots
    assert repos["wt"].resolve() in scope.roots
    assert scope.contains(str(repos["main"]))
    assert scope.contains(str(repos["sub"]))
    assert scope.contains(str(repos["wt"]))
    assert scope.contains(str(repos["main"] / "gone" / "deeper"))  # deleted subdir: still inside
    assert not scope.contains(str(repos["other"]))
    assert not scope.contains(str(repos["tmp"]))
    assert not scope.contains("/definitely/not/here")
    assert not scope.contains(None)
    assert not scope.contains("")


def test_repo_scope_from_inside_a_worktree_names_the_main_repo(repos: dict[str, Path]) -> None:
    scope = RepoScope.discover(repos["wt"])
    assert scope.name == "demo-repo"
    assert scope.contains(str(repos["sub"]))


def test_repo_scope_matches_unlisted_worktrees_by_common_dir(repos: dict[str, Path]) -> None:
    discovered = RepoScope.discover(repos["main"])
    narrow = RepoScope(name="demo-repo", roots=[repos["main"].resolve()], common_dir=discovered.common_dir)
    assert narrow.contains(str(repos["wt"]))
    assert not narrow.contains(str(repos["other"]))


def test_repo_scope_outside_git_is_the_directory(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    scope = RepoScope.discover(plain)
    assert scope.roots == [plain.resolve()]
    assert scope.contains(str(plain / "x"))
    assert not scope.contains(str(tmp_path))


# --- collecting sessions ----------------------------------------------------------------------


def files_in(claude: Path | None = None, codex: Path | None = None) -> list[tuple[Harness, Path]]:
    files = [(Harness.CLAUDE_CODE, p) for p in backfill.claude_logs(claude)] if claude else []
    return files + ([(Harness.CODEX, p) for p in backfill.codex_logs(codex)] if codex else [])


def test_cwd_filter_keeps_repo_and_worktree_sessions(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    write_claude(claude, repos["sub"], "11111111-0000-4000-8000-000000000001")
    write_claude(claude, repos["wt"], "22222222-0000-4000-8000-000000000002")
    write_claude(claude, repos["other"], "33333333-0000-4000-8000-000000000003")
    write_claude(claude, "/nowhere/at/all", "44444444-0000-4000-8000-000000000004")
    found = collect(files_in(claude), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="dime")
    assert sorted(kept_ids(found)) == [
        "cc-11111111-0000-4000-8000-000000000001",
        "cc-22222222-0000-4000-8000-000000000002",
    ]
    assert found.skipped == {"other directory": 2}


def test_headless_sessions_are_left_to_the_live_bridge(repos: dict[str, Path], tmp_path: Path) -> None:
    claude, codex_dir = tmp_path / "claude", tmp_path / "codex"
    write_claude(claude, repos["main"], "11111111-0000-4000-8000-000000000001")
    write_claude(
        claude,
        repos["main"],
        "22222222-0000-4000-8000-000000000002",
        extra=[{"type": "system", "subtype": "turn_duration", "entrypoint": "sdk-cli"}],
    )
    write_codex(codex_dir, repos["main"], headless=True)
    scope = RepoScope.discover(repos["main"])

    found = collect(files_in(claude, codex_dir), since=SINCE, scope=scope, teammate="dime")
    assert kept_ids(found) == ["cc-11111111-0000-4000-8000-000000000001"]
    assert found.skipped == {"headless (live bridge) session": 2}

    everything = collect(
        files_in(claude, codex_dir), since=SINCE, scope=scope, teammate="dime", include_headless=True
    )
    assert len(everything.sessions) == 3


def test_subagent_logs_are_not_sessions(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    main_log = write_claude(claude, repos["main"])
    subagents = main_log.parent / CC_SESSION / "subagents"
    subagents.mkdir(parents=True)
    shutil.copy(main_log, subagents / "agent-abc.jsonl")
    assert backfill.claude_logs(claude) == [main_log]


def test_since_filter_uses_first_timestamp_and_mtime(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    write_claude(claude, repos["main"], "11111111-0000-4000-8000-000000000001")
    write_claude(
        claude, repos["main"], "22222222-0000-4000-8000-000000000002", mtime=SINCE - timedelta(hours=1)
    )
    scope = RepoScope.discover(repos["main"])

    found = collect(files_in(claude), since=SINCE, scope=scope, teammate="dime")
    assert kept_ids(found) == ["cc-11111111-0000-4000-8000-000000000001"]
    assert found.skipped == {"not changed since --since": 1}

    later = collect(files_in(claude), since=SINCE + timedelta(minutes=40), scope=scope, teammate="dime")
    assert kept_ids(later) == []
    assert later.skipped == {"not changed since --since": 1, "started before --since": 1}


def test_claude_session_becomes_a_backfill_run(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    write_claude(claude, repos["main"])
    (session,) = collect(
        files_in(claude), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="dime"
    ).sessions
    run = session.run
    assert (
        run.model_dump()
        == Run(
            id=f"cc-{CC_SESSION}",
            teammate_id="dime",
            harness=Harness.CLAUDE_CODE,
            model="claude-opus-5-5",
            mode=RunMode.BACKFILL,
            steerable=False,
            title="Add a health endpoint to the demo app",
            status=RunStatus.DONE,
            repo="demo-repo",
            branch="feat/demo",
            started_at=datetime(2026, 12, 18, 12, 30, tzinfo=UTC),
            ended_at=datetime(2026, 12, 18, 12, 31, tzinfo=UTC),
            cost_usd=0.42,
            tokens_in=1110 + 2005 + 101 + 2,
            tokens_out=20 + 40 + 7 + 9,
        ).model_dump()
    )
    assert [e.seq for e in session.events] == list(range(len(session.events)))
    assert [e.kind for e in session.events].count(EventKind.ARTIFACT) == 1  # repeated pr-link deduped
    assert all(e.run_id == run.id for e in session.events)
    assert XAI not in json.dumps([e.model_dump(mode="json") for e in session.events])


def test_claude_title_precedence_and_failed_status(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    error_line = {
        "type": "assistant",
        "isApiErrorMessage": True,
        "error": "authentication_failed",
        "timestamp": "2026-12-18T12:32:00.000Z",
        "message": {
            "model": "<synthetic>",
            "id": "e",
            "content": [{"type": "text", "text": "API Error: 401"}],
        },
    }
    custom = {"type": "custom-title", "customTitle": "  Renamed by the human  ", "sessionId": CC_SESSION}
    write_claude(claude, repos["main"], extra=[custom, error_line])
    (session,) = collect(
        files_in(claude), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="dime"
    ).sessions
    assert session.run.title == "Renamed by the human"
    assert session.run.status is RunStatus.FAILED
    assert session.run.ended_at == datetime(2026, 12, 18, 12, 32, tzinfo=UTC)


def test_title_falls_back_to_redacted_first_prompt(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    path = write_claude(claude, repos["main"])
    lines = [line for line in path.read_text().splitlines() if '"ai-title"' not in line]
    path.write_text("\n".join(lines) + "\n")
    _touch(path, END)
    (session,) = collect(
        files_in(claude), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="dime"
    ).sessions
    assert session.run.title == "/model opus"  # the first human prompt, slash command included
    assert len(session.run.title) <= 80


def test_codex_session_becomes_a_backfill_run(repos: dict[str, Path], tmp_path: Path) -> None:
    codex_dir = tmp_path / "codex"
    write_codex(codex_dir, repos["wt"])
    (session,) = collect(
        files_in(codex=codex_dir), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="nikola"
    ).sessions
    assert (
        session.run.model_dump()
        == Run(
            id=f"codex-{CODEX_SESSION}",
            teammate_id="nikola",
            harness=Harness.CODEX,
            model="gpt-5.5",
            mode=RunMode.BACKFILL,
            steerable=False,
            title="Fix the failing test in the fictional demo.",
            status=RunStatus.DONE,
            repo="demo-repo",
            branch="feat/codex-demo",
            started_at=datetime(2026, 12, 18, 12, 30, tzinfo=UTC),
            ended_at=datetime(2026, 12, 18, 12, 40, 13, tzinfo=UTC),
            cost_usd=0,
            tokens_in=5000,
            tokens_out=300,
        ).model_dump()
    )
    assert len(session.events) == 8
    assert BEARER not in json.dumps([e.model_dump(mode="json") for e in session.events])


def test_codex_zst_logs_are_read(repos: dict[str, Path], tmp_path: Path) -> None:
    codex_dir = tmp_path / "codex"
    path = write_codex(codex_dir, repos["main"], compress=True)
    assert path.name.endswith(".jsonl.zst")
    (session,) = collect(
        files_in(codex=codex_dir), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="dime"
    ).sessions
    assert session.run.id == f"codex-{CODEX_SESSION}"
    assert len(session.events) == 8


def test_zst_falls_back_to_the_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zstd = pytest.importorskip("compression.zstd")
    if shutil.which("zstd") is None:
        pytest.skip("zstd CLI not installed")
    path = tmp_path / "x.jsonl.zst"
    path.write_bytes(zstd.compress(b'{"a": 1}\n{"b": 2}\n'))
    monkeypatch.setattr(backfill, "_zstd_module", lambda: None)
    assert read_lines(path) == ['{"a": 1}', '{"b": 2}']


def test_zst_without_any_decoder_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "x.jsonl.zst"
    path.write_bytes(b"\x28\xb5\x2f\xfd")
    monkeypatch.setattr(backfill, "_zstd_module", lambda: None)
    monkeypatch.setattr(backfill.shutil, "which", lambda _name: None)
    assert read_lines(path) is None


def test_corrupt_and_empty_logs_are_counted_not_fatal(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude" / "-x"
    claude.mkdir(parents=True)
    (claude / "empty.jsonl").write_text("")
    (claude / "junk.jsonl").write_bytes(b"\xff\xfe not json\n{]\n")
    codex_dir = tmp_path / "codex"
    codex_dir.mkdir()
    (codex_dir / "bad.jsonl.zst").write_bytes(b"not zstd at all")
    found = collect(
        files_in(tmp_path / "claude", codex_dir),
        since=datetime(2000, 1, 1, tzinfo=UTC),
        scope=RepoScope.discover(repos["main"]),
        teammate="dime",
    )
    assert found.sessions == []
    assert sum(found.skipped.values()) == 3


# --- posting ----------------------------------------------------------------------------------


class FakeServer:
    """Validates payloads against the contract and ignores duplicate `(run_id, seq)` like the server."""

    def __init__(self) -> None:
        self.runs: dict[str, Run] = {}
        self.events: dict[str, dict[int, RunEvent]] = {}
        self.calls: list[str] = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle), base_url="http://board")

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == "/api/runs":
            run = Run.model_validate(body)
            self.runs[run.id] = run
            self.calls.append(f"run {run.id}")
            return httpx.Response(200, json=run.model_dump(mode="json"))
        run_id = request.url.path.split("/")[3]
        assert run_id in self.runs, "events must come after their run"
        events = [RunEvent.model_validate(e) for e in body]
        known = self.events.setdefault(run_id, {})
        new = [e for e in events if e.seq not in known]
        known.update({e.seq: e for e in new})
        self.calls.append(f"events {run_id} {len(events)}")
        return httpx.Response(200, json={"accepted": len(new)})

    async def post_run(self, run: Run, *, client: httpx.AsyncClient | None = None) -> Run:
        response = await (client or self.client).post("/api/runs", json=run.model_dump(mode="json"))
        return Run.model_validate(response.json())

    async def post_events(
        self, run_id: str, events: list[RunEvent], *, client: httpx.AsyncClient | None = None
    ) -> int:
        payload = [e.model_dump(mode="json") for e in events]
        response = await (client or self.client).post(f"/api/runs/{run_id}/events", json=payload)
        return int(response.json()["accepted"])


def _session_with(n_events: int, rid: str = "cc-big") -> Session:
    ts = datetime(2026, 12, 18, 12, 30, tzinfo=UTC)
    events = [
        RunEvent(id=f"{rid}-{i}", run_id=rid, seq=i, ts=ts, kind=EventKind.ASSISTANT, text=str(i))
        for i in range(n_events)
    ]
    run = Run(
        id=rid,
        teammate_id="dime",
        harness=Harness.CLAUDE_CODE,
        mode=RunMode.BACKFILL,
        steerable=False,
        title="t",
        status=RunStatus.DONE,
        started_at=ts,
    )
    return Session(Harness.CLAUDE_CODE, Path("x.jsonl"), run, list(reversed(events)))


async def test_post_sessions_sends_run_then_ordered_batches() -> None:
    server = FakeServer()
    accepted = await post_sessions(
        [_session_with(450)], client=server.client, post_run=server.post_run, post_events=server.post_events
    )
    assert accepted == 450
    assert server.calls == ["run cc-big", "events cc-big 200", "events cc-big 200", "events cc-big 50"]
    assert list(server.events["cc-big"]) == list(range(450))


async def test_reposting_is_idempotent(repos: dict[str, Path], tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    write_claude(claude, repos["main"])
    write_codex(tmp_path / "codex", repos["main"])
    scope = RepoScope.discover(repos["main"])
    server = FakeServer()
    first = collect(files_in(claude, tmp_path / "codex"), since=SINCE, scope=scope, teammate="dime")
    n_events = sum(len(s.events) for s in first.sessions)
    assert (
        await post_sessions(
            first.sessions, client=server.client, post_run=server.post_run, post_events=server.post_events
        )
        == n_events
    )
    second = collect(files_in(claude, tmp_path / "codex"), since=SINCE, scope=scope, teammate="dime")
    assert [s.run for s in second.sessions] == [s.run for s in first.sessions]
    assert [s.events for s in second.sessions] == [s.events for s in first.sessions]
    assert (
        await post_sessions(
            second.sessions, client=server.client, post_run=server.post_run, post_events=server.post_events
        )
        == 0
    )
    assert sorted(server.runs) == [f"cc-{CC_SESSION}", f"codex-{CODEX_SESSION}"]


def test_two_logs_of_one_session_become_one_run(repos: dict[str, Path], tmp_path: Path) -> None:
    """E.g. a `.jsonl` next to its `.jsonl.zst`: same session id, so the same run id."""
    claude = tmp_path / "claude"
    write_claude(claude, repos["main"])
    longer = write_claude(
        claude,
        repos["sub"],  # another project folder, same session file name
        extra=[{"type": "user", "sessionId": CC_SESSION, "message": {"role": "user", "content": "one more"}}],
    )
    found = collect(files_in(claude), since=SINCE, scope=RepoScope.discover(repos["main"]), teammate="dime")

    [session] = found.sessions
    assert session.path == longer, "the longer log wins"
    assert found.skipped["second log of the same session"] == 1


def test_backfill_twice_against_the_real_server_adds_nothing_the_second_time(
    repos: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FACTORY_SERVER_URL", raising=False)
    monkeypatch.setattr(bridge_client, "_env_file", lambda: None)
    claude, codex_dir = tmp_path / "claude", tmp_path / "codex"
    write_claude(claude, repos["main"])
    write_claude(claude, repos["sub"])  # the same session again
    write_codex(codex_dir, repos["wt"])

    def no_pr(proposal: Proposal) -> Proposal:
        raise AssertionError("no PR in this test")

    settings = Settings(
        data_dir=tmp_path / "data",
        repo=tmp_path,
        settle_s=0.02,
        collaborators=Collaborators(open_pr=no_pr, merge_pr=no_pr),
    )
    targets: set[str] = set()
    with TestClient(create_app(settings)) as board:

        def forward(request: httpx.Request) -> httpx.Response:
            targets.add(f"{request.url.scheme}://{request.url.host}:{request.url.port}")
            answer = board.request(
                request.method,
                request.url.path,
                content=request.content,
                headers={"content-type": "application/json"},
            )
            return httpx.Response(answer.status_code, content=answer.content, headers=answer.headers)

        async def import_once() -> tuple[int, list[Session]]:
            scope = RepoScope.discover(repos["main"])
            found = collect(files_in(claude, codex_dir), since=SINCE, scope=scope, teammate="dime")
            async with httpx.AsyncClient(transport=httpx.MockTransport(forward)) as http:
                return await post_sessions(found.sessions, client=http), found.sessions

        def state() -> Snapshot:
            return Snapshot.model_validate(board.get("/api/snapshot").json())

        before = state()
        accepted, sessions = asyncio.run(import_once())
        first = state()
        again, _ = asyncio.run(import_once())
        second = state()

        ids = [f"cc-{CC_SESSION}", f"codex-{CODEX_SESSION}"]
        assert accepted == sum(len(s.events) for s in sessions) > 0
        assert again == 0, "the second import adds no events"
        assert sorted(run.id for run in first.runs if run.id in ids) == ids
        assert len(first.runs) == len(before.runs) + 2
        assert second.runs == first.runs, "no new or changed runs"
        assert second.tasks == first.tasks == before.tasks, "imports never create cards"
        for session in sessions:
            stored = board.get(f"/api/runs/{session.run.id}/events").json()
            assert [e["seq"] for e in stored] == list(range(len(session.events)))
    assert targets == {"http://127.0.0.1:8000"}, "FACTORY_SERVER_URL unset: the IPv4 default"


# --- CLI --------------------------------------------------------------------------------------


@pytest.fixture
def cli_logs(repos: dict[str, Path], tmp_path: Path) -> list[str]:
    claude, codex_dir = tmp_path / "claude", tmp_path / "codex"
    write_claude(claude, repos["sub"])
    write_claude(claude, repos["other"], "99999999-0000-4000-8000-000000000009")
    write_codex(codex_dir, repos["wt"])
    return [
        "--since",
        SINCE.isoformat(),
        "--claude-dir",
        str(claude),
        "--codex-dir",
        str(codex_dir),
        "--repo",
        str(repos["main"]),
    ]


def test_dry_run_posts_nothing(
    cli_logs: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def explode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("dry run must not post")

    monkeypatch.setattr("bridge.client.post_run", explode)
    monkeypatch.setattr("bridge.client.post_events", explode)
    assert backfill.main(["--teammate", "dime", "--dry-run", *cli_logs]) == 0
    out = capsys.readouterr().out
    assert out.count("would post ") == 2
    assert f"cc-{CC_SESSION}" in out and f"codex-{CODEX_SESSION}" in out
    assert "Add a health endpoint to the demo app" in out
    assert "3 log files, 2 sessions kept; skipped: 1 other directory" in out
    assert "dry run, nothing posted" in out
    assert XAI not in out and BEARER not in out


def test_cli_posts_through_the_client(
    cli_logs: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = FakeServer()
    monkeypatch.setattr("bridge.client.post_run", server.post_run)
    monkeypatch.setattr("bridge.client.post_events", server.post_events)
    assert backfill.main(["--teammate", "dime", *cli_logs]) == 0
    assert sorted(server.runs) == [f"cc-{CC_SESSION}", f"codex-{CODEX_SESSION}"]
    assert all(run.mode is RunMode.BACKFILL and not run.steerable for run in server.runs.values())
    assert "posted 2 runs" in capsys.readouterr().out


def test_max_sessions_keeps_the_newest(
    repos: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = tmp_path / "claude"
    for i, minute in enumerate((10, 20, 30)):
        write_claude(
            claude,
            repos["main"],
            f"{i}0000000-0000-4000-8000-00000000000{i}",
            t0=f"2026-12-18T12:{minute}:00Z",
        )
    args = ["--teammate", "dime", "--dry-run", "--max-sessions", "2", "--since", SINCE.isoformat()]
    args += ["--claude-dir", str(claude), "--codex-dir", str(tmp_path / "none"), "--repo", str(repos["main"])]
    assert backfill.main(args) == 0
    out = capsys.readouterr().out
    assert "cc-00000000" not in out
    assert "cc-10000000" in out and "cc-20000000" in out
    assert "1 over --max-sessions (oldest)" in out


def test_cli_needs_a_teammate(cli_logs: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backfill, "_default_teammate", lambda: None)
    assert backfill.main(["--dry-run", *cli_logs]) == 2


def test_cli_rejects_a_bad_since(cli_logs: list[str]) -> None:
    assert backfill.main(["--teammate", "dime", "--dry-run", *cli_logs, "--since", "noon"]) == 2
