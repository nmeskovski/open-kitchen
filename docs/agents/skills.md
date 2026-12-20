# Skills catalog

Why each vendored skill is here. Skills live in `.claude/skills/`. Claude Code and the Grok Build desktop app read that folder directly; Grok Build's terminal UI reads it through the `.grok/skills` symlink. Pins and sources: `.claude/skills.lock`; re-vendor with `scripts/sync-skills.sh`. Skills marked *manual* only run when invoked by name (`/name`), so they cost no context until used.

## Workflow: idea → shipped change

| Stage | Skill | What it gives us |
|---|---|---|
| Align | `grill-me` *(manual)* → `grilling` | Interview in rounds over a design tree until every decision is settled. Use this first, before any plan. |
| Align + record | `grill-with-docs` *(manual)* → `domain-modeling` | Same interview, and writes `GLOSSARY.md` terms and `docs/adr/` decisions as they settle. Use when the domain is fuzzy. |
| Plan big | `wayfinder` *(manual)* | Turns a goal too big for one session into a map of decision tickets on GitHub Issues, resolved one by one. |
| Spec | `to-spec` *(manual)*, `to-tickets` *(manual)* | Conversation → spec issue → tracer-bullet tickets with blocking edges. |
| Design | `architect` *(manual)*, `codebase-design`, `principle-*` *(manual)* | Sketch types, signatures and module seams before code. Deep modules. Principles: model the domain, boundary discipline, type-system discipline, idempotent operations. |
| Build | `implement`, `implement-spec` *(manual)*, `tdd`, `property-based-testing` | Ticket → code, test-first at agreed seams. Property tests for parsers, serialisers, numeric code and invariants. |
| Prototype | `prototype` | Throwaway code that answers one question, on its own branch. |
| Debug | `diagnosing-bugs`, `principle-fix-root-causes` | Reproduce → hypothesise → instrument → fix at the root. |
| Verify | `principle-prove-it-works`, `blast-radius` *(manual)*, `benchmark-checklist` *(manual)* | Check the real artifact, find what a change breaks elsewhere, vet measured numbers. |
| Review | built-in `/code-review`, `differential-review`, `interrogate` *(manual)*, `no-comments` *(manual)* | Correctness review, security review of diffs (Trail of Bits), adversarial review panel, comment cleanup. |
| Ship | `pr` | PR bodies that brief the reviewer. |
| Present | `deck` (project-local), `startup-pitch` | Offline HTML slides plus PDF with layout, network and number checks; pitch scripts and Q&A prep. |
| Close | `handoff` (project-local) | Rewrites `HANDOFF.md`, archives finished work to `HANDOFF-DONE.md`. |

## PR lifecycle (tstack)

From Theo Browne's tstack. Each skill runs when you say its trigger phrase. None of them merges. They stop at a PR that is ready for a human to merge.

| Say | Skill | What it does |
|---|---|---|
| "full stop" | `full-stop` | Finishes a change end to end: proves it, opens the PR, babysits CI and review bots, and stops when the PR is green and mergeable. It never merges or turns on auto-merge. Use it as the default way to finish a task. |
| "council" | `council` | Three read-only reviewers from three providers score the change out of 10, and the loop repeats until they are satisfied. In T3 Code it runs through `delegate_task`. Name the models when you call it, e.g. "council with Claude Opus, GPT and Grok"; otherwise it picks one flagship model from each of three providers. It writes the score table into the PR description. |
| "take over" | `takeover` | Finishes another person's or agent's PR, branch or thread and keeps their authorship and co-author credit. |
| "modernize" | `modernize` | Rebases an old PR and decides whether it should still exist: `MODERNIZE`, `REWORK` or `CLOSE`. It closes nothing without asking. |
| "catch up" | `catch-up` | Gets you back into an old thread. It either drops the work (closes this thread's own PRs and cleans up) or rebases it and summarises where it stands. It never closes a teammate's PR. |

Helpers that the skills above call: `babysit-pr` (CI and review watching; outside T3 Code, `scripts/pr-wait` needs a Unix shell because it imports `fcntl`), `file-pr` (concise PR body), `leaving-pr-comments` (prefixes agent comments with a 🤖 note). `file-pr` and `pr` overlap: `pr` stays the default for PRs you open by hand.

These skills rebase with `git push --force-with-lease`. `.claude/settings.json` asks before each one, and a plain `--force` stays denied.

## Rigor mode

`poteto-mode` *(manual)* is pstack's umbrella: it matches the task to one of 22 playbooks (bug fix, feature, refactor, prototype, autonomous run, opening a PR, and more) and routes to the skills above. Use it for anything that needs rigor or will run unattended. `poteto-help` explains which skill fits. Also from pstack:

- `swarm` and `arena`: parallel workers and bake-offs.
- `figure-it-out` and `show-me-your-work`: large or unattended work with a decision log.
- `correct`: turns a repeated agent mistake into a lint, type or test.
- `reflect`: routes session learnings into skill edits.
- `how`, `why`, `reframe`, `sharpen`, `in-your-own-words`: explaining and sharpening.

## Cross-cutting

| Skill | Why |
|---|---|
| `research` | Background agent researches primary sources and writes a cited note into `docs/research/`. |
| `llm-evaluation` | Evals for any LLM feature before a prompt or model change. |
| `to-questionnaire` | Turns an open decision into a questionnaire for someone else (user interviews, expert questions). |
| `uv`, `ruff` | Astral's official guides for the default Python toolchain. |
| `wizard` | Scripts the steps only a human can do (API keys, CI secrets, dashboards). |
| `writing-for-agents`, `technical-writing`, `unslop` | Writing CLAUDE.md and skills; docs, ADRs and PR text; removing AI tells from anything a human reads. |
| `setup-matt-pocock-skills` *(manual)* | Already applied (GitHub Issues, single-context domain docs). Rerun only to switch issue tracker. |

## Subagents (`.claude/agents/`)

- `poteto-agent`: the delegate that `poteto-mode` spawns. Patched by `sync-skills.sh` so it works in Claude Code.
- `comment-sicko`: spawned by `no-comments`.

## Optional packs (commented out in `skills.lock`)

Turn one on by uncommenting its lines, running `scripts/sync-skills.sh`, and adding its row above.

| Pack | Skills | Turn on when |
|---|---|---|
| Personal data | `gdpr-compliant` | The product processes personal data of EU residents. |
| Startup discovery | `market-research-reports`, `startup-design`, `startup-competitors`, `startup-positioning` | Market sizing, lean canvas, competitor cards, positioning. |

## Deferred: vendor once the stack is chosen

| Candidate | Source (pin at vendoring time) | Trigger |
|---|---|---|
| `fastapi` skill | fastapi/fastapi `.agents/skills/fastapi` (MIT) | FastAPI backend chosen |
| `ty` | astral-sh/agent-plugins `plugins/astral/skills/ty` | ty adopted as type checker |
| `supabase-postgres-best-practices` | supabase/agent-skills (MIT) | Postgres chosen |
| `shadcn`, `react-best-practices` | shadcn-ui/ui `skills/shadcn` (MIT); vercel-labs/agent-skills (license unclear) | Next.js web app |
| `rag-implementation`, `hybrid-search-implementation` | wshobson/agents (MIT) | Retrieval over a corpus |
| `security-threat-model` | openai/skills `.curated` (license unverified) | Before the first real user data |
| `typescript-best-practices`, `create-verification-skill` | pstack | TS code exists; app runnable end to end |

## Considered and rejected

- **Matt Pocock `code-review`:** collides with the built-in `/code-review`, which `implement` and `tdd` reach instead.
- **Matt Pocock `handoff`:** replaced by the project `handoff`, which writes state to the repo instead of `$TMPDIR`.
- **pstack `tdd`, `teach`:** name collisions with Matt's skills; kept Matt's `tdd`.
- **pstack `statechart`:** TLA+/Lean tooling, 4.5 MB of scripts.
- **obra/superpowers, addyosmani/agent-skills, humanlayer, affaan-m/ECC:** overlap Matt + pstack. Patterns adopted instead: deny lists, `--no-verify` block, protected config.
- **garrytan/gstack `office-hours`:** needs gstack's own `bin/` runtime, which includes telemetry code.
- **Remote-processing skills** (cloud OCR APIs, browser-harness, caveman-cloud gateway, claude-mem analytics): send data or prompts to third parties.
- **ruflo, rea, open-claude-code, free-code, oh-my-openagent:** curl-pipe-bash installers, decompiled or guardrail-stripped code, or non-OSI licences.
