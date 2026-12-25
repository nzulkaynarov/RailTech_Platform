"""Режим отказа шлюза (ADR-0035): настройка, паспорт, три потребителя клиента; журнал отказа без телефона и почты.

Запрос собирает клиент `rt_ai` так же, как его зовёт система, принимает обработчик образа шлюза; вызов «без паспорта» —
тот же запрос, из которого паспорт вынут по дороге (сам клиент без паспорта не отправляет).
"""

import asyncio
import json
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import pytest

from rt_ai.chat import ChatGateway
from rt_ai.client import GatewayClient, GatewayConfig
from rt_ai.passport import Author, Passport, PromptRef, RecordRef, System

GATEWAY = Path(__file__).resolve().parents[3] / "infra" / "ai" / "litellm"
sys.path.append(str(GATEWAY))  # в конец: `rt_ai` берётся из пакета, а не из копии образа шлюза

from rt_ai_gateway.handler import NO_UPSTREAM_CALL, RtAiHandler  # noqa: E402

PHONE, EMAIL = "+998 90 000 11 22", "refused.person@example.org"
TEXT = f"call {PHONE} or write {EMAIL}"
CONFIG = GatewayConfig("http://gateway.invalid", "sk-synthetic", retries=0)
FUNCTIONS: dict[System, str] = {"crm": "dialog", "erp": "intake", "eds": "letter_draft"}


class RefusedError(Exception):
    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


@pytest.fixture(autouse=True)
def fake_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "fastapi", types.SimpleNamespace(HTTPException=RefusedError))


def passport(system: System) -> Passport:
    return Passport(
        system=system,
        function=FUNCTIONS[system],
        model_alias="draft-model",
        prompt=PromptRef("p", "v1"),
        session_id="s-1",
        trace_id="t-1",
        author=Author("employee", id="42"),
        record=RecordRef("letter", "L-1"),
        pii_policy="business",
    )


class Gateway:
    """Транспорт клиента: тело запроса проходит обработчик шлюза в заданном режиме."""

    def __init__(self, mode: str, *, with_passport: bool) -> None:
        self.handler = RtAiHandler({"RT_AI_PASSPORT_MODE": mode})
        self.with_passport = with_passport
        self.accepted: list[dict[str, Any]] = []

    async def accept(self, request: httpx.Request) -> httpx.Response:
        data = json.loads(request.content)
        if not self.with_passport:
            del data["metadata"]["passport"]
        try:
            out = await self.handler.async_pre_call_hook(None, None, data, "acompletion")
        except RefusedError as error:
            return httpx.Response(error.status_code, json={"error": error.detail})
        self.accepted.append(out)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    def accept_sync(self, request: httpx.Request) -> httpx.Response:
        return asyncio.run(self.accept(request))


def call(system: System, gateway: Gateway) -> str:
    """Вызов так, как его делает система: CRM — переписка, ERP — структурный синхронный, EDS — асинхронный."""
    if system == "erp":
        client = GatewayClient(CONFIG, sync_transport=httpx.MockTransport(gateway.accept_sync))
        result = client.call_json_sync(passport(system), system="S", user_content=TEXT, schema={}, max_tokens=5)
        return result.error_code or result.status
    transport = httpx.MockTransport(gateway.accept)
    if system == "eds":
        client = GatewayClient(CONFIG, transport=transport)
        call_json = client.call_json(passport(system), system="S", user_content=TEXT, schema={}, max_tokens=5)
        result = asyncio.run(call_json)
        return result.error_code or result.status
    chat = ChatGateway(CONFIG, transport=transport)
    reply = asyncio.run(chat.chat(passport(system), [{"role": "user", "content": TEXT}], max_tokens=5))
    return f"http_{reply.failure.http_status}" if reply.failure else "ok"


@pytest.mark.parametrize("system", ["crm", "erp", "eds"])
@pytest.mark.parametrize(
    ("mode", "with_passport", "outcome", "violations"),
    [
        ("warn", True, "ok", 0),
        ("warn", False, "ok", 1),
        ("reject", True, "ok", 0),
        ("reject", False, "http_422", 1),
    ],
)
def test_mode_and_passport_matrix(
    system: System, mode: str, with_passport: bool, outcome: str, violations: int
) -> None:
    gateway = Gateway(mode, with_passport=with_passport)
    assert call(system, gateway) == outcome
    assert gateway.handler.violations == violations
    assert len(gateway.accepted) == (outcome == "ok")


@pytest.mark.parametrize("mode", ["", "warn", "REJECT "])
def test_the_one_setting_refuses_only_on_reject(mode: str) -> None:
    assert RtAiHandler({"RT_AI_PASSPORT_MODE": mode}).reject is (mode == "REJECT ")
    assert RtAiHandler({}).reject is False


def test_unknown_mode_is_said_aloud(caplog: pytest.LogCaptureFixture) -> None:
    assert RtAiHandler({"RT_AI_PASSPORT_MODE": "refuse"}).reject is False
    assert "RT_AI_PASSPORT_MODE" in caplog.text


@pytest.mark.parametrize("call_type", ["atext_completion", "aresponses", "anthropic_messages"])
def test_no_other_way_to_a_model_passes_without_passport(call_type: str) -> None:
    def pre_call(mode: str) -> dict[str, Any]:
        handler = RtAiHandler({"RT_AI_PASSPORT_MODE": mode})
        return asyncio.run(handler.async_pre_call_hook(None, None, {"prompt": "x", "input": "x"}, call_type))

    with pytest.raises(RefusedError) as caught:
        pre_call("reject")
    assert caught.value.status_code == 422
    pre_call("warn")


def refused_call_details() -> dict[str, Any]:
    """Сведения, с которыми прокси (LiteLLM 1.105) пишет в журнал вызов, не дошедший до поставщика."""
    messages = [{"role": "user", "content": TEXT}]
    return {
        NO_UPSTREAM_CALL: True,
        "messages": messages,
        "input": messages,
        "user": EMAIL,
        "optional_params": {"messages": messages, "input": TEXT, "prompt": TEXT, "extra_field": TEXT, "stop": [PHONE]},
        "litellm_params": {
            "metadata": {
                "note": TEXT,
                "requester_metadata": {"note": TEXT},
                "user_api_key_end_user_id": EMAIL,
                "user_api_key_alias": "erp",
            },
            "proxy_server_request": {"url": "/v1/chat/completions", "body": {"messages": messages, "user": EMAIL}},
        },
    }


def test_journal_of_a_refused_call_has_no_phone_or_email_anywhere() -> None:
    details = refused_call_details()
    sent_by_client = details["messages"]
    RtAiHandler({}).log_pre_api_call("dialog-model", sent_by_client, details)
    journal = json.dumps(details, ensure_ascii=False)
    assert PHONE not in journal
    assert EMAIL not in journal
    assert "[email]" in journal
    assert details["litellm_params"]["metadata"]["user_api_key_alias"] == "erp"
    assert sent_by_client == [{"role": "user", "content": TEXT}]  # само тело запроса не переписывается


def test_a_call_that_reaches_the_provider_is_not_rewritten() -> None:
    details = refused_call_details()
    del details[NO_UPSTREAM_CALL]
    RtAiHandler({}).log_pre_api_call("dialog-model", details["messages"], details)
    assert details["messages"][0]["content"] == TEXT
