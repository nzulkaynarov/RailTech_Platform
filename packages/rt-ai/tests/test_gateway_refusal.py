"""Режим отказа шлюза (ADR-0035): настройка, паспорт, три потребителя клиента; журнал отказа без телефона и почты.

Запрос собирает клиент `rt_ai` так же, как его зовёт система, принимает обработчик образа шлюза; вызов «без паспорта» —
тот же запрос, из которого паспорт вынут по дороге (сам клиент без паспорта не отправляет).
"""

import asyncio
import json
import sys
import time
import types
from pathlib import Path
from typing import Any

import httpx
import pytest

from rt_ai.chat import ChatGateway
from rt_ai.client import GatewayClient, GatewayConfig
from rt_ai.masking import mask_business, mask_text
from rt_ai.passport import Author, Passport, PromptRef, RecordRef, System

GATEWAY = Path(__file__).resolve().parents[3] / "infra" / "ai" / "litellm"
sys.path.append(str(GATEWAY))  # в конец: `rt_ai` берётся из пакета, а не из копии образа шлюза

from rt_ai_gateway import handler as handler_module  # noqa: E402
from rt_ai_gateway import routes  # noqa: E402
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


def pre_call(mode: str, data: dict[str, Any], call_type: str) -> dict[str, Any]:
    handler = RtAiHandler({"RT_AI_PASSPORT_MODE": mode})
    return asyncio.run(handler.async_pre_call_hook(None, None, data, call_type))


@pytest.mark.parametrize(
    "call_type",
    [
        "atext_completion",
        "aresponses",
        "acompact_responses",
        "anthropic_messages",
        "agenerate_content",
        "image_generation",
        "aspeech",
        "transcription",
        "moderation",
        "rerank",
        "acreate_batch",
        "_arealtime",
        "a_call_type_of_a_later_version",
    ],
)
def test_every_call_type_but_the_service_ones_needs_a_passport(call_type: str) -> None:
    with pytest.raises(RefusedError) as caught:
        pre_call("reject", {"prompt": "x", "input": "x"}, call_type)
    assert caught.value.status_code == 422
    marked = pre_call("warn", {"prompt": "x", "input": "x"}, call_type)["metadata"]
    assert marked["tags"] == ["passport-violation"]  # журнал показывает, что отказ отклонил бы


@pytest.mark.parametrize("mode", ["warn", "reject"])
def test_pass_through_to_a_provider_is_closed_in_both_modes(mode: str) -> None:
    data = {"messages": [], "metadata": {"passport": passport("crm").as_metadata()}}
    before = json.dumps(data)
    with pytest.raises(RefusedError) as caught:
        pre_call(mode, data, "pass_through_endpoint")
    assert caught.value.status_code == 403
    assert json.dumps(data) == before  # тело для поставщика не дописывается


def test_a_route_with_its_own_metadata_field_is_masked_and_journalled_too() -> None:
    """`/v1/responses`: паспорт клиента лежит в `metadata`, поля прокси и журнала — в `litellm_metadata`."""
    data = {
        "input": [{"role": "user", "content": "паспорт AA1234567"}],
        "instructions": "паспорт AA1234567",
        "metadata": {"passport": passport("crm").as_metadata()},
        "litellm_metadata": {},
    }
    out = pre_call("reject", data, "aresponses")
    assert "AA1234567" not in json.dumps([out["input"], out["instructions"]], ensure_ascii=False)
    journal = out["litellm_metadata"]
    assert (journal["session_id"], journal["trace_user_id"]) == ("s-1", "employee:42")
    assert callable(journal["langfuse_masking_function"])
    assert set(out["metadata"]) == {"passport"}


def test_container_log_names_the_violation_without_client_values(caplog: pytest.LogCaptureFixture) -> None:
    data = {"model": EMAIL, "metadata": {"tags": [EMAIL, PHONE]}}
    with pytest.raises(RefusedError):
        pre_call("reject", data, "acompletion")
    assert "passport violation" in caplog.text
    assert EMAIL not in caplog.text
    assert PHONE not in caplog.text


def refused_before_the_proxy_copied_client_fields() -> dict[str, Any]:
    """Отказ на проверке ключа: `requester_metadata` ещё нет, поля клиента лежат прямо в `metadata`."""
    messages = [{"role": "user", "content": TEXT}]
    return {
        NO_UPSTREAM_CALL: True,
        "call_type": "acompletion",
        "model": EMAIL,
        "messages": messages,
        "optional_params": {"tags": [EMAIL]},
        "litellm_session_id": PHONE,
        "litellm_trace_id": "0f8fad5b-1234-5678-9012-7c9e6679a1b2",
        "litellm_params": {
            "metadata": {
                "tags": [EMAIL],
                "trace_user_id": EMAIL,
                "session_id": PHONE,
                "a_field_nobody_listed": {EMAIL: PHONE},
                "user_api_key_alias": "erp",
            },
            "proxy_server_request": {"url": f"/v1/x?u={EMAIL}", "headers": {"x-litellm-tags": PHONE}},
        },
    }


def test_client_fields_are_masked_without_a_list_of_their_names() -> None:
    details = refused_before_the_proxy_copied_client_fields()
    RtAiHandler({}).log_pre_api_call(EMAIL, details["messages"], details)
    journal = json.dumps(details, ensure_ascii=False)
    assert PHONE not in journal
    assert EMAIL not in journal
    assert details["litellm_params"]["metadata"]["user_api_key_alias"] == "erp"
    assert details["litellm_trace_id"] == "0f8fad5b-1234-5678-9012-7c9e6679a1b2"


def nested(depth: int) -> Any:
    value: Any = TEXT
    for _ in range(depth):
        value = [value]
    return value


def test_a_body_nested_deeper_than_the_mask_goes_is_replaced_not_leaked() -> None:
    details = refused_before_the_proxy_copied_client_fields()
    details["optional_params"] = {"extra": nested(5000)}
    details["litellm_params"]["metadata"]["deep"] = nested(5000)
    RtAiHandler({}).log_pre_api_call("dialog-model", details["messages"], details)
    journal = json.dumps(details, ensure_ascii=False)
    assert PHONE not in journal
    assert EMAIL not in journal
    assert "[too deep]" in journal


def test_a_failing_mask_drops_the_body_instead_of_journalling_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(text: str) -> str:
        raise RuntimeError(text)

    monkeypatch.setattr(handler_module, "mask_text", broken)
    details = refused_before_the_proxy_copied_client_fields()
    details["user"] = EMAIL
    details["input"] = TEXT
    RtAiHandler({}).log_pre_api_call("dialog-model", details["messages"], details)
    journal = json.dumps(details, ensure_ascii=False)
    assert PHONE not in journal
    assert EMAIL not in journal
    assert details["call_type"] == "acompletion"
    assert details["messages"] == [{"role": "user", "content": "[unavailable]"}]
    assert details["litellm_params"]["proxy_server_request"] == {}
    assert details["litellm_params"]["metadata"] == {"tags": [], "user_api_key_alias": "[unavailable]"}


def test_routes_that_skip_the_passport_hook_are_closed_ahead_of_the_proxy_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    route = types.SimpleNamespace(APIRoute=lambda path, endpoint, methods: (path, endpoint, set(methods)))
    monkeypatch.setitem(sys.modules, "fastapi.routing", route)
    app = types.SimpleNamespace(router=types.SimpleNamespace(routes=["a route of the proxy"]))
    routes.close(app)
    *closed, proxy_route = app.router.routes
    assert proxy_route == "a route of the proxy"
    assert [path for path, _, _ in closed] == list(routes.CLOSED_PATHS)
    assert all({"GET", "POST", "DELETE"} <= methods for _, _, methods in closed)
    with pytest.raises(RefusedError) as caught:
        asyncio.run(closed[0][1]())
    assert caught.value.status_code == 403


def test_closed_routes_exist_in_the_recorded_route_table_and_leave_no_assistants_open() -> None:
    snapshot = GATEWAY.parents[1] / "deploy" / "tests" / "ai-routes.snapshot.txt"
    table = [
        line.split(" ", 1) for line in snapshot.read_text(encoding="utf-8").splitlines() if not line.startswith("#")
    ]
    known = {path for _, path in table}
    assert set(routes.CLOSED_PATHS) <= known, sorted(set(routes.CLOSED_PATHS) - known)
    for method, path in table:
        bare = path.removeprefix("/v1")
        if bare.startswith(("/assistants", "/threads", "/rag/", "/queue/")):
            assert path in routes.CLOSED_PATHS, f"{method} {path}"
            assert method in routes.CLOSED_METHODS, f"{method} {path}"
    assert {"/usage/ai/chat", "/policy/templates/suggest", "/policy/templates/enrich"} <= set(routes.CLOSED_PATHS)


def test_compose_starts_the_gateway_with_the_route_closure() -> None:
    compose = (GATEWAY.parents[1] / "compose" / "base.yml").read_text(encoding="utf-8")
    hook = f"{routes.__name__}:{routes.close_routes_around_the_passport.__name__}"
    assert f"LITELLM_WORKER_STARTUP_HOOKS: {hook}\n" in compose


def huge_refused_call() -> dict[str, Any]:
    digits = "1" * 200_000
    return {
        NO_UPSTREAM_CALL: True,
        "call_type": "acompletion",
        "model": digits,
        "messages": [{"role": "user", "content": digits}, {"role": "user", "content": TEXT}],
        "litellm_params": {"proxy_server_request": {"headers": {"x-litellm-tags": digits}}},
    }


def test_a_huge_string_in_a_refused_call_is_replaced_without_being_parsed() -> None:
    details = huge_refused_call()
    started = time.perf_counter()
    RtAiHandler({}).log_pre_api_call("dialog-model", details["messages"], details)
    assert time.perf_counter() - started < 1
    journal = json.dumps(details, ensure_ascii=False)
    assert "1111111" not in journal
    assert PHONE not in journal
    assert details["model"] == "[too large]"
    assert details["call_type"] == "acompletion"
    assert details["messages"][1]["content"] == "call [number] or write [email]"


def test_a_deep_and_wide_refused_body_is_cut_to_a_bounded_journal_record() -> None:
    wide = [[("x" * 50 + " " + PHONE) * 10] * 1000 for _ in range(1000)]
    details = huge_refused_call()
    details["optional_params"] = {
        "wide": wide,
        "deep": nested(5000),
        "keys": {f"{EMAIL}{i}": i for i in range(100_000)},
    }
    started = time.perf_counter()
    RtAiHandler({}).log_pre_api_call("dialog-model", details["messages"], details)
    assert time.perf_counter() - started < 2
    journal = json.dumps(details, ensure_ascii=False)
    assert len(journal) < 200_000
    assert PHONE not in journal
    assert EMAIL not in journal
    assert "[too large]" in journal


@pytest.mark.parametrize(
    "text",
    [
        "1" * 200_000,
        "a" * 200_000,
        "1 " * 100_000 + "1a",
        "dob" + " " * 200_000,
        "AA" + " " * 200_000,
        "a@" + "b" * 200_000,
    ],
    ids=["digits", "letters", "spaced-digits", "birth-label-and-spaces", "passport-and-spaces", "at-without-domain"],
)
def test_masking_time_grows_linearly_with_a_long_run(text: str) -> None:
    """Принятый вызов тоже маскируется синхронно: квадратичное правило на такой строке идёт минутами."""
    started = time.perf_counter()
    mask_text(text)
    mask_business(text)
    assert time.perf_counter() - started < 3


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("a@b.com+x@y.io end", "[email][email] end"),
        ("see a@b@c.com", "see a@[email]"),
        ("АА   №   1234567", "[passport]"),
        ("дата рождения  :  01.02.2000", "дата рождения  :  [date]"),
    ],
)
def test_linear_patterns_still_find_what_the_old_ones_found(text: str, masked: str) -> None:
    assert mask_text(text) == masked


KEY_HASH = "ab" * 32
CALL_ID = "0f8fad5b-1234-5678-9012-7c9e6679a1b2"


def _tools() -> list[dict[str, Any]]:
    fields = {f"field_{i}": {"type": "string", "description": TEXT} for i in range(100)}
    parameters = {"type": "object", "properties": fields}
    return [{"type": "function", "function": {"name": f"tool_{i}", "parameters": parameters}} for i in range(10)]


BULKY_BODIES: dict[str, dict[str, Any]] = {
    "300 messages": {"messages": [{"role": "user", "content": TEXT} for _ in range(300)]},
    "6000 messages": {"messages": [{"role": "user", "content": TEXT} for _ in range(6000)]},
    "1000 embedding strings": {"input": [TEXT] * 1000},
    "10 tools of 100 fields": {"messages": [{"role": "user", "content": TEXT}], "tools": _tools()},
    "20000 metadata names": {"metadata": {f"{EMAIL}-{i}": PHONE for i in range(20_000)}},
}


def refused_in_proxy_shape(body: dict[str, Any], *, wrong_key: bool) -> dict[str, Any]:
    """Сведения отказа в том виде, в каком их отдаёт прокси 1.105.0: копии тела в нескольких местах."""
    messages = body.get("messages", body.get("input", []))
    extra = {k: v for k, v in body.items() if k in ("tools", "input")}
    metadata = {
        **body.get("metadata", {}),
        "tags": ["passport-violation"],
        "user_api_key_hash": KEY_HASH,
        "user_api_key_request_route": "/v1/chat/completions",
        "user_api_key_spend": 0.0,
        "user_api_key_auth_metadata": {},
    }
    if not wrong_key:  # после проверки ключа прокси раскладывает присланное и по этим полям
        metadata |= {"headers": {"host": "gateway"}, "requester_metadata": dict(body.get("metadata", {}))}
    return {
        NO_UPSTREAM_CALL: True,
        "call_type": "acompletion",
        "model": "dialog-model",
        "litellm_call_id": CALL_ID,
        "litellm_trace_id": CALL_ID,
        "input": messages,
        "messages": messages,
        "optional_params": dict(extra),
        "litellm_params": {
            "api_base": "",
            "metadata": metadata,
            "proxy_server_request": None if wrong_key else {"url": "/v1", "headers": {}, "body": dict(body)},
        },
        **extra,
    }


def assert_types_kept(before: Any, after: Any) -> None:
    if isinstance(before, dict | list | tuple):
        assert isinstance(after, type(before)), (before.__class__, after)
    if isinstance(before, dict):
        for key in before.keys() & after.keys():
            assert_types_kept(before[key], after[key])


@pytest.mark.parametrize("wrong_key", [False, True], ids=["no-passport", "wrong-key"])
@pytest.mark.parametrize("body", BULKY_BODIES.values(), ids=BULKY_BODIES.keys())
def test_a_bulky_refused_call_keeps_its_shape_and_the_reason_for_it(body: dict[str, Any], wrong_key: bool) -> None:
    details = refused_in_proxy_shape(body, wrong_key=wrong_key)
    before = dict(details)
    started = time.perf_counter()
    RtAiHandler({}).log_pre_api_call("dialog-model", details["messages"], details)
    assert time.perf_counter() - started < 2
    assert_types_kept(before, details)
    params = details["litellm_params"]
    assert params["metadata"]["tags"] == ["passport-violation"]
    assert params["metadata"]["user_api_key_hash"] == KEY_HASH
    assert params["metadata"]["user_api_key_request_route"] == "/v1/chat/completions"
    assert (details["model"], details["call_type"], details["litellm_call_id"]) == (
        "dialog-model",
        "acompletion",
        CALL_ID,
    )
    assert all(isinstance(m, dict) for m in details["messages"] if "messages" in body)
    journal = json.dumps(details, ensure_ascii=False)
    assert len(journal) < 300_000
    assert PHONE not in journal
    assert EMAIL not in journal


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
