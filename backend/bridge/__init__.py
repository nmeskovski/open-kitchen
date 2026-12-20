"""The agent bridge: wraps a local Claude Code or Codex CLI and streams its steps to the board.

- `bridge.run`: live, steerable runs (`python -m bridge.run`).
- `bridge.backfill`: imports earlier local sessions as view-only runs (`python -m bridge.backfill`).
- `bridge.parsers`: one JSONL line of a harness's output or log -> `RunEvent`s.
- `bridge.redact`: every `text` and `args` value passes through it before leaving the laptop.
- `bridge.guard_hook`: Claude Code PreToolUse hook that enforces `factory/guardrails.yaml`.
- `bridge.client`: HTTP and WS calls to the board server.
"""
