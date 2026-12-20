# ADR 0001: Next.js + FastAPI, JSON on disk, one server on the LAN

Date: 2026-12-18 · Status: accepted

## Context

The first version had to work without hosting. The board must sync live across laptops, steer real coding agents running on other laptops, and survive flaky Wi-Fi. A reader should be able to run it in two commands.

## Decision

- **Frontend:** Next.js (App Router, TypeScript, Tailwind, Recharts) on `:3000`. Types are generated from the server's OpenAPI document.
- **Server:** FastAPI on Python 3.12 with `uv`, on `:8000`. One WebSocket for browsers, one per bridged run for steering commands.
- **State:** in memory, persisted to `data/state.json` and `data/events.jsonl`. No database, no auth.
- **Topology:** the server runs on one laptop and listens on the LAN. A Cloudflare quick tunnel is the fallback.
- **Agents:** a local Python bridge wraps Claude Code and Codex CLIs in their two-way JSON modes. Other tools are imported read-only from their session logs.
- **LLM:** xAI Responses API (`grok-4.7`, `grok-4.3`) through one client with a hard spend cap, traced to Langfuse Cloud EU.

## Consequences

- One process owns all state, so there are no write conflicts, and a crash loses at most the last unsaved write. Event ingest is idempotent, so a bridge can safely resend.
- No auth: anyone on the LAN can steer an agent. Acceptable on a trusted network; the README says so.
- Steering depends on the CLIs' headless flags, which change often. The bridge verifies them at start and fails loudly.
- Replacing JSON with Postgres or adding auth later touches only `backend/app/state.py` and the WS handshake.
