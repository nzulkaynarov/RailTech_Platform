"""Диалоговые вызовы и эмбеддинги клиента: повторы, отказ шлюза, маска с возвратом значений (ADR-0035, ИИ-3)."""

import json
from typing import Any

import httpx
import pytest

from rt_ai.chat import ChatGateway, Failure
from rt_ai.client import GatewayConfig
from rt_ai.passport import Author, Passport, PromptRef, RecordRef


def passport(policy: str = "business") -> Passport:
    return Passport(
        system="crm",
        function="dialog",
        model_alias="dialog-model",
        prompt=PromptRef("dialog_prospect", "abc"),
        session_id="lead-1",
        trace_id="t-1",
        author=Author("external_sender", id="lead-1"),
        record=RecordRef("lead", "1"),
        pii_policy=policy,  # type: ignore[arg-type]
    )


def gateway(handler: Any) -> ChatGateway:
    config = GatewayConfig("http://gw:4000", "sk-test", timeout_s=5, retries=1, retry_backoff_s=0)
    return ChatGateway(config, transport=httpx.MockTransport(handler))


def answer(content: str = "ok", **message: Any) -> httpx.Response:
    return httpx.Response(200, json={"model": "m", "choices": [{"message": {"content": content, **message}}]})


@pytest.mark.parametrize(("policy", "hidden"), [("business", True), ("strict", True), ("not_applicable", False)])
async def test_policy_of_the_passport_is_applied_and_values_come_back(policy: str, hidden: bool) -> None:
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        token = sent[0]["messages"][0]["content"].split()[-1]
        return answer(f"ok {token}")

    reply = await gateway(handle).chat(passport(policy), [{"role": "user", "content": "AA1234567"}], max_tokens=5)
    assert ("AA1234567" not in sent[0]["messages"][0]["content"]) is hidden
    assert reply.text == "ok AA1234567"
    assert sent[0]["metadata"]["passport"]["pii_policy"] == policy


async def test_literal_token_in_the_text_is_not_replaced_by_a_hidden_value() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        content = json.loads(request.content)["messages"][0]["content"]
        return answer(content)

    text = "метка [passport-1] и паспорт AA1234567"
    reply = await gateway(handle).chat(passport(), [{"role": "user", "content": text}], max_tokens=5)
    assert reply.text == text


@pytest.mark.parametrize(("status", "attempts"), [(422, 1), (401, 1), (400, 1), (408, 2), (429, 2), (503, 2)])
async def test_only_temporary_statuses_are_repeated(status: int, attempts: int) -> None:
    calls: list[int] = []

    def handle(_request: httpx.Request) -> httpx.Response:
        calls.append(status)
        return httpx.Response(status, json={"error": "x"}, headers={"retry-after": "0"})

    reply = await gateway(handle).chat(passport(), [], max_tokens=5)
    assert len(calls) == attempts
    assert reply.failure is not None
    assert (reply.failure.kind, reply.failure.http_status) == ("status", status)
    assert reply.failure.message.startswith(f"Error code: {status}")


@pytest.mark.parametrize(
    ("headers", "pause"), [({"retry-after": "7"}, 7.0), ({"retry-after-ms": "250"}, 0.25), ({}, 0.0)]
)
async def test_retry_waits_as_long_as_the_gateway_asks(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], pause: float
) -> None:
    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr("rt_ai.chat.asyncio.sleep", sleep)
    await gateway(lambda _r: httpx.Response(429, json={}, headers=headers)).chat(passport(), [], max_tokens=5)
    assert pauses == [pause]


@pytest.mark.parametrize(("error", "kind"), [(httpx.ReadTimeout, "timeout"), (httpx.ConnectError, "connection")])
async def test_timeout_and_network_failure_are_repeated_once(error: type[httpx.TransportError], kind: str) -> None:
    calls: list[int] = []

    def handle(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise error("boom")

    reply = await gateway(handle).embeddings(passport(), ["x"], dimensions=3)
    assert len(calls) == 2
    assert reply.failure is not None
    assert reply.failure.kind == kind


@pytest.mark.parametrize("payload", [{}, {"choices": []}, {"choices": [{"message": {"tool_calls": [{}]}}]}])
async def test_unreadable_answer_is_a_failure_not_an_exception(payload: dict[str, Any]) -> None:
    reply = await gateway(lambda _r: httpx.Response(200, json=payload)).chat(passport(), [], max_tokens=5)
    assert reply.failure is not None
    assert reply.failure.kind == "bad_response"


async def test_embeddings_are_masked_and_ordered() -> None:
    sent: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        data = [{"index": 1, "embedding": [2]}, {"index": 0, "embedding": [1]}]
        return httpx.Response(200, json={"data": data})

    reply = await gateway(handle).embeddings(passport(), ["AA1234567", "b"])
    assert sent[0]["input"] == ["[passport]", "b"]
    assert "dimensions" not in sent[0]
    assert reply.vectors == [[1.0], [2.0]]


@pytest.mark.parametrize(
    ("status", "message", "refused"),
    [
        (422, "Error code: 422 - {'error': {'message': 'passport_incomplete'}}", True),
        (422, "Error code: 422 - unsupported parameter", False),
        (400, "Error code: 400 - passport_incomplete", False),
    ],
)
def test_only_the_gateway_passport_refusal_is_final(status: int, message: str, refused: bool) -> None:
    assert Failure("status", status, message).passport_refused is refused
