# ADR 0002. Resend steering commands after a disconnect

Accepted on 2026-12-18.

## Context

A teammate can answer a question while the bridge is offline. Even when the
WebSocket send succeeds, the answer may still be in the server's network
buffer when the connection drops. The board has already closed the question.
Asking the teammate to answer again would lose the original decision.

## Decision

Use at-least-once delivery for answers and follow-ups. The
[store](../../backend/app/state.py) saves pending commands with the board state.
Each command has a stable [ID](../../backend/app/schemas.py).
The [bridge connection](../../backend/app/ws.py) sends the queue in order.
A reconnect resets the send position. A server restart also restores pending
commands with the send position at zero.

The store treats a new prompt, answer, follow-up, assistant message or tool
call as evidence that the agent acted. It retires the commands already sent
for that run. A duplicate event has no effect. A done event can belong to
the preceding turn, so it leaves the queue intact.

## Consequences

The bridge must ignore each ID it has already passed to the harness.
A reconnect before the next event can deliver the same answer twice.

The server infers receipt for the whole sent prefix. It has no acknowledgement
for an individual command. A late event from earlier work can therefore
retire a command prematurely. Use explicit acknowledgements if the bridge
needs independent confirmation of concurrent follow-ups.

The [server tests](../../backend/tests/test_server.py) cover reconnects,
retries and the order of events.
