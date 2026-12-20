"""Live bridge: wraps a local Claude Code CLI as a steerable run on the board (SPEC.md section 5).

    cd backend && uv run python -m bridge.run --teammate dime --harness claude-code "<prompt>"

What it does:
- Registers a `live_bridge` run, then streams every step of the agent to the server as `RunEvent`s.
- Appends the question protocol and `factory/agents/implementation/agent.md` to the agent's system
  prompt. A turn that ends with `QUESTION:` / `OPTIONS:` becomes a `question` event, and the bridge
  waits for the answer from the board.
- Answers and follow-ups from `WS /ws/bridge/{run_id}` go to the agent as user messages.
- Claude Code runs with a PreToolUse hook (`bridge/guard_hook.py`) that enforces
  `factory/guardrails.yaml`. Each block becomes a `blocked` event ("prevented" on the board).
- Spend is capped by `--max-budget-usd` (passed to claude) and `--max-turns` (counted here).

Structure: a `Driver` owns one harness process and turns its output into `Line` / `TurnEnd` /
`Exited` items on a queue. `Bridge` consumes those items and the steering commands from that one
queue, in order, and owns the event sequence, the question protocol and the run's status. A `Sink`
delivers the run and its events to the server in order, retrying while the server is unreachable.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

import httpx

from app.schemas import BridgeCommand, EventKind, Harness, Run, RunEvent, RunMode, RunStatus
from bridge import client, redact
from bridge.parsers import Usage, event_id

log = logging.getLogger("bridge.run")

BRIDGE_REPO = Path(__file__).resolve().parents[2]
GUARD_HOOK = Path(__file__).resolve().parent / "guard_hook.py"
AGENT_MD = Path("factory") / "agents" / "implementation" / "agent.md"
GUARDRAILS = Path("factory") / "guardrails.yaml"

STREAM_LIMIT = 64 * 1024 * 1024  # one stream-json line can carry a whole file
STDERR_TAIL_LINES = 40
ERROR_TEXT_LIMIT = 2000
TITLE_LIMIT = 80
# How long a stopping agent gets before SIGTERM, a closing one before SIGTERM, and then SIGKILL.
STOP_GRACE_S = 3.0
CLOSE_GRACE_S = 30.0
KILL_GRACE_S = 5.0
SINK_RETRY_S = 2.0  # wait before re-sending to an unreachable server (after the client's own retries)
SINK_FLUSH_S = 15.0  # how long to keep trying to deliver the last events on exit
SINK_BATCH = 200

QUESTION_PROTOCOL = """\
# Asking a human (Software Factory board)

Your teammates watch this session live on the team's board and can answer you there.
When you need a human decision (an unclear requirement, a risky or irreversible step, or a choice
between valid options), don't guess. End your message with these two lines, as its last lines:

QUESTION: <one-line question>
OPTIONS: <option a> | <option b> | <option c>

Then stop and wait: the answer arrives as the next user message. Leave out the OPTIONS line when
there are no fixed choices. Ask only when you truly need a decision.
"""

# --- the question protocol ---

_MARKUP = r"[\s>*_`#-]*"
_QUESTION_RE = re.compile(rf"^{_MARKUP}question[*_`]*\s*:[*_`]*\s*(?P<text>.*)$", re.IGNORECASE)
_OPTIONS_RE = re.compile(rf"^{_MARKUP}options[*_`]*\s*:[*_`]*\s*(?P<text>.*)$", re.IGNORECASE)

# "I'll wait for your answer." or "Let me know ...", but not "I keep working while waiting on tests".
_WAITING_RE = re.compile(
    r"^\W*(?:let me know\b|(?:(?:i\W?ll|i will|i\W?m|i am)\s+)?(?:a?wait|a?waiting)\b.{0,40}"
    r"\b(?:your?|input|answer|reply|response|decision|choice|confirmation|approval|reviewer)\b)",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(r"^<[^<>]*>$")  # the protocol quoted as an example, not a question
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)\w*\s*$")


def _clean(text: str) -> str:
    return text.strip().strip("*_`").strip()


def parse_question(text: str) -> tuple[str, list[str]] | None:
    """`(question, options)` when `text` ends with the question protocol, else None.

    `QUESTION: <text>` must be the last non-empty line, or be followed by `OPTIONS: a | b | c`.
    After the OPTIONS line, one line saying that the agent waits ("I'll wait for your answer.") is
    ignored, and so are code fences. Case and Markdown emphasis around the keywords don't matter.
    """
    lines = [line for line in text.splitlines() if line.strip() and not _FENCE_RE.match(line)]
    if len(lines) >= 3 and _OPTIONS_RE.match(lines[-2]) and _WAITING_RE.match(lines[-1]):
        lines = lines[:-1]
    options: list[str] = []
    if lines and (match := _OPTIONS_RE.match(lines[-1])):
        options = [_clean(option) for option in match["text"].split("|")]
        options = [option for option in options if option]
        lines = lines[:-1]
    match = _QUESTION_RE.match(lines[-1]) if lines else None
    if match is None:
        return None
    question = _clean(match["text"])
    if not question or _PLACEHOLDER_RE.match(question):
        return None
    return question, options


def build_instructions(factory_root: Path) -> str:
    """The text appended to the agent's system prompt: the question protocol, then the
    implementation agent's procedure from the factory (without its YAML front matter)."""
    path = factory_root / AGENT_MD
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        log.warning("no %s; the agent gets only the question protocol", path)
        return QUESTION_PROTOCOL
    if text.startswith("---"):
        end = re.search(r"^---\s*$", text[3:], re.MULTILINE)
        if end is not None:
            text = text[3 + end.end() :]
    return f"{QUESTION_PROTOCOL}\n{text.strip()}\n"


# --- run metadata ---


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = done.stdout.strip()
    return out if done.returncode == 0 and out else None


def git_toplevel(cwd: Path) -> Path | None:
    top = _git(cwd, "rev-parse", "--show-toplevel")
    return Path(top) if top else None


def repo_name_from_remote(remote: str) -> str:
    """`owner/repo` from a git remote URL, with no credentials."""
    path = remote.strip().removesuffix("/").removesuffix(".git")
    path = re.split(r"[:/]", path.split("@")[-1])
    parts = [part for part in path if part]
    return "/".join(parts[-2:])


def _repo_and_branch(cwd: Path) -> tuple[str | None, str | None]:
    remote = _git(cwd, "remote", "get-url", "origin")
    top = git_toplevel(cwd)
    repo = repo_name_from_remote(remote) if remote else (top.name if top else None)
    branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    return repo, branch


def factory_root(cwd: Path) -> Path:
    """Where `factory/` lives: the agent's repo if it has one, else the bridge's own repo."""
    for candidate in (git_toplevel(cwd), BRIDGE_REPO):
        if candidate is not None and (candidate / "factory").is_dir():
            return candidate
    return git_toplevel(cwd) or BRIDGE_REPO


def _title(prompt: str) -> str:
    title = " ".join(redact.redact_text(prompt).split())
    return title if len(title) <= TITLE_LIMIT else title[: TITLE_LIMIT - 1].rstrip() + "…"


def new_run(
    *,
    harness: Harness,
    teammate_id: str,
    prompt: str,
    cwd: Path,
    task_id: str | None = None,
    model: str | None = None,
) -> Run:
    prefix = {Harness.CLAUDE_CODE: "cc", Harness.CODEX: "cx"}.get(harness, "run")
    repo, branch = _repo_and_branch(cwd)
    return Run(
        id=f"{prefix}-{uuid4().hex[:12]}",
        teammate_id=teammate_id,
        harness=harness,
        model=model,
        mode=RunMode.LIVE_BRIDGE,
        steerable=True,
        task_id=task_id,
        title=_title(prompt) or "(empty prompt)",
        status=RunStatus.RUNNING,
        repo=repo,
        branch=branch,
        started_at=datetime.now(UTC),
    )


def _files(tool_input: object) -> list[str]:
    if not isinstance(tool_input, dict):
        return []
    keys = ("file_path", "path", "notebook_path")
    return [value for key in keys if isinstance(value := tool_input.get(key), str) and value]


# --- driver items ---


@dataclass(frozen=True)
class Line:
    """One line of the harness's stdout."""

    text: str


@dataclass(frozen=True)
class TurnEnd:
    """The agent finished a turn. `continuing`: the driver already started the next one."""

    final_text: str
    error: str | None = None
    continuing: bool = False


@dataclass(frozen=True)
class Exited:
    """The harness process is gone and nothing more will come."""

    code: int | None
    stderr_tail: str = ""


@dataclass(frozen=True)
class Command:
    command: BridgeCommand


@dataclass(frozen=True)
class StopRequest:
    reason: str


Item = Line | TurnEnd | Exited | Command | StopRequest


class Driver(Protocol):
    harness: Harness
    cumulative_usage: bool  # True: each usage report replaces the last; False: they add up
    guard_log: Path | None  # where the guard hook logs blocks, for harnesses that have one

    @property
    def returncode(self) -> int | None: ...

    async def start(self, prompt: str, out: asyncio.Queue[Item]) -> None: ...
    async def send(self, text: str) -> None: ...
    async def close_input(self) -> None: ...
    async def stop(self) -> None: ...
    async def aclose(self) -> None: ...


# --- process helpers ---


async def _spawn(
    program: list[str], cwd: Path, env: dict[str, str], *, stdin: int
) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *program,
        cwd=cwd,
        env=env,
        stdin=stdin,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=STREAM_LIMIT,
        start_new_session=True,  # its own process group: we stop it and its children together
    )


def _signal_group(proc: asyncio.subprocess.Process, sig: signal.Signals) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


async def _terminate(proc: asyncio.subprocess.Process, grace: float) -> None:
    """Wait `grace` seconds for `proc` to exit, then SIGTERM its group, then SIGKILL."""
    for sig, wait in ((None, grace), (signal.SIGTERM, KILL_GRACE_S), (signal.SIGKILL, None)):
        if proc.returncode is not None:
            break
        if sig is not None:
            _signal_group(proc, sig)
        if wait is None:
            await proc.wait()
        else:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), wait)
    _signal_group(proc, signal.SIGTERM)  # children the agent left running


async def _read_lines(stream: asyncio.StreamReader) -> AsyncIterator[str]:
    while True:
        try:
            raw = await stream.readline()
        except ValueError:  # a line longer than STREAM_LIMIT; its remainder parses as garbage
            log.warning("skipped an oversized output line")
            continue
        if not raw:
            return
        text = raw.decode("utf-8", errors="replace").strip()
        if text:
            yield text


async def _collect_tail(stream: asyncio.StreamReader, tail: deque[str]) -> None:
    async for line in _read_lines(stream):
        tail.append(line)


def _json(line: str) -> dict[str, Any]:
    try:
        data = json.loads(line)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# --- Claude Code ---


@dataclass
class ClaudeDriver:
    """One long-lived `claude -p` in stream-json mode; user messages go to its stdin.

    Flags verified on claude 2.1.292. A `result` line ends each turn; with stdin open, claude then
    waits for the next user message, and on stdin EOF it exits.
    """

    program: list[str]
    cwd: Path
    instructions: str
    guardrails: Path | None
    scratch: Path  # holds the hook settings file and the guard log
    permission_mode: str = "acceptEdits"
    max_budget_usd: float = 2.0
    model: str | None = None

    harness: Harness = Harness.CLAUDE_CODE
    cumulative_usage: bool = True
    guard_log: Path | None = None
    _proc: asyncio.subprocess.Process | None = field(default=None, init=False, repr=False)
    _tasks: list[asyncio.Task[None]] = field(default_factory=list, init=False, repr=False)

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode if self._proc is not None else None

    def command(self) -> list[str]:
        settings = self.scratch / "claude-settings.json"
        hook = f"{shlex.quote(sys.executable)} {shlex.quote(str(GUARD_HOOK))}"
        settings.write_text(
            json.dumps(
                {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook}]}]}}
            )
        )
        command = [
            *self.program,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--append-system-prompt",
            self.instructions,
            "--settings",
            str(settings),
            "--permission-mode",
            self.permission_mode,
            "--max-budget-usd",
            f"{self.max_budget_usd:.2f}",
        ]
        if self.model:
            command += ["--model", self.model]
        return command

    def environment(self) -> dict[str, str]:
        env = dict(os.environ)
        env["FACTORY_GUARD_LOG"] = str(self.guard_log)
        if self.guardrails is not None and self.guardrails.is_file():
            env["FACTORY_GUARDRAILS"] = str(self.guardrails)
        else:
            env.pop("FACTORY_GUARDRAILS", None)  # the hook falls back to <cwd>/factory/guardrails.yaml
        return env

    async def start(self, prompt: str, out: asyncio.Queue[Item]) -> None:
        self.guard_log = self.scratch / "guard.log"
        self.guard_log.touch()
        self._proc = await _spawn(self.command(), self.cwd, self.environment(), stdin=asyncio.subprocess.PIPE)
        tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        stderr = asyncio.create_task(_collect_tail(self._proc.stderr, tail))  # type: ignore[arg-type]
        self._tasks = [stderr, asyncio.create_task(self._pump(out, stderr, tail))]
        await self.send(prompt)

    async def _pump(self, out: asyncio.Queue[Item], stderr: asyncio.Task[None], tail: deque[str]) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        async for line in _read_lines(proc.stdout):
            await out.put(Line(line))
            data = _json(line)
            if data.get("type") == "result":
                final = data.get("result") if isinstance(data.get("result"), str) else ""
                failed = bool(data.get("is_error")) or str(data.get("subtype", "success")) != "success"
                error = (
                    f"Claude Code turn failed ({data.get('subtype', 'error')}): {final}" if failed else None
                )
                await out.put(TurnEnd(final_text=final, error=error))
        await stderr
        await out.put(Exited(await proc.wait(), "\n".join(tail)))

    async def send(self, text: str) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            log.warning("claude's input is closed; dropping a message")
            return
        message = {"type": "user", "message": {"role": "user", "content": text}}
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode())
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            log.warning("claude's input closed while sending a message")

    def _close_stdin(self) -> None:
        if self._proc is not None and self._proc.stdin is not None and not self._proc.stdin.is_closing():
            self._proc.stdin.close()

    def _ensure_exit(self, grace: float) -> None:
        if self._proc is not None:
            self._tasks.append(asyncio.create_task(_terminate(self._proc, grace)))

    async def close_input(self) -> None:
        self._close_stdin()  # claude finishes its turn and exits
        self._ensure_exit(CLOSE_GRACE_S)

    async def stop(self) -> None:
        self._close_stdin()
        self._ensure_exit(STOP_GRACE_S)

    async def aclose(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            self._close_stdin()
            await _terminate(self._proc, 0)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


# --- Codex ---


@dataclass
class CodexDriver:
    """One `codex exec --json` process per turn; answers and follow-ups resume the thread.

    Flags verified on codex-cli 0.179.0. First turn: `codex exec --json --skip-git-repo-check
    -s workspace-write [-m model] -C <cwd> -`; later turns: `codex exec resume --json
    --skip-git-repo-check -c sandbox_mode="workspace-write" [-m model] <thread_id> -` (`resume`
    has no `-s` and falls back to read-only without the `-c`; verified live). The
    prompt goes on stdin (`-`) so no text is ever parsed as a flag. A turn ends when the process
    exits after `turn.completed`; its final text is the last `agent_message` with phase
    `final_answer` (else the last `agent_message`).

    Limitations: no guardrail hook (`guard_hook.py` is Claude Code only), and no spend cap flag
    (codex reports no cost); `--max-turns` is the only cap. A message that arrives mid-turn waits
    and runs as the next turn, because `codex exec` can't take input while it works. Codex has no
    `--append-system-prompt`, so the factory instructions are prepended to the first prompt.
    """

    program: list[str]
    cwd: Path
    instructions: str
    model: str | None = None
    sandbox: str = "workspace-write"
    thread_id_of: Callable[[str], str | None] | None = None  # default: bridge.parsers.codex.thread_id

    harness: Harness = Harness.CODEX
    cumulative_usage: bool = False  # each `turn.completed` reports that turn only
    guard_log: Path | None = None
    thread_id: str | None = field(default=None, init=False)
    _out: asyncio.Queue[Item] | None = field(default=None, init=False, repr=False)
    _proc: asyncio.subprocess.Process | None = field(default=None, init=False, repr=False)
    _busy: bool = field(default=False, init=False, repr=False)
    _queued: deque[str] = field(default_factory=deque, init=False, repr=False)
    _closing: bool = field(default=False, init=False, repr=False)
    _stopping: bool = field(default=False, init=False, repr=False)
    _tasks: list[asyncio.Task[None]] = field(default_factory=list, init=False, repr=False)

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode if self._proc is not None else None

    def command(self) -> list[str]:
        model = ["-m", self.model] if self.model else []
        if self.thread_id is not None:
            return [
                *self.program,
                "exec",
                "resume",
                "--json",
                "--skip-git-repo-check",
                "-c",  # `resume` has no `-s` and doesn't keep the first turn's sandbox
                f'sandbox_mode="{self.sandbox}"',
                *model,
                self.thread_id,
                "-",
            ]
        return [
            *self.program,
            "exec",
            "--json",
            "--skip-git-repo-check",
            "-s",
            self.sandbox,
            *model,
            "-C",
            str(self.cwd),
            "-",
        ]

    async def start(self, prompt: str, out: asyncio.Queue[Item]) -> None:
        if self.thread_id_of is None:
            from bridge.parsers import codex

            self.thread_id_of = codex.thread_id
        self._out = out
        await self._turn(f"{self.instructions.rstrip()}\n\n# Task\n\n{prompt}", first=True)

    async def _turn(self, text: str, *, first: bool = False) -> None:
        """Start one turn. Raises OSError only for the first one (the bridge reports it)."""
        assert self._out is not None
        self._busy = True
        try:
            proc = await _spawn(self.command(), self.cwd, dict(os.environ), stdin=asyncio.subprocess.PIPE)
        except OSError as error:
            self._busy = False
            if first:
                raise
            await self._out.put(TurnEnd("", error=f"could not start codex: {error}"))
            return
        self._proc = proc
        assert proc.stdin is not None
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.write(text.encode())
            await proc.stdin.drain()
        proc.stdin.close()
        self._tasks.append(asyncio.create_task(self._pump(proc)))

    async def _pump(self, proc: asyncio.subprocess.Process) -> None:
        out = self._out
        assert out is not None and proc.stdout is not None and proc.stderr is not None
        tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        stderr = asyncio.create_task(_collect_tail(proc.stderr, tail))
        final: str | None = None
        last: str | None = None
        completed = False
        failure: str | None = None
        async for line in _read_lines(proc.stdout):
            await out.put(Line(line))
            with contextlib.suppress(Exception):
                if (found := self.thread_id_of(line) if self.thread_id_of else None) is not None:
                    self.thread_id = found
            data = _json(line)
            kind = data.get("type")
            item = data.get("item") if isinstance(data.get("item"), dict) else {}
            if kind == "item.completed" and item.get("type") == "agent_message":
                last = str(item.get("text") or "")
                if item.get("phase") == "final_answer":
                    final = last
            elif kind == "turn.completed":
                completed = True
            elif kind in ("turn.failed", "error"):
                detail = data.get("error") if isinstance(data.get("error"), dict) else data
                failure = str(detail.get("message") or kind)
        await stderr
        code = await proc.wait()
        if self._stopping:
            self._busy = False
            await out.put(Exited(code, "\n".join(tail)))
            return
        error = None
        if not completed or code != 0 or failure is not None:
            why = failure or "\n".join(tail).strip() or "(no stderr)"
            error = f"Codex turn failed (exit code {code}):\n{why}"
        text = final if final is not None else (last or "")
        if self._queued and not self._closing:
            await out.put(TurnEnd(text, error=error, continuing=True))
            await self._turn(self._queued.popleft())
            return
        self._busy = False
        await out.put(TurnEnd(text, error=error))
        if self._closing:
            await out.put(Exited(code, "\n".join(tail)))

    async def send(self, text: str) -> None:
        if self._busy:
            self._queued.append(text)
        else:
            await self._turn(text)

    async def close_input(self) -> None:
        self._closing = True
        if not self._busy and self._out is not None:
            await self._out.put(Exited(0))

    async def stop(self) -> None:
        self._stopping = True
        self._queued.clear()
        if self._busy and self._proc is not None:
            self._tasks.append(asyncio.create_task(_terminate(self._proc, 0)))
        elif self._out is not None:
            await self._out.put(Exited(0))

    async def aclose(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            await _terminate(self._proc, 0)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


# --- delivery to the server ---


class Sink(Protocol):
    async def register(self, run: Run) -> Run: ...
    def run(self, run: Run) -> None: ...
    def events(self, events: list[RunEvent]) -> None: ...
    async def close(self) -> None: ...


class ServerSink:
    """Posts the run and its events in order from a background task.

    While the server is unreachable it keeps retrying (events are idempotent by seq), so a Wi-Fi
    drop delays the board but loses nothing. A request the server rejects (4xx) is logged and
    dropped, because sending it again can't succeed.
    """

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http
        self._pending: deque[Run | list[RunEvent]] = deque()
        self._wake = asyncio.Event()
        self._closing = False
        self._worker: asyncio.Task[None] | None = None

    async def register(self, run: Run) -> Run:
        saved = await client.post_run(run, client=self._http)
        self._worker = asyncio.create_task(self._deliver_all())
        return saved

    def run(self, run: Run) -> None:
        self._pending.append(run)
        self._wake.set()

    def events(self, events: list[RunEvent]) -> None:
        if events:
            self._pending.append(events)
            self._wake.set()

    def _next(self) -> Run | list[RunEvent]:
        head = self._pending.popleft()
        if isinstance(head, Run):
            return head
        batch = list(head)
        while self._pending and isinstance(self._pending[0], list) and len(batch) < SINK_BATCH:
            batch += self._pending.popleft()  # type: ignore[arg-type]
        return batch

    async def _deliver_all(self) -> None:
        while True:
            if not self._pending:
                if self._closing:
                    return
                self._wake.clear()
                await self._wake.wait()
                continue
            item = self._next()
            while True:
                try:
                    if isinstance(item, Run):
                        await client.post_run(item, client=self._http)
                    else:
                        await client.post_events(item[0].run_id, item, client=self._http)
                    break
                except client.ServerRejected as error:
                    if error.status < 500:
                        what = "run update" if isinstance(item, Run) else f"{len(item)} events"
                        log.error("the server rejected a %s, dropping it: %s", what, error.detail)
                        break
                    log.warning("server error (%s); retrying in %.1fs", error, SINK_RETRY_S)
                except httpx.HTTPError as error:
                    log.warning(
                        "server unreachable (%s); retrying in %.1fs", type(error).__name__, SINK_RETRY_S
                    )
                except Exception as error:  # e.g. a reply that isn't the JSON we expect
                    log.error("unexpected reply from the server, dropping an update: %r", error)
                    break
                await asyncio.sleep(SINK_RETRY_S)

    async def close(self) -> None:
        self._closing = True
        self._wake.set()
        if self._worker is None:
            return
        try:
            await asyncio.wait_for(self._worker, SINK_FLUSH_S)
        except TimeoutError:
            log.error("gave up delivering %d updates to the server", len(self._pending) + 1)


class PrintSink:
    """`--no-server`: show the run and its events in the terminal instead of posting them."""

    async def register(self, run: Run) -> Run:
        print(f"[run] {run.id} {run.harness.value} {run.title!r}", file=sys.stderr)
        return run

    def run(self, run: Run) -> None:
        print(
            f"[run] {run.status.value} tokens {run.tokens_in}/{run.tokens_out} ${run.cost_usd:.4f}",
            file=sys.stderr,
        )

    def events(self, events: list[RunEvent]) -> None:
        for event in events:
            detail = event.text or (json.dumps(event.args) if event.args else "")
            tool = f" {event.tool}" if event.tool else ""
            print(f"[{event.seq:>3}] {event.kind.value}{tool}: {detail[:300]}", file=sys.stderr)

    async def close(self) -> None:
        return None


# --- the bridge ---


class State(Enum):
    RUNNING = "running"  # the agent is working on a turn
    WAITING = "waiting"  # the agent asked a question
    IDLE = "idle"  # the turn ended; follow-ups are welcome until the idle timeout


ParseLine = Callable[[str, str, int], list[RunEvent]]
ParseUsage = Callable[[str], Usage | None]
CommandSource = Callable[[str], AsyncIterator[BridgeCommand]]

DEFAULT_MAX_TURNS = 25


class Bridge:
    def __init__(
        self,
        run: Run,
        driver: Driver,
        *,
        prompt: str,
        parse_line: ParseLine,
        parse_usage: ParseUsage,
        sink: Sink,
        commands: CommandSource | None,
        idle_timeout: float,
        max_turns: int = DEFAULT_MAX_TURNS,
    ) -> None:
        self.run_model = run
        self.driver = driver
        self.prompt = prompt
        self.parse_line = parse_line
        self.parse_usage = parse_usage
        self.sink = sink
        self.commands = commands
        self.idle_timeout = idle_timeout
        self.max_turns = max_turns

        self.inbox: asyncio.Queue[Item] = asyncio.Queue()
        self.state = State.RUNNING
        self.seq = 0
        self.last_kind: EventKind | None = None
        self.usage = Usage(model=run.model)
        self.turns = 0
        self.closing = False  # input closed; waiting for the agent to exit
        self.stop_reason: str | None = None
        self._guard_offset = 0
        self._warned_parser = False

    # -- public --

    def request_stop(self, reason: str) -> None:
        """Ask the bridge to stop the agent (Ctrl-C). Safe to call from a signal handler."""
        self.inbox.put_nowait(StopRequest(reason))

    async def run(self) -> int:
        """Run the agent to the end. Returns 0, or 1 when the run ended in an error."""
        self.run_model = await self.sink.register(self.run_model)
        log.info("run %s registered (task %s)", self.run_model.id, self.run_model.task_id)
        self._emit(EventKind.PROMPT, text=redact.redact_text(self.prompt))
        pump: asyncio.Task[None] | None = None
        try:
            try:
                await self.driver.start(self.prompt, self.inbox)
            except OSError as error:
                harness = self.run_model.harness.value
                self._emit(EventKind.ERROR, text=redact.redact_text(f"could not start {harness}: {error}"))
                return 1
            if self.commands is not None:
                pump = asyncio.create_task(self._pump_commands(self.commands))
            await self._loop()
        except Exception as error:
            self._drain_guard_log()  # before the error, so the run's last event stays the error
            self._settle_question()  # first: the server ignores an error while a question is open
            self._emit(EventKind.ERROR, text=self._error_text(f"the bridge crashed: {error!r}"))
            raise
        finally:
            if pump is not None:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)
            try:
                await self.driver.aclose()
            except Exception as error:  # the board must still hear how the run ended
                log.error("could not stop the agent cleanly: %r", error)
            self._drain_guard_log()
            self._settle_question()
            self.sink.run(self._snapshot(final=True))
            await self.sink.close()
        return 1 if self.last_kind is EventKind.ERROR else 0

    # -- the loop --

    async def _pump_commands(self, source: CommandSource) -> None:
        try:
            async for command in source(self.run_model.id):
                await self.inbox.put(Command(command))
        except Exception as error:
            log.error("lost the steering link; the board can't reach this agent: %r", error)

    def _timeout(self) -> float | None:
        if self.closing or self.stop_reason is not None:
            return None
        if self.state is State.IDLE or (self.state is State.WAITING and self.commands is None):
            return self.idle_timeout
        return None

    async def _loop(self) -> None:
        while True:
            try:
                item = await asyncio.wait_for(self.inbox.get(), self._timeout())
            except TimeoutError:
                log.info("no follow-up for %.0fs; ending the run", self.idle_timeout)
                await self._close_input()
                continue
            match item:
                case Line(text):
                    self._on_line(text)
                case TurnEnd():
                    await self._on_turn_end(item)
                case Command(command):
                    await self._on_command(command)
                case StopRequest(reason):
                    await self._stop(reason)
                case Exited():
                    self._on_exit(item)
                    return

    def _on_line(self, line: str) -> None:
        self._drain_guard_log()  # a block happens before the tool result line it causes
        self.state = State.RUNNING if self.state is State.IDLE else self.state
        try:
            events = self.parse_line(line, self.run_model.id, self.seq)
        except Exception as error:
            if not self._warned_parser:
                log.error("the parser failed (%s: %s); skipping such lines", type(error).__name__, error)
                self._warned_parser = True
            events = []
        self._publish(events)
        try:
            usage = self.parse_usage(line)
        except Exception:
            usage = None
        if usage is not None:
            self._add_usage(usage)

    async def _on_turn_end(self, turn: TurnEnd) -> None:
        self._drain_guard_log()
        self.turns += 1
        if turn.error is not None:
            if self.last_kind is not EventKind.ERROR:
                self._emit(EventKind.ERROR, text=self._error_text(turn.error))
            self.state = State.IDLE
        elif turn.continuing or self.stop_reason is not None:
            pass  # the agent already works on the next message, or is being stopped
        elif (question := parse_question(turn.final_text)) is not None:
            text, options = question
            self._emit(
                EventKind.QUESTION,
                text=redact.redact_text(text),
                args={"options": [redact.redact_text(option) for option in options]},
            )
            self.state = State.WAITING
        else:
            self._emit(EventKind.DONE)
            self.state = State.IDLE
        self.sink.run(self._snapshot())
        if self.turns >= self.max_turns and not self.closing:
            log.warning("reached --max-turns %d; ending the run", self.max_turns)
            await self._close_input()

    async def _on_command(self, command: BridgeCommand) -> None:
        if command.type == "stop":
            await self._stop(f"Stopped from the board by {command.by or 'a teammate'}.")
            return
        if self.closing or self.stop_reason is not None:
            log.warning("the run is ending; ignoring a %s", command.type)
            return
        if not command.text.strip():
            return
        kind = EventKind.ANSWER if command.type == "answer" else EventKind.FOLLOW_UP
        self._emit(kind, text=redact.redact_text(command.text))
        self.state = State.RUNNING
        await self.driver.send(command.text)

    async def _close_input(self) -> None:
        self.closing = True
        await self.driver.close_input()

    async def _stop(self, reason: str) -> None:
        if self.stop_reason is not None:
            return
        log.info("stopping: %s", reason)
        self.stop_reason = reason
        await self.driver.stop()

    def _settle_question(self) -> None:
        """Close an open question on the board: once the agent is gone, no answer can reach it."""
        if self.state is State.WAITING:
            self._emit(EventKind.FOLLOW_UP, text="(bridge) The session ended before this was answered.")
            self.state = State.IDLE

    def _on_exit(self, exited: Exited) -> None:
        self._drain_guard_log()
        self._settle_question()
        if self.stop_reason is not None:
            if self.last_kind not in (EventKind.DONE, EventKind.ERROR):
                self._emit(EventKind.DONE, text=self.stop_reason)
        elif exited.code not in (0, None):
            if self.last_kind is not EventKind.ERROR:
                name = self.run_model.harness.value
                tail = exited.stderr_tail.strip() or "(no stderr)"
                self._emit(
                    EventKind.ERROR, text=self._error_text(f"{name} exited with code {exited.code}:\n{tail}")
                )
        elif self.last_kind not in (EventKind.DONE, EventKind.ERROR):
            self._emit(EventKind.DONE)

    # -- events --

    def _error_text(self, text: str) -> str:
        text = redact.redact_text(text)
        return text if len(text) <= ERROR_TEXT_LIMIT else "…" + text[-ERROR_TEXT_LIMIT:]

    def _emit(
        self,
        kind: EventKind,
        *,
        text: str | None = None,
        tool: str | None = None,
        args: dict[str, object] | None = None,
        files: list[str] | None = None,
    ) -> None:
        event = RunEvent(
            id="pending",
            run_id=self.run_model.id,
            seq=0,
            ts=datetime.now(UTC),
            kind=kind,
            text=text,
            tool=tool,
            args=args,
            files=files or [],
        )
        self._publish([event])

    def _publish(self, events: list[RunEvent]) -> None:
        """Number `events` with our own counter (whatever the parser did) and send them."""
        numbered = []
        for event in events:
            numbered.append(
                event.model_copy(
                    update={
                        "run_id": self.run_model.id,
                        "seq": self.seq,
                        "id": event_id(self.run_model.id, self.seq),
                        "tool": event.tool and redact.redact_text(event.tool),
                        "files": [redact.redact_text(file) for file in event.files],
                    }
                )
            )
            self.seq += 1
            self.last_kind = event.kind
        self.sink.events(numbered)

    def _drain_guard_log(self) -> None:
        path = self.driver.guard_log
        if path is None:
            return
        try:
            with path.open("rb") as handle:
                handle.seek(self._guard_offset)
                data = handle.read()
        except OSError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return
        self._guard_offset += end + 1
        for raw in data[: end + 1].splitlines():
            entry = _json(raw.decode("utf-8", errors="replace"))
            if not entry:
                continue
            tool_input = entry.get("tool_input")
            args = tool_input if isinstance(tool_input, dict) else {"input": tool_input}
            # `tool` and `args` match the stopped tool call, so the scorers can pair the two.
            rule_id = str(entry.get("rule_id") or "").strip() or "unnamed"
            reason = str(entry.get("message") or "").strip() or "This tool call is not allowed."
            message = f"{rule_id}: {reason}"
            self._emit(
                EventKind.BLOCKED,
                text=redact.redact_text(message),
                tool=str(entry.get("tool") or "") or None,
                args=redact.redact_args(args),
                files=_files(tool_input),
            )

    # -- the run --

    def _add_usage(self, usage: Usage) -> None:
        if self.driver.cumulative_usage:
            self.usage = Usage(
                usage.tokens_in, usage.tokens_out, usage.cost_usd, usage.model or self.usage.model
            )
        else:
            self.usage = Usage(
                self.usage.tokens_in + usage.tokens_in,
                self.usage.tokens_out + usage.tokens_out,
                self.usage.cost_usd + usage.cost_usd,
                usage.model or self.usage.model,
            )

    def _snapshot(self, *, final: bool = False) -> Run:
        """The run with current totals. Mid-run it says `running`: the server keeps the status it
        derived from our events. The final one says `failed` after an error, else `done`, never
        `needs_input`: no answer can reach an agent that is gone."""
        status = RunStatus.RUNNING
        if final:
            status = RunStatus.FAILED if self.last_kind is EventKind.ERROR else RunStatus.DONE
        return self.run_model.model_copy(
            update={
                "status": status,
                "model": self.usage.model or self.run_model.model,
                "cost_usd": max(self.usage.cost_usd, 0.0),
                "tokens_in": self.usage.tokens_in,
                "tokens_out": self.usage.tokens_out,
                "ended_at": datetime.now(UTC) if final else None,
            }
        )


# --- CLI ---


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bridge.run",
        description="Run Claude Code or Codex as a live, steerable run on the Software Factory board.",
    )
    parser.add_argument("prompt", help="the first message to the agent")
    parser.add_argument("--teammate", default=None, help="your teammate id (default: FACTORY_TEAMMATE)")
    parser.add_argument("--harness", choices=["claude-code", "codex"], default="claude-code")
    parser.add_argument("--task", default=None, help="the board task this run works on")
    parser.add_argument("--cwd", default=None, help="the agent's working directory (default: this git repo)")
    parser.add_argument("--model", default=None, help="model for the agent (default: the CLI's own)")
    parser.add_argument("--permission-mode", default="acceptEdits", help="claude --permission-mode")
    parser.add_argument(
        "--max-budget-usd", type=float, default=2.0, help="hard spend cap for claude (default: 2.00)"
    )
    parser.add_argument(
        "--max-turns", type=int, default=DEFAULT_MAX_TURNS, help="end the run after this many agent turns"
    )
    parser.add_argument(
        "--idle-timeout", type=float, default=900, help="seconds to wait for a follow-up after done"
    )
    parser.add_argument("--claude-bin", default="claude", help="the claude executable")
    parser.add_argument("--codex-bin", default="codex", help="the codex executable")
    parser.add_argument("--no-server", action="store_true", help="print events here instead of posting them")
    parser.add_argument(
        "--dry-run", action="store_true", help="print the run and the agent command, then exit"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    return parser


def _make_driver(args: argparse.Namespace, cwd: Path, root: Path, scratch: Path) -> Driver:
    instructions = build_instructions(root)
    if args.harness == Harness.CODEX:
        return CodexDriver(program=[args.codex_bin], cwd=cwd, instructions=instructions, model=args.model)
    return ClaudeDriver(
        program=[args.claude_bin],
        cwd=cwd,
        instructions=instructions,
        guardrails=root / GUARDRAILS,
        scratch=scratch,
        permission_mode=args.permission_mode,
        max_budget_usd=args.max_budget_usd,
        model=args.model,
    )


def _parsers(harness: Harness) -> tuple[ParseLine, ParseUsage]:
    from bridge.parsers import claude_code, codex

    if harness is Harness.CODEX:
        return codex.parse_line, codex.parse_usage
    return claude_code.parse_line, claude_code.parse_usage


async def main_async(args: argparse.Namespace) -> int:
    teammate_id = args.teammate or client.teammate()
    if not teammate_id:
        print("error: pass --teammate or set FACTORY_TEAMMATE", file=sys.stderr)
        return 2
    if args.max_budget_usd <= 0 or args.max_turns < 1:
        print("error: --max-budget-usd and --max-turns must be positive", file=sys.stderr)
        return 2
    cwd = Path(args.cwd).expanduser().resolve() if args.cwd else (git_toplevel(Path.cwd()) or Path.cwd())
    if not cwd.is_dir():
        print(f"error: --cwd {cwd} is not a directory", file=sys.stderr)
        return 2
    harness = Harness(args.harness)
    root = factory_root(cwd)
    run = new_run(
        harness=harness,
        teammate_id=teammate_id,
        prompt=args.prompt,
        cwd=cwd,
        task_id=args.task,
        model=args.model,
    )
    scratch = Path(tempfile.mkdtemp(prefix="factory-bridge-"))
    try:
        driver = _make_driver(args, cwd, root, scratch)
        if args.dry_run:
            print(run.model_dump_json(indent=2))
            if isinstance(driver, ClaudeDriver | CodexDriver):
                print(shlex.join(driver.command()))
            return 0
        parse_line, parse_usage = _parsers(harness)
        http = httpx.AsyncClient(timeout=client.TIMEOUT)
        sink: Sink = PrintSink() if args.no_server else ServerSink(http)
        bridge = Bridge(
            run,
            driver,
            prompt=args.prompt,
            parse_line=parse_line,
            parse_usage=parse_usage,
            sink=sink,
            commands=None if args.no_server else client.bridge_ws,
            idle_timeout=args.idle_timeout,
            max_turns=args.max_turns,
        )
        _install_signal_handlers(bridge)
        server = "(no server)" if args.no_server else client.server_url()
        print(f"bridge: run {run.id} on {server}; Ctrl-C stops the agent", file=sys.stderr)
        try:
            return await bridge.run()
        except client.ServerRejected as error:
            print(f"error: the server refused the run: {error.detail}", file=sys.stderr)
            return 2
        except httpx.HTTPError as error:
            print(f"error: can't reach the server at {client.server_url()}: {error!r}", file=sys.stderr)
            return 2
        finally:
            await http.aclose()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _install_signal_handlers(bridge: Bridge) -> None:
    """Ctrl-C, SIGTERM and a closed terminal (SIGHUP) stop the agent the clean way, so the board
    hears how the run ended instead of keeping its card on "needs input"."""
    loop = asyncio.get_running_loop()
    presses = 0

    def on_signal(reason: str) -> None:
        nonlocal presses
        presses += 1
        if presses == 1:
            bridge.request_stop(reason)
            with contextlib.suppress(OSError):  # a closed terminal can't show it
                print("\nbridge: stopping the agent (Ctrl-C again to force)", file=sys.stderr)
        else:
            bridge.inbox.put_nowait(Exited(None))  # give up waiting; Bridge.run still kills the agent

    reasons = {
        signal.SIGINT: "Stopped from the terminal (Ctrl-C).",
        signal.SIGTERM: "Stopped from the terminal (SIGTERM).",
    }
    hangup = getattr(signal, "SIGHUP", None)  # not on Windows
    if hangup is not None and signal.getsignal(hangup) is not signal.SIG_IGN:  # under nohup, keep running
        reasons[hangup] = "Stopped: the bridge's terminal was closed."
    for sig, reason in reasons.items():
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, on_signal, reason)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="bridge %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
