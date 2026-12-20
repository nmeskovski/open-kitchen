# ADR 0004. Call Grok through the sandboxed Grok Build CLI when no API key is set

Accepted on 2026-12-18.

## Context

Many developers have a Grok Build account but no xAI API key.
Without `XAI_API_KEY`, the server cannot produce run summaries, run the two `grok-4.7`
judges, or run the optimizer loop.

The official `grok` Build CLI (`grok 2.0.21`) is installed and signed in on the server
laptop, offers `grok-4.7` (not `grok-4.3`), supports `--prompt-file` and
`--output-format json`, and returns token usage per call. However, `grok` is a coding
agent whose built-in tools cannot be stripped with `--tools ""`, and every prompt we
send contains transcripts written by other coding agents.

## Decision

Add a sandboxed CLI transport in
[cli_transport.py](../../backend/app/grok/cli_transport.py) behind `_make_sdk()` in
[client.py](../../backend/app/grok/client.py), so `client.respond()`, the judges, and
the optimizer stay unchanged:

- **Transport selection.** `_make_sdk()` uses the xAI Responses API whenever
  `XAI_API_KEY` is set. Otherwise it looks for `grok` on `PATH` and in `~/.local/bin`
  and uses `GrokCliClient`. If neither is available, it raises a `RuntimeError` naming
  both options before reserving any spend. Under `pytest`, auto-discovery is disabled
  unless `GROK_CLI_BIN` is explicitly set so tests never invoke the real binary.
- **Model.** The CLI only serves `grok-4.7`. `GrokCliClient` rejects any other model
  instead of switching silently. [summarize.py](../../backend/app/grok/summarize.py)
  moves from `grok-4.3` to `grok-4.7`, raises `MAX_USD` from `$0.01` to `$0.03`, and
  drops `reasoning={"effort": "none"}`.
- **Containment.** Every CLI call runs through `/usr/bin/sandbox-exec` (never
  unsandboxed; if `sandbox-exec` is absent, startup fails loudly) with a Seatbelt
  profile that denies all reads and writes under the real `$HOME` except read/write on
  `$HOME/.grok` and read-only on `$HOME/.local`. Each call gets a fresh, empty
  working directory and a fresh, empty `HOME` (both deleted afterwards), an environment
  limited to `PATH=/usr/bin:/bin`, `HOME`, and `GROK_HOME`, `--max-turns 1`,
  `--permission-mode dontAsk`, `--disable-web-search`, `--no-subagents`, `--no-memory`,
  `--no-plan`, and `--deny` rules for `Read`, `Read(**)`, `Bash`, `Edit`, `Write`,
  `Grep`, `Glob`, and `MCPTool`. Because macOS Seatbelt does not allow nested
  `sandbox_init`, the inner flag is `--sandbox disabled` while our outer `sandbox-exec`
  profile enforces the kernel sandbox. A 75-second timeout (and task cancellation)
  kills the entire process group.
- **Responses API mapping.** `instructions` goes first in the prompt. `text.format`
  (JSON schema for judges) appends the schema to the prompt and strips code fences on
  return; `judge.py` still validates the parsed JSON strictly. `tools` (optimizer)
  describes the custom tools in the prompt, asks for a single
  `{"name": ..., "arguments": {...}}` JSON object, and returns it as a `function_call`
  item. `previous_response_id` replays the in-memory conversation history (bounded to
  64 conversations). Token accounting adds `cache_read_input_tokens` back into
  `input_tokens` and reports it under `input_tokens_details.cached_tokens` so
  `client._parse()` computes list-price cost accurately.

## Consequences

- **What the spend cap cannot guarantee over the CLI.** The `grok` CLI has no
  `max_output_tokens` flag, so a single call's output length is bounded only by the
  75-second process-group timeout rather than a hard token cap. The global ledger in
  `client.py` still reserves `max_usd` before each call, books list-price equivalent
  usage (or `max_usd` on failure/timeout), and blocks calls past `GROK_SPEND_CAP_USD`.
- **Account quota and overhead.** Each CLI call carries roughly 13,000 base prompt
  tokens (partially cached) and counts against the signed-in Grok Build account's
  weekly quota rather than an API balance.
- **Host dependency.** Requiring macOS `sandbox-exec` means the CLI fallback runs only
  on macOS; Linux and CI hosts must supply `XAI_API_KEY` (or run mocked tests).
- **No retries inside the adapter.** Errors raise immediately so `client.respond()`
  records failed calls as `GrokCallFailed` without silently double-spending.
