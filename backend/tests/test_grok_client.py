"""The Grok client: cost maths, the spend cap and response parsing. No network."""

import asyncio
import json

import httpx
import openai
import pytest
from openai.types.responses import Response

from app.grok import client


def make_response(text="ok", tool_calls=(), tokens_in=1000, cached=400, tokens_out=200, model="grok-4.3"):
    output = []
    if text:
        output.append(
            {
                "type": "message",
                "id": "m1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        )
    for i, (name, args) in enumerate(tool_calls):
        output.append(
            {
                "type": "function_call",
                "id": f"f{i}",
                "call_id": f"call_{i}",
                "name": name,
                "arguments": json.dumps(args),
                "status": "completed",
            }
        )
    return Response.model_validate(
        {
            "id": "resp_1",
            "created_at": 0,
            "model": model,
            "object": "response",
            "parallel_tool_calls": False,
            "tool_choice": "auto",
            "tools": [],
            "output": output,
            "usage": {
                "input_tokens": tokens_in,
                "output_tokens": tokens_out,
                "total_tokens": tokens_in + tokens_out,
                "input_tokens_details": {"cached_tokens": cached, "cache_write_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 0},
            },
        }
    )


class FakeSdk:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.responses = self

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "_ledger", client.Ledger(tmp_path / "spend.jsonl", cap_usd=1.0))
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)

    def install(response):
        sdk = FakeSdk(response)
        monkeypatch.setattr(client, "_sdk", sdk)
        return sdk

    return install


def test_cost_uses_cached_and_output_prices():
    # grok-4.7: 600 fresh * $2 + 400 cached * $0.50 + 200 out * $6, per 1M
    assert client.cost_usd("grok-4.7", 1000, 400, 200) == pytest.approx((1200 + 200 + 1200) / 1e6)


async def test_respond_parses_text_tool_calls_and_records_spend(fresh, tmp_path):
    sdk = fresh(make_response(text="ok", tool_calls=[("read_run", {"run_id": "r1"})]))
    result = await client.respond("grok-4.3", "say ok", max_usd=0.01, purpose="smoke")

    assert result.text == "ok"
    assert result.tool_calls[0].name == "read_run"
    assert json.loads(result.tool_calls[0].arguments) == {"run_id": "r1"}
    assert result.cost_usd == pytest.approx(client.cost_usd("grok-4.3", 1000, 400, 200))
    assert client.current_spend_usd() == pytest.approx(result.cost_usd)
    assert client.ledger().reserved_usd == 0
    saved = [json.loads(line) for line in (tmp_path / "spend.jsonl").read_text().splitlines()]
    assert saved[0]["cost_usd"] == pytest.approx(result.cost_usd)
    assert saved[0]["purpose"] == "smoke"
    # the per-call budget becomes a hard output-token cap
    assert 0 < sdk.calls[0]["max_output_tokens"] <= 0.01 * 1e6 / 2.50


async def test_json_schema_is_sent_as_strict_structured_output(fresh):
    sdk = fresh(make_response(text="{}"))
    await client.respond("grok-4.7", "judge", max_usd=0.05, json_schema={"name": "v", "schema": {}})
    expected = {"type": "json_schema", "strict": True, "name": "v", "schema": {}}
    assert sdk.calls[0]["text"] == {"format": expected}


async def test_cap_refuses_a_call_that_could_pass_it(fresh):
    sdk = fresh(make_response())
    client.ledger().calls.append({"cost_usd": 0.98})
    with pytest.raises(client.SpendCapReached):
        await client.respond("grok-4.3", "hi", max_usd=0.05)
    assert sdk.calls == []


async def test_any_failure_after_sending_is_booked_and_releases_its_reservation(fresh):
    sdk = fresh(None)

    async def boom(**kwargs):
        raise TypeError("unexpected reply shape")

    sdk.create = boom
    with pytest.raises(client.GrokCallFailed):
        await client.respond("grok-4.3", "hi", max_usd=0.05)
    assert client.ledger().reserved_usd == 0
    assert client.current_spend_usd() == pytest.approx(0.05)


async def test_a_refused_request_is_not_booked(fresh):
    sdk = fresh(None)
    request = httpx.Request("POST", client.XAI_BASE_URL)

    async def rate_limited(**kwargs):
        raise openai.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)

    sdk.create = rate_limited
    with pytest.raises(openai.RateLimitError):
        await client.respond("grok-4.3", "hi", max_usd=0.05)
    assert client.current_spend_usd() == 0 and client.ledger().reserved_usd == 0


async def test_timed_out_call_is_counted_at_its_full_budget(fresh):
    sdk = fresh(None)

    async def timeout(**kwargs):
        raise openai.APITimeoutError(request=httpx.Request("POST", client.XAI_BASE_URL))

    sdk.create = timeout
    with pytest.raises(client.GrokCallFailed) as failed:
        await client.respond("grok-4.3", "hi", max_usd=0.05)
    assert isinstance(failed.value.__cause__, openai.APITimeoutError)
    assert failed.value.cost_usd == pytest.approx(0.05)
    assert client.current_spend_usd() == pytest.approx(0.05)
    assert client.ledger().calls[0]["error"] == "APITimeoutError"


async def test_langfuse_name_only_sent_when_langfuse_is_really_on(fresh, monkeypatch):
    sdk = fresh(make_response())
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    await client.respond("grok-4.3", "hi", max_usd=0.01)
    assert "name" not in sdk.calls[0]  # the plain OpenAI SDK would reject it


async def test_prompt_too_big_for_the_budget_is_refused_before_any_call(fresh):
    sdk = fresh(make_response())
    with pytest.raises(client.BudgetTooSmall):
        await client.respond("grok-4.7", "x" * 100_000, max_usd=0.05)
    assert sdk.calls == [] and client.ledger().reserved_usd == 0


async def test_reply_without_usage_is_booked_at_its_full_budget(fresh):
    response = make_response()
    response.usage = None
    fresh(response)
    with pytest.raises(client.GrokCallFailed):
        await client.respond("grok-4.3", "hi", max_usd=0.02)
    assert client.current_spend_usd() == pytest.approx(0.02)


async def test_cancelled_call_is_booked_at_its_full_budget(fresh):
    sdk = fresh(None)

    async def hang(**kwargs):
        await asyncio.sleep(10)

    sdk.create = hang
    task = asyncio.create_task(client.respond("grok-4.3", "hi", max_usd=0.02))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client.current_spend_usd() == pytest.approx(0.02)
    assert client.ledger().reserved_usd == 0


def test_non_ascii_text_is_estimated_by_characters_not_json_escapes():
    # 4,800 Cyrillic letters count as 4,800 tokens (not 6 escape characters each): fits $0.01
    assert client._max_output_tokens("grok-4.3", ["проверка " * 600], 0, 0.01) > 1000
    # and CJK, ~1 token per character, is never counted at 2 characters per token
    assert client._max_output_tokens("grok-4.3", ["测" * 8000], 0, 0.02) < (0.02 - 8000 * 1.25e-6) / 2.5e-6


def test_prompts_of_200k_tokens_or_more_cost_double():
    assert client.cost_usd("grok-4.7", 200_000, 0, 0) == pytest.approx(0.80)
    assert client.cost_usd("grok-4.7", 199_999, 0, 0) == pytest.approx(0.399998)


async def test_rejects_any_other_model(fresh):
    with pytest.raises(ValueError):
        await client.respond("grok-build-0.1", "hi", max_usd=0.01)  # type: ignore[arg-type]


def test_ledger_survives_a_restart_and_skips_a_torn_line(tmp_path):
    path = tmp_path / "spend.jsonl"
    path.write_text('{"cost_usd": 0.25}\n{"cost_usd": 0.5}\n{"cost_us', encoding="utf-8")
    assert client.Ledger(path, cap_usd=10).spent_usd == pytest.approx(0.75)


async def test_two_processes_in_one_checkout_count_each_other(tmp_path):
    path = tmp_path / "spend.jsonl"
    server, script = client.Ledger(path, cap_usd=1.0), client.Ledger(path, cap_usd=1.0)
    await script.reserve(0.6)
    await script.settle(0.6, {"cost_usd": 0.6})
    with pytest.raises(client.SpendCapReached):
        await server.reserve(0.5)  # the server sees the script's $0.60
    await server.reserve(0.3)
    await server.settle(0.3, {"cost_usd": 0.3})
    assert client.Ledger(path, cap_usd=1.0).spent_usd == pytest.approx(0.9)


async def test_a_failed_ledger_write_keeps_the_result_and_the_count(tmp_path, monkeypatch):
    book = client.Ledger(tmp_path / "spend.jsonl", cap_usd=1.0)

    def locked(*args, **kwargs):
        raise PermissionError("file is locked")

    monkeypatch.setattr(type(book.path), "open", locked)
    await book.reserve(0.2)
    await book.settle(0.2, {"cost_usd": 0.2})  # no exception
    await book.reserve(0.1)  # re-reads the (missing) file, keeps the unsaved call
    assert book.spent_usd == pytest.approx(0.2)
