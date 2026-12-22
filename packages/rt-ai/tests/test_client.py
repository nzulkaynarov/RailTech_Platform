"""Клиент шлюза: паспорт в теле, ретраи, маска с возвратом значений, разбор ответа (ADR-0035, срез ИИ-2)."""

import json
import time
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest

from rt_ai.client import COST_HEADER, GatewayClient, GatewayConfig
from rt_ai.passport import Author, Passport, PassportError, PromptRef, RecordRef

SCHEMA_FILE = Path(__file__).resolve().parents[2] / "contracts" / "ai" / "call-passport.schema.json"
ANSWER_SCHEMA = {"type": "object", "properties": {"subject": {"type": "string"}}}


def passport(**over: Any) -> Passport:
    base: dict[str, Any] = {
        "system": "eds",
        "function": "letter_intake",
        "model_alias": "intake-model",
        "prompt": PromptRef("letter_intake", "abc123"),
        "session_id": "s-1",
        "trace_id": "t-1",
        "author": Author("employee", id="42"),
        "record": RecordRef("letter", "L-1"),
        "pii_policy": "business",
    }
    base.update(over)
    return Passport(**base)


def reply(content: str, status: int = 200, **extra: Any) -> httpx.Response:
    return httpx.Response(
        status,
        json={"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
        headers={COST_HEADER: "0.001"},
        **extra,
    )


def client(handler: Any, retries: int = 1) -> GatewayClient:
    config = GatewayConfig("http://gw:4000/", "sk-test", timeout_s=5, retries=retries, retry_backoff_s=0)
    return GatewayClient(config, transport=httpx.MockTransport(handler), sync_transport=httpx.MockTransport(handler))


async def test_request_carries_full_passport_alias_and_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply('{"subject": "ok"}')

    result = await client(handler).call_json(
        passport(), system="SYS", user_content="hello", schema=ANSWER_SCHEMA, max_tokens=50
    )
    assert result.status == "ok" and result.data == {"subject": "ok"}
    assert (result.usage.input_tokens, result.usage.output_tokens, str(result.usage.cost_usd)) == (3, 2, "0.001")
    request = seen[0]
    assert str(request.url) == "http://gw:4000/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test"
    body = json.loads(request.content)
    assert body["model"] == "intake-model"  # алиас, не имя модели провайдера
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(body["metadata"]["passport"])


@pytest.mark.parametrize("system", ["crm", "erp", "eds"])
def test_every_system_passport_matches_the_contract_schema(system: str) -> None:
    functions = {"crm": "dialog", "erp": "intake", "eds": "letter_draft"}
    built = passport(system=system, function=functions[system], author=Author("system_rule", rule="nightly-check"))
    jsonschema.Draft202012Validator(json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))).validate(built.as_metadata())


@pytest.mark.parametrize(
    "over",
    [
        {"session_id": ""},
        {"trace_id": ""},
        {"system": "bank"},
        {"pii_policy": "loose"},
        {"author": Author("employee")},
        {"author": Author("system_rule", id="42")},
        {"record": RecordRef("letter", "")},
        {"record": RecordRef("mystery", "1")},
        {"prompt": PromptRef("p", "")},
    ],
)
def test_incomplete_passport_is_a_code_error(over: dict[str, Any]) -> None:
    with pytest.raises(PassportError):
        passport(**over)


async def test_personal_data_is_masked_before_the_model_and_restored_in_the_answer() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        text = body["messages"][1]["content"][0]["text"]
        token = text.split("№ ")[1].split(" ")[0]
        return reply(json.dumps({"subject": f"Письмо {token}"}, ensure_ascii=False))

    result = await client(handler).call_json(
        passport(),
        system="SYS",
        user_content=[
            {"type": "text", "text": "Паспорт № AA1234567 просит ответ"},
            {"type": "image_url", "image_url": {"url": "data:x"}},
        ],
        schema=ANSWER_SCHEMA,
        max_tokens=50,
    )
    sent = json.dumps(bodies[0], ensure_ascii=False)
    assert "AA1234567" not in sent and "[passport-1]" in sent
    assert result.data == {"subject": "Письмо AA1234567"}  # значение вернулось локально
    assert bodies[0]["messages"][1]["content"][1]["image_url"]["url"] == "data:x"


async def test_strict_policy_hides_email_and_not_applicable_leaves_text() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return reply("{}")

    c = client(handler)
    await c.call_json(passport(pii_policy="strict"), system="S", user_content="a@b.org", schema={}, max_tokens=5)
    await c.call_json(
        passport(pii_policy="not_applicable"), system="S", user_content="a@b.org", schema={}, max_tokens=5
    )
    assert bodies[0]["messages"][1]["content"] == "[email-1]"
    assert bodies[1]["messages"][1]["content"] == "a@b.org"


async def test_retries_connect_failures_and_gateway_5xx_but_not_other_errors() -> None:
    calls: list[int] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("down")
        if len(calls) == 2:
            return httpx.Response(503, json={"error": {"type": "overloaded"}})
        return reply('{"subject": "x"}')

    ok = await client(flaky, retries=2).call_json(passport(), system="S", user_content="t", schema={}, max_tokens=5)
    assert ok.status == "ok" and len(calls) == 3

    calls.clear()

    def bad_request(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(422, json={"error": {"type": "passport_incomplete"}})

    failed = await client(bad_request, retries=2).call_json(
        passport(), system="S", user_content="t", schema={}, max_tokens=5
    )
    assert (failed.status, failed.error_code, len(calls)) == ("error", "http_422", 1)


async def test_read_timeout_is_not_retried_and_connect_failure_gives_unavailable() -> None:
    calls: list[int] = []

    def slow(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    result = await client(slow, retries=3).call_json(passport(), system="S", user_content="t", schema={}, max_tokens=5)
    assert (result.status, result.error_code, len(calls)) == ("error", "unavailable", 1)

    calls.clear()

    def down(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("down")

    result = await client(down, retries=2).call_json(passport(), system="S", user_content="t", schema={}, max_tokens=5)
    assert (result.status, len(calls)) == ("error", 3)


@pytest.mark.parametrize(
    ("response", "status", "code"),
    [
        (httpx.Response(400, json={"error": {"type": "budget_exceeded"}}), "budget", "http_400"),
        (httpx.Response(200, content=b"<html>"), "error", "bad_response"),
        (httpx.Response(200, json={"choices": []}), "invalid", "no_choice"),
        (httpx.Response(200, json={"choices": [{"message": {"refusal": "no"}}]}), "refusal", ""),
        (reply("not json"), "invalid", "not_json"),
        (reply("[1]"), "invalid", "not_object"),
        (reply('```json\n{"subject": "x"}\n```'), "ok", ""),
    ],
)
def test_sync_client_interprets_gateway_answers(response: httpx.Response, status: str, code: str) -> None:
    result = client(lambda request: response).call_json_sync(
        passport(), system="S", user_content="t", schema={}, max_tokens=5
    )
    assert (result.status, result.error_code) == (status, code)


async def test_all_attempts_fit_into_the_single_time_limit() -> None:
    """503 при `timeout_s=1`: повторы только в остаток времени; без повторов — ровно одна попытка."""
    calls: list[float] = []

    def busy(request: httpx.Request) -> httpx.Response:
        calls.append(time.monotonic())
        return httpx.Response(503, json={"error": {"type": "overloaded"}})

    def make(retries: int) -> GatewayClient:
        config = GatewayConfig("http://gw:4000", "k", timeout_s=1, retries=retries, retry_backoff_s=0.4)
        return GatewayClient(config, transport=httpx.MockTransport(busy))

    started = time.monotonic()
    one = await make(0).call_json(passport(), system="S", user_content="t", schema={}, max_tokens=5)
    assert (one.error_code, len(calls)) == ("http_503", 1)
    calls.clear()
    many = await make(5).call_json(passport(), system="S", user_content="t", schema={}, max_tokens=5)
    assert many.error_code == "http_503"  # итог — последний ответ шлюза, а не «недоступен»
    assert 1 < len(calls) < 6
    assert time.monotonic() - started < 1.0 + 0.2


@pytest.mark.parametrize("variant", ["[passport-1]", "[Passport-1]", "[PASSPORT_1]", "[passport_01]", "[ passport-1 ]"])
async def test_distorted_tokens_still_come_back(variant: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return reply(json.dumps({"subject": f"{variant}/КЦ", "other": ["x", {"deep": variant}]}))

    result = await client(handler).call_json(
        passport(), system="S", user_content="Исх. № KC1234567/КЦ", schema={}, max_tokens=5
    )
    assert result.data == {"subject": "KC1234567/КЦ", "other": ["x", {"deep": "KC1234567"}]}


async def test_unknown_tokens_stay_as_written() -> None:
    result = await client(lambda r: reply('{"subject": "[passport-7] [x_1]"}')).call_json(
        passport(), system="S", user_content="AA1234567", schema={}, max_tokens=5
    )
    assert result.data == {"subject": "[passport-7] [x_1]"}


async def test_literal_token_in_the_source_is_not_replaced_by_a_real_value() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return reply('{"subject": "[passport-1] и [passport-2]"}')

    result = await client(handler).call_json(
        passport(), system="S", user_content="В письме метка [passport-1], паспорт AA1234567", schema={}, max_tokens=5
    )
    assert "[passport-2]" in sent[0]["messages"][1]["content"]  # номер выдан не занятый текстом
    assert result.data == {"subject": "[passport-1] и AA1234567"}  # литерал остался, настоящее значение вернулось


async def test_keep_masked_fields_do_not_reveal_values() -> None:
    result = await client(lambda r: reply('{"summary": "пишет [email-1]", "subject": "[email-1]"}')).call_json(
        passport(pii_policy="strict"),
        system="S",
        user_content="a@b.org",
        schema={},
        max_tokens=5,
        keep_masked=frozenset({"summary"}),
    )
    assert result.data == {"summary": "пишет [email-1]", "subject": "a@b.org"}


def test_loose_tokens_keep_tolerant_forms() -> None:
    from rt_ai.client import restore_loose
    from rt_ai.masking import literal_tokens

    tokens = {"[phone-7]": "+998 90 000 00 00", "[x-0]": "zero"}
    text = "call [ PHONE_007 ] or [phone-7], [x-00], [x-0] and [mail-3]"
    assert restore_loose(text, tokens) == "call +998 90 000 00 00 or +998 90 000 00 00, zero, zero and [mail-3]"
    assert literal_tokens(text) == frozenset({"[phone-7]", "[x-0]", "[mail-3]"})


def test_loose_tokens_run_in_linear_time_on_long_zero_runs() -> None:
    from rt_ai.client import restore_loose
    from rt_ai.masking import literal_tokens

    hostile = "[A-" + "0" * 100_000 + "x"
    started = time.perf_counter()
    assert literal_tokens(hostile) == frozenset()
    assert restore_loose(hostile, {"[a-1]": "v"}) == hostile
    assert time.perf_counter() - started < 1.0
