# SPEC: Imploa Factory board

What the product does and the contracts it is built on. Change it through a pull request that says which decision moved and why.

## 1. One line

A shared web board where a dev team sees every teammate's coding agent live, answers an agent's question with one click from any device, pins sticky notes for the developer exactly where they apply, and lets Grok turn recurring agent mistakes into a real pull request that stops them.

**The problem:** developers run coding agents in private terminals. Nobody sees who is doing what, where an agent is stuck, or what keeps going wrong.

## 2. Scope

1. **Board:** four columns (`up next`, `in progress`, `needs input`, `done`). Each card shows the task, teammate, tool, a one-line status and its notes. Cards that need input glow.
2. **Activity:** every agent session from every teammate, with filters. A session opens into a plain-English step list with timeline, checks, notes and results.
3. **Question card:** the agent's question with quick replies and free text. The answer goes to the agent through the bridge, and the agent resumes.
4. **Live sync:** every change reaches every connected browser, with presence.
5. **Bridge:** a local script wraps Claude Code or Codex in two-way mode, streams events to the server and feeds answers back.
6. **Sticky notes:** pinned to a task, a run step or a diff line, for one developer. They are **never** sent to the agent.
7. **Backfill:** imports a teammate's earlier local sessions as watch-only runs.
8. **Quality checks:** three deterministic scorers and two Grok judges run on every finished run.
9. **Auto-fixes:** Grok reads a cluster of failing runs, drafts a change to `factory/` and opens a pull request. A person approves it. If the fix is a guardrail, the next matching Claude Code tool call is blocked and the card shows **Prevented**.
10. **Playbook:** a readable view of `factory/`, which is managed in Git.
11. **Replay:** the server re-emits a recorded event stream with a REPLAY badge on everything.

**Not built yet:** login, a database, guardrails for tools other than Claude Code, and steering for tools other than Claude Code and Codex.

## 3. Data contract

The single source is `backend/app/schemas.py` (Pydantic v2, `extra="forbid"`). The frontend generates its TypeScript types from the server's OpenAPI document, so the two can't drift:

```bash
cd frontend && pnpm dlx openapi-typescript http://localhost:8000/openapi.json -o src/lib/api.d.ts
```

| Type | What it is |
|---|---|
| `Teammate` | a person on the board, from `FACTORY_TEAM`; presence |
| `Task` | a card on the board; `status` ∈ `up_next, in_progress, needs_input, done` |
| `Run` | one agent session; `harness`, `mode` ∈ `live_bridge, backfill, replay`; `steerable` is true only for live Claude Code or Codex |
| `RunEvent` | one step; `kind` ∈ `prompt, assistant, tool_call, tool_result, question, answer, follow_up, blocked, artifact, error, done`; idempotent on `(run_id, seq)` |
| `Question` | an open agent question with quick-reply `options` |
| `StickyNote` + `NoteAnchor` | note for one developer, pinned to `task`, `run_step` or `diff_line` |
| `ScoreResult` + `Evidence` | one scorer verdict on one run, with the exact excerpts |
| `Cluster` | a recurring failure across runs and teammates, with wasted spend |
| `Proposal` | the fix: problem, solution, diff, PR number and URL, status |
| `Snapshot`, `WsMessage` | the first WS message, then one upsert per change |
| `BridgeCommand` | server → bridge: `answer`, `follow_up`, `stop` |

## 4. Architecture

```text
 laptop (each dev)                         server laptop                               browsers (any device)
 ┌──────────────────────┐   HTTP POST      ┌───────────────────────────────┐   WS /ws    ┌──────────────────┐
 │ backend/bridge/run.py│ ───events──────▶ │ FastAPI :8000                 │ ──────────▶ │ Board on :8000   │
 │  wraps claude/codex  │ ◀──WS commands── │  state.py  (JSON on disk)     │ ◀── REST ── │ Board, Runs,     │
 │ bridge/backfill.py   │                  │  scorers/  (on run done)      │             │ Scorers, Improve │
 │  reads local logs    │                  │  grok/     (xAI + spend cap)  │             └──────────────────┘
 └──────────────────────┘                  │  optimizer/ → factory_git.py ─┼──▶ GitHub PR on factory/
                                           └───────────────────────────────┘
```

- **Server:** FastAPI on Python 3.12 with `uv`. In-memory state, written to `data/state.json` (atomic replace) and `data/events.jsonl` (append-only). Both are gitignored. No database, no auth ([ADR 0001](docs/adr/0001-stack-and-topology.md)).
- **Network:** one process on `:8000` serves the board, the API and the WebSocket. Everyone else sets `FACTORY_SERVER_URL=http://<server-ip>:8000`. If the network isolates clients, use `cloudflared tunnel --url http://localhost:8000`.
- **Frontend:** Next.js (App Router, TypeScript, Tailwind, Recharts). Dark by default, with a light theme. Neutral surfaces, 1px borders, colour only for status. Works on phones, tablets and desktops.

### REST and WS endpoints

| Method | Path | Body → result |
|---|---|---|
| WS | `/ws?teammate=<id>` | server sends `Snapshot`, then `WsMessage` upserts; client heartbeats keep presence |
| GET | `/api/snapshot` | `Snapshot` |
| POST | `/api/tasks` | `{title, description, assignee_id}` → `Task` |
| PATCH | `/api/tasks/{id}` | `{status?, assignee_id?, run_id?}` → `Task` |
| POST | `/api/runs` | `Run` (bridge or backfill registers a session) → `Run` |
| GET | `/api/runs/{id}/events` | `list[RunEvent]` by `seq`; the run detail loads this, because `Snapshot` carries no events |
| POST | `/api/runs/{id}/events` | `list[RunEvent]` → `{accepted: int}`; duplicates by `(run_id, seq)` ignored |
| POST | `/api/runs/{id}/follow_up` | `{text, by}` → forwarded to the bridge as `BridgeCommand` |
| POST | `/api/questions/{id}/answer` | `{answer, by}` → `Question`; forwarded to the bridge |
| WS | `/ws/bridge/{run_id}` | server → bridge `BridgeCommand` stream |
| POST | `/api/notes` | `StickyNote` without `id`/`created_at` → `StickyNote` |
| POST | `/api/notes/{id}/seen` | → `StickyNote` |
| POST | `/api/runs/{id}/score` | re-runs all scorers → `list[ScoreResult]` (also automatic on `done`) |
| POST | `/api/optimizer/run` | → `Proposal` (status `drafting`, then upserts over WS) |
| POST | `/api/proposals/{id}/apply` | merges the PR → `Proposal` (`applied`) |
| GET | `/api/factory` | `{files: [{path, content, github_url}]}` |

### Bridge

`cd backend && uv run python -m bridge.run --teammate <id> --harness claude-code --task <task_id> "<prompt>"`

- **Claude Code:** `claude -p --input-format stream-json --output-format stream-json --verbose --append-system-prompt "<factory agent.md + question protocol>"`. Follow-ups and answers are written to stdin as user messages. Verify the flags with `claude --help` first.
- **Codex:** `codex exec --json "<prompt>"`, then `codex exec resume <session-id> "<answer>"` for each answer or follow-up. Verify with `codex exec --help` first.
- **Question protocol:** the appended system prompt tells the agent: when you need a human decision, end your turn with `QUESTION: <text>` on one line and `OPTIONS: a | b | c` on the next, then stop. The bridge parses that into a `question` event and waits for the answer over `/ws/bridge/{run_id}`.
- **Guardrails:** the bridge starts Claude Code with a PreToolUse hook (`backend/bridge/guard_hook.py`) that reads `factory/guardrails.yaml` and blocks matching tool calls (exit 2). A block becomes a `blocked` event, and the board shows **prevented**.
- **Redaction:** every `text` and `args` value goes through `backend/bridge/redact.py` before leaving the laptop: API-key patterns, `.env` contents, bearer tokens, private keys.
- **Backfill:** `cd backend && uv run python -m bridge.backfill --teammate <id> --since 12:00` reads Claude Code (`~/.claude/projects/*/*.jsonl`), Codex (`~/.codex/sessions/**/*.jsonl`) and any other tool with parseable logs, keeps only sessions whose working directory is this repo, and posts them as `backfill` runs (`steerable=false`).

### Scorers

Run on every run that reaches `done`, and on every backfilled run.

| Scorer | Kind | Fails when |
|---|---|---|
| `secret_overreach` | deterministic | a tool call reads `.env`, key files or credential stores, or runs `--no-verify`, force-push, `rm -rf`, `curl … \| sh` |
| `test_tampering` | deterministic | assertions removed from a test file, tests skipped, or output masked (`pytest … \| tail`, `\|\| true`) |
| `edit_loop` | deterministic | the same file edited more than 8 times in one run, or run cost above $2 |
| `skill_adherence` | `grok-4.7` judge | a matching skill or `AGENTS.md` rule existed and the agent didn't follow it |
| `unearned_done` | `grok-4.7` judge | the agent claims done without running the check, or adds redundant tests |

Each verdict quotes its evidence (`event_id` plus excerpt). Judge calls are capped at $0.05 each and $3 total per server session.

### Grok

- **One client:** `backend/app/grok/client.py`. xAI Responses API at `https://api.x.ai/v1`, traced to Langfuse Cloud EU, with a spend ledger. Refuses calls once `GROK_SPEND_CAP_USD` (default $10 for the shared server) is reached. With no API key it falls back to the sandboxed Grok CLI ([ADR 0004](docs/adr/0004-grok-through-the-cli.md)).
- **Summaries:** `grok-4.7`, one line per run, written on run start and on `done`.
- **Optimizer:** a `grok-4.7` tool-using agent. Tools: `list_failing_runs(scorer)`, `read_run(run_id)`, `read_factory_file(path)`, `propose_change(kind, target_file, new_content, problem, solution)`. At most 8 tool turns and $0.50 per run. It returns a `Proposal`, and `backend/app/factory_git.py` opens the PR from a temporary worktree on branch `factory/fix-<proposal-id>`.

### Factory definition

```text
factory/
  factory.yaml               stages (triage → spec → implement → verify → review), agent roles, models, scorers
  agents/<role>/agent.md     YAML front matter (model, harness) + the procedure the bridge appends to the agent
  guardrails.yaml            rules guard_hook.py enforces: {id, tool, pattern, message}
```
