"""Live smoke test: one tiny grok-4.3 call through the client, spend recorded.

`cd backend && uv run python -m app.grok.smoke`  (costs well under $0.01)
"""

from __future__ import annotations

import asyncio

from app.grok.client import current_spend_usd, respond


async def main() -> None:
    result = await respond("grok-4.3", "Reply with the single word: ok", max_usd=0.01, purpose="smoke")
    print(f"text={result.text!r} tokens_in={result.tokens_in} tokens_out={result.tokens_out}")
    print(f"call_usd={result.cost_usd:.6f} total_spend_usd={current_spend_usd():.6f}")
    try:
        from langfuse import get_client

        get_client().flush()
    except Exception as exc:  # tracing is optional; the call itself already succeeded
        print(f"langfuse flush skipped: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
