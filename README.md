# Imploa Factory

**See what every AI coding agent on your team is doing, answer its questions from any device, and stop it from making the same mistake twice.**

[Try the live preview](https://nmeskovski.github.io/open-kitchen/) (sample data, works on your phone) · [How it works](#how-it-works) · [Run it](#run-it)

![The board in dark mode: one agent asks where the Apple Pay button should go, others are working or done](docs/images/board.png)

## Why

Coding agents work in private terminals. Your teammates can't see what they are doing, can't help when they get stuck, and can't stop the next agent from repeating the last one's mistake.

A restaurant with an open kitchen hides nothing: you see every cook at work, and a clean kitchen makes good food. This repo is the open kitchen for your agents.

## What you can do

- **See everyone's agents on one board.** Claude Code and Codex sessions show up live, in plain English: what is running, what is done, what is stuck.
- **Answer from anywhere.** When an agent has a question, anyone on the team picks an answer in the browser. The agent on your teammate's laptop carries on.
- **Leave notes for people.** Pin a sticky note to a task, a step or a line of code. Agents never see it.
- **Check the work.** Every finished session goes through five quality checks: three in code, two by Grok.
- **Fix the cause.** When a mistake keeps coming back, Grok writes a fix to your team's playbook and opens a pull request. You approve it.
- **Block the repeat.** An approved safety rule stops the next matching Claude Code command before it runs.

| Grok proposes a fix, a person approves it | The next agent tries the same thing and is stopped |
| --- | --- |
| ![Auto-Fixes page with the problem, the proposed safety rule and an approve button](docs/images/auto-fix.png) | ![Board with a green Prevented badge on the clean-up task](docs/images/prevented.png) |

<details>
<summary>On a phone</summary>

<img src="docs/images/phone-board.png" alt="The board on a phone, with the open question first" width="320">

</details>

The screenshots and the live preview use invented sample data for an online store.

## How it works

```mermaid
flowchart LR
    agents["Agents on each laptop"] -->|"live steps, secrets removed"| board["Shared board"]
    board -->|"answers and messages"| agents
    board --> checks["Quality checks"]
    checks -->|"repeated mistake"| grok["Grok writes a fix"]
    grok -->|"pull request"| person["A person approves"]
    person -->|"new safety rule"| agents
```

| Part | What it does | Where |
| --- | --- | --- |
| Bridge | Runs Claude Code or Codex on a laptop and connects it to the board | [`backend/bridge/`](backend/bridge) |
| Server | One FastAPI process with REST, WebSocket and the web app | [`backend/app/`](backend/app) |
| Board | Next.js, dark and light, from phone to desktop | [`frontend/`](frontend) |
| Playbook | The instructions and safety rules your agents follow, kept in Git | [`factory/`](factory) |

Secrets, emails and home folder paths are removed on the laptop, before anything is sent ([`redact.py`](backend/bridge/redact.py)).

## Run it

You need [uv](https://docs.astral.sh/uv/), Node.js 22 and [pnpm](https://pnpm.io/).

**Look around with sample data:**

```bash
cd frontend
pnpm install
NEXT_PUBLIC_API_URL=fixtures pnpm dev
```

Open <http://localhost:3000>.

**Run it for your team:**

```bash
cp .env.example .env
./scripts/start.sh --build
```

Open `http://<your-ip>:8000`. Set who is on the board with `FACTORY_TEAM` in `.env`:

```bash
FACTORY_TEAM="ana:Ana:Backend, ben:Ben:Design"
```

Grok features need `XAI_API_KEY` in `.env`. On macOS they also work with a signed-in `grok` CLI instead.

**Connect an agent** from any laptop on the same network. Clone this repo there too, and point `--cwd` at the project the agent should work on:

```bash
cd backend
export FACTORY_SERVER_URL=http://<server-ip>:8000
uv run python -m bridge.run --teammate ana --harness claude-code --cwd ~/code/my-app "Add a dark mode toggle"
```

Import earlier sessions with `uv run python -m bridge.backfill --teammate ana --since 09:00 --repo ~/code/my-app --dry-run`. Remove `--dry-run` to send them.

## Good to know

- **There is no login yet.** Anyone who can reach the server can message your agents, so run it on a network you trust.
- **Blocking works for Claude Code only.** Codex sessions can be watched and answered, but not blocked.
- **Grok costs money.** API spend is capped by `GROK_SPEND_CAP_USD`.

## Development

```bash
cd backend && uv sync && uv run ruff check . && uv run pytest -q
cd frontend && pnpm tsc --noEmit && pnpm lint && pnpm build
```

Start with [`SPEC.md`](SPEC.md) for the product and data contract, [`GLOSSARY.md`](GLOSSARY.md) for the terms, and [`docs/adr/`](docs/adr) for the decisions. Coding agents read [`AGENTS.md`](AGENTS.md).

## About

Created and led by [Nikola Meshkovski](https://github.com/nmeskovski). It started with a team at the Grok Build Hackathon Vienna in December 2026 and is being developed further. "Imploa Factory" is a working name.

[MIT license](LICENSE)
