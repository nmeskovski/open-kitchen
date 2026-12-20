# Glossary

The project's shared language. Rules: [`docs/agents/domain.md`](docs/agents/domain.md). Use these words in code, UI copy and commits.

## Language

**Board**:
The main page: task cards in four columns (`up next`, `in progress`, `needs input`, `done`) showing who works on what, with which agent.
_Avoid_: dashboard, kanban, canvas

**Run**:
One agent session, from first prompt to done. Has a teammate, a harness and a mode.
_Avoid_: job, conversation, chat, trace (a trace is what a run produces)

**Harness**:
The coding-agent tool a run uses: Claude Code, Codex, Antigravity, T3 Code, Grok Build, OpenCode.
_Avoid_: agent (ambiguous), IDE, client

**Bridge**:
The local script ([`backend/bridge/run.py`](backend/bridge/run.py)) that wraps a Claude Code or Codex CLI, streams its steps to the server, and feeds human answers back in.
_Avoid_: agent wrapper, proxy, connector

**Steerable**:
A run the board can talk to: live through the bridge, Claude Code or Codex. Every other run is **VIEW ONLY**.
_Avoid_: interactive, controllable

**Backfill**:
Importing a teammate's earlier sessions from their local logs ([`backend/bridge/backfill.py`](backend/bridge/backfill.py)) as VIEW ONLY runs.
_Avoid_: sync, import job

**Question card**:
An agent's request for a human decision, shown with quick-reply buttons and a free-text box. Answering resumes the agent.
_Avoid_: prompt, popup, approval

**Follow-up**:
A steering message a human sends into a running steerable run.
_Avoid_: chat message, injection

**Sticky note**:
A note from one person to one developer, pinned to a task, a run step or a diff line. Never sent to the agent.
_Avoid_: comment, annotation, message

**Scorer**:
A check that judges a finished run: deterministic (code) or a `grok-4.7` judge (LLM). Produces a pass/fail with quoted evidence.
_Avoid_: eval (an eval is a suite we run on our own prompts), test, metric

**Cluster**:
One or more failing runs for the same scorer across teammates, with the spend they wasted.
_Avoid_: pattern, issue, bucket

**Optimizer**:
The `grok-4.7` agent that reads a cluster's runs and the factory files and drafts a proposal.
_Avoid_: AI fixer, auto-fix

**Proposal**:
A `PROBLEM | SOLUTION` fix to `factory/` with its unified diff and a real GitHub PR. **Approve & Apply** squash-merges the PR.
_Avoid_: suggestion, recommendation

**Factory**:
The version-controlled definition of how our agents work: [`factory/factory.yaml`](factory/factory.yaml), `factory/agents/*/agent.md`, and [`factory/guardrails.yaml`](factory/guardrails.yaml).
_Avoid_: config, settings, pipeline

**Guardrail**:
A rule in [`factory/guardrails.yaml`](factory/guardrails.yaml) that [`guard_hook.py`](backend/bridge/guard_hook.py) enforces in code before a Claude Code tool call runs.
_Avoid_: policy, prompt rule

**Prevented**:
The badge on a run whose tool call a guardrail blocked. Proof that an applied proposal works.
_Avoid_: blocked (internal event name only), denied

**Replay Mode**:
The server re-emits a recorded event stream read-only with a REPLAY badge on every page ([`backend/app/replay.py`](backend/app/replay.py)). `POST /api/replay/restart` restarts playback on demand.
_Avoid_: mock, fake demo, offline mode
