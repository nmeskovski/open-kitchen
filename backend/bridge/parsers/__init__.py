"""Harness output and log parsers: one JSONL line in, zero or more redacted `RunEvent`s out.

Each harness module exposes `parse_line(line, run_id, seq_start) -> list[RunEvent]`. The caller
owns the sequence counter: the returned events carry `seq_start, seq_start + 1, ...`, and the
caller advances by `len(events)`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Usage:
    """Token and cost totals read from one line of harness output."""

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model: str | None = None


def event_id(run_id: str, seq: int) -> str:
    """Stable `RunEvent.id` for `(run_id, seq)`, within the 64-character `Id` limit."""
    candidate = f"{run_id}-{seq}"
    if len(candidate) <= 64:
        return candidate
    digest = hashlib.sha256(run_id.encode()).hexdigest()[:16]
    return f"{run_id[:40]}-{digest}-{seq}"
