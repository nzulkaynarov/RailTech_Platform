"""Вызовы моделей CRM через клиент `rt-ai` (ADR-0035): паспорт, маска, таймаут, отказ шлюза."""

import json
from pathlib import Path
from typing import Any

import httpx
import jsonschema  # type: ignore[import-untyped]
import pytest
from rt_ai.passport import Author, PromptRef, RecordRef

from app.agents.llm import ChatModel, LlmUnavailableError
from app.integrations.ai_scope import ai_scope, current_trace_id, employee
from app.integrations.litellm import (
    Embedder,
    GatewayConnectionError,
    GatewayRefusedError,
    GatewayTimeoutError,
)
from app.integrations.llm_usage import FEATURE_BY_PURPOSE, Purpose, lead_scope
from app.services import models_status
from tests.gateway_proxy import Proxy, chat_answer, refusal

SCHEMA = json.loads(
    Path(__file__)
    .parents[6]
    .joinpath("packages/contracts/ai/call-passport.schema.json")
    .read_text(encoding="utf-8")
)
PASSPORT_TEXT = "паспорт AA1234567"


def passport(body: dict[str, Any]) -> dict[str, Any]:
    """Паспорт запроса, проверенный той же схемой, по которой его проверяет шлюз."""
    value: dict[str, Any] = body["metadata"]["passport"]
    jsonschema.Draft202012Validator(SCHEMA).validate(value)
    return value


@pytest.mark.parametrize(
    ("alias", "purpose"),
    [
        ("dialog-model", "dialog"),
        ("qualifier-model", "qualifier"),
        ("judge-model", "judge"),
        ("fallback-model", "fallback"),
        ("dialog-model", "assist_draft"),
        ("dialog-model", "assist_improve"),
        ("qualifier-model", "mail_assist"),
    ],
)
async def test_every_chat_call_kind_carries_a_full_passport(alias: Any, purpose: Purpose) -> None:
    proxy = Proxy()
    await ChatModel(proxy.client(), alias, purpose=purpose).complete(
        [{"role": "user", "content": "hi"}]
    )
    (body,) = proxy.bodies
    sent = passport(body)
    assert (sent["system"], sent["function"]) == ("crm", FEATURE_BY_PURPOSE[purpose])
    assert sent["model_alias"] == alias
    assert body["model"] == alias


@pytest.mark.parametrize(("call", "feature"), [("query", "kb-search"), ("documents", "kb-ingest")])
async def test_embedding_calls_carry_a_full_passport(call: str, feature: str) -> None:
    proxy = Proxy()
    embedder = Embedder(proxy.client())
    if call == "query":
        await embedder.embed_query(f"где счёт, {PASSPORT_TEXT}")
    else:
        await embedder.embed_documents([(PASSPORT_TEXT, "заголовок")])
    path, body = proxy.sent[0]
    assert path.endswith("/embeddings")
    assert passport(body)["function"] == feature
    assert "AA1234567" not in body["input"][0]


async def test_probe_passports_name_who_started_the_check() -> None:
    proxy = Proxy()
    client = proxy.client()
    await models_status.ping(client, "dialog-model", None)
    with ai_scope(author=employee(7), record=RecordRef("check", "embed-model")):
        await models_status.ping(client, "embed-model", None)
    monitor, button = (passport(body) for body in proxy.bodies)
    assert monitor["author"] == {"kind": "system_rule", "rule": "probe"}
    assert button["author"] == {"kind": "employee", "id": "7"}
    assert proxy.bodies[0]["max_tokens"] == 1
    assert proxy.bodies[0]["disable_fallbacks"] is True
    assert "dimensions" not in proxy.bodies[1]


async def test_lead_message_is_the_record_and_its_author() -> None:
    proxy = Proxy()
    model = ChatModel(proxy.client(), "dialog-model")
    with lead_scope(42), ai_scope(prompt=PromptRef("dialog_prospect", "abc")):
        await model.complete([], name="dialog.answer")
        await model.complete([], name="dialog.answer.final")
    first, second = (passport(body) for body in proxy.bodies)
    assert first["record"] == {"kind": "lead", "id": "42"}
    assert first["session_id"] == "lead-42"
    assert first["author"] == {"kind": "external_sender", "id": "lead-42"}
    assert first["prompt"] == {"name": "dialog_prospect", "version": "abc"}
    # шаги одного хода — один трейс
    assert first["trace_id"] == second["trace_id"]
    assert [b["metadata"]["step"] for b in proxy.bodies] == [
        "dialog.answer",
        "dialog.answer.final",
    ]
    assert "caller_trace" not in proxy.bodies[0]["metadata"]


async def test_the_scope_names_the_trace_the_gateway_journals() -> None:
    """Идентификатор, который CRM хранит у письма и хода, — тот же, что ушёл в паспорте."""
    proxy = Proxy()
    assert current_trace_id() is None
    with ai_scope():
        trace_id = current_trace_id()
        await ChatModel(proxy.client(), "dialog-model").complete([])
    assert trace_id == passport(proxy.bodies[0])["trace_id"]
    assert current_trace_id() is None


async def test_nested_scope_keeps_what_the_outer_one_named() -> None:
    proxy = Proxy()
    author = Author("employee", id="5")
    with ai_scope(author=author, record=RecordRef("letter", "9"), pii_policy="strict"):  # noqa: SIM117
        with ai_scope(prompt=PromptRef("mail_assist", "v")):
            await ChatModel(proxy.client(), "qualifier-model", purpose="mail_assist").complete([])
    sent = passport(proxy.bodies[0])
    assert sent["author"] == {"kind": "employee", "id": "5"}
    assert sent["record"] == {"kind": "letter", "id": "9"}
    assert sent["pii_policy"] == "strict"


async def test_personal_data_is_hidden_from_the_model_and_returned_to_the_caller() -> None:
    def echo(_path: str, body: dict[str, Any]) -> httpx.Response:
        token = body["messages"][1]["content"].split()[-1]
        call = {"id": "1", "function": {"name": "f", "arguments": json.dumps({"v": token})}}
        return chat_answer(f"принял {token}", tool_calls=[call])

    proxy = Proxy(echo)
    history = {"id": "0", "function": {"name": "f", "arguments": '{"v": "31234567890123"}'}}
    messages: list[dict[str, Any]] = [
        {"role": "assistant", "content": "", "tool_calls": [history]},
        {"role": "user", "content": PASSPORT_TEXT},
    ]
    result = await ChatModel(proxy.client(), "dialog-model").complete(messages)
    wire = json.dumps(proxy.bodies[0]["messages"], ensure_ascii=False)
    assert "AA1234567" not in wire
    assert "31234567890123" not in wire
    assert result.text == "принял AA1234567"
    assert result.tool_calls[0].arguments == {"v": "AA1234567"}
    assert messages[1]["content"] == PASSPORT_TEXT  # переписка вызывающего не меняется


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (httpx.ReadTimeout, GatewayTimeoutError),
        (httpx.ConnectError, GatewayConnectionError),
    ],
)
async def test_timeout_and_network_failure_retry_once_then_use_fallback(
    error: type[httpx.TransportError], expected: type[Exception]
) -> None:
    def fail(_path: str, _body: dict[str, Any]) -> httpx.Response:
        raise error("boom")

    proxy = Proxy(fail)
    with pytest.raises(LlmUnavailableError):
        await ChatModel(proxy.client(), "dialog-model").complete([])
    assert [b["model"] for b in proxy.bodies] == ["dialog-model"] * 2 + ["fallback-model"] * 2
    with pytest.raises(expected):
        await Embedder(proxy.client()).embed_query("x")


async def test_gateway_refusal_is_not_repeated_and_ends_as_unavailable() -> None:
    proxy = Proxy(lambda _path, _body: refusal(422))
    with pytest.raises(LlmUnavailableError):
        await ChatModel(proxy.client(), "dialog-model").complete([])
    assert [b["model"] for b in proxy.bodies] == ["dialog-model"]  # резерв после отказа не зовём
    with pytest.raises(GatewayRefusedError) as caught:
        await Embedder(proxy.client()).embed_query("x")
    assert caught.value.status_code == 422
    assert "passport_incomplete" in caught.value.message


async def test_a_422_that_is_not_about_the_passport_still_uses_the_fallback() -> None:
    proxy = Proxy(lambda _path, _body: refusal(422, "unsupported parameter"))
    with pytest.raises(LlmUnavailableError):
        await ChatModel(proxy.client(), "dialog-model").complete([])
    assert [b["model"] for b in proxy.bodies] == ["dialog-model", "fallback-model"]


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_temporary_status_is_repeated_once(status: int) -> None:
    proxy = Proxy(lambda _path, _body: refusal(status, "later"))
    with pytest.raises(LlmUnavailableError):
        await ChatModel(proxy.client(), "dialog-model").complete([])
    assert len(proxy.bodies) == 4


async def test_provider_key_problem_is_still_recognised_by_the_probe() -> None:
    proxy = Proxy(lambda _path, _body: refusal(401, "invalid x-api-key"))
    result = await models_status.probe(proxy.client(), "dialog-model", None)
    assert result.ok is False
    assert result.detail is not None
    assert result.detail.startswith("401: Error code: 401")
