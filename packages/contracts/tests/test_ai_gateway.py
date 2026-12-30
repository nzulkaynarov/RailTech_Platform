"""Паспорт вызова ИИ и обработчик шлюза (ADR-0035, ИИ-1): схема, перечни функций, проверка паспорта, маска, заглушка."""

from __future__ import annotations

import ast
import asyncio
import json
import re
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from contracts_events import CONTRACTS
from jsonschema import Draft202012Validator

ROOT = CONTRACTS.parent.parent
GATEWAY = ROOT / "infra" / "ai" / "litellm"
sys.path.insert(0, str(GATEWAY))

from rt_ai_gateway import handler  # noqa: E402
from rt_ai_gateway.handler import RtAiHandler, passport_problems  # noqa: E402

SCHEMA_FILE = CONTRACTS / "ai" / "call-passport.schema.json"
SCHEMA = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))

PLANTED = [
    "anna.petrova@example.org",
    "+998 90 123 45 67",
    "AA1234567",
    "12345678901234",
    "4111 1111 1111 1111",
]


def dict_literal(path: Path, name: str) -> dict[str, str]:
    """Словарь `name` из исходника (ast, без импорта приложения); значение-имя константы — пустая строка."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        target = node.target if isinstance(node, ast.AnnAssign) else None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == name and isinstance(node.value, ast.Dict):  # type: ignore[union-attr]
            return {
                k.value: v.value if isinstance(v, ast.Constant) else ""  # type: ignore[union-attr]
                for k, v in zip(node.value.keys, node.value.values, strict=True)  # type: ignore[union-attr]
            }
    raise AssertionError(f"{name} не найден в {path}")


def passport(system: str = "erp", function: str = "intake", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "system": system,
        "function": function,
        "model_alias": "intake-model",
        "prompt": {"name": "intake", "version": "3"},
        "session_id": "job-17",
        "trace_id": "trace-17",
        "author": {"kind": "employee", "id": "42"},
        "record": {"kind": "request", "id": "R-1"},
        "pii_policy": "business",
    }
    base.update(over)
    return base


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_schema_is_valid_and_closed_function_lists() -> None:
    Draft202012Validator.check_schema(SCHEMA)
    ok = [("crm", "dialog"), ("crm", "mail-assist"), ("erp", "price_list"), ("eds", "letter_translate")]
    for system, function in ok:
        assert passport_problems({"passport": passport(system, function)}) == []
    for system, function in [("erp", "dialog"), ("eds", "intake"), ("crm", "intake"), ("erp", "invented")]:
        assert passport_problems({"passport": passport(system, function)}) == ["function"]


def test_function_lists_cover_all_known_functions() -> None:
    erp = {
        "intake",
        "compose",
        "preflight",
        "extract",
        "match",
        "canonicalize",
        "hs",
        "diff",
        "enrich",
        "price_list",
        "letter_header",
    }
    eds = {"letter_intake", "letter_draft", "letter_translate"}
    by_system = {
        branch["if"]["properties"]["system"]["const"]: set(branch["then"]["properties"]["function"]["enum"])
        for branch in SCHEMA["allOf"]
    }
    assert by_system["erp"] == erp
    assert by_system["eds"] == eds
    assert {"dialog", "qualifier", "kb-search", "mail-assist"} <= by_system["crm"]


def test_system_rule_author_needs_rule_others_need_id() -> None:
    rule = passport(author={"kind": "system_rule", "rule": "nightly-check"})
    assert passport_problems({"passport": rule}) == []
    assert passport_problems({"passport": passport(author={"kind": "system_rule"})}) == ["author.rule"]
    assert passport_problems({"passport": passport(author={"kind": "employee"})}) == ["author.id"]


def test_missing_fields_are_listed_by_field() -> None:
    broken = passport()
    for key in ("session_id", "trace_id", "pii_policy"):
        del broken[key]
    del broken["record"]["id"]
    del broken["prompt"]["version"]
    assert passport_problems({"passport": broken}) == [
        "pii_policy",
        "prompt.version",
        "record.id",
        "session_id",
        "trace_id",
    ]
    assert passport_problems({}) == ["passport"]
    assert passport_problems({"passport": "x"}) == ["passport"]


def pre_call(h: RtAiHandler, data: dict[str, Any], call_type: str = "acompletion") -> dict[str, Any]:
    return run(h.async_pre_call_hook(None, None, data, call_type))


def fake_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    class HTTPException(Exception):
        def __init__(self, status_code: int, detail: Any) -> None:
            self.status_code, self.detail = status_code, detail

    monkeypatch.setitem(sys.modules, "fastapi", types.SimpleNamespace(HTTPException=HTTPException))


def test_full_passport_maps_to_standard_journal_fields() -> None:
    data = {"model": "intake-model", "metadata": {"passport": passport(), "tags": ["system=erp"]}}
    out = pre_call(RtAiHandler({}), data)
    meta = out["metadata"]
    assert (meta["trace_id"], meta["session_id"], meta["trace_user_id"]) == ("trace-17", "job-17", "employee:42")
    assert meta["trace_name"] == meta["generation_name"] == "erp.intake"
    assert meta["tags"] == ["system=erp", "feature=intake", "model=intake-model"]
    assert meta["trace_metadata"]["prompt"] == {"name": "intake", "version": "3"}
    assert "mock_response" not in out


def test_incomplete_passport_is_warned_in_warn_mode_and_rejected_in_reject_mode(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake_fastapi(monkeypatch)
    broken = passport()
    del broken["session_id"]
    h = RtAiHandler({})
    out = pre_call(h, {"metadata": {"passport": broken, "tags": ["system=erp"]}})
    assert "passport-violation" in out["metadata"]["tags"] and h.violations == 1
    assert "session_id" in caplog.text
    strict = RtAiHandler({"RT_AI_PASSPORT_MODE": "reject"})
    with pytest.raises(Exception) as caught:
        pre_call(strict, {"metadata": {"tags": ["system=erp"]}})
    assert caught.value.status_code == 422 and caught.value.detail["fields"] == ["passport"]  # type: ignore[attr-defined]
    assert pre_call(strict, {"metadata": {"passport": passport()}})["metadata"]["trace_id"] == "trace-17"


def test_only_calls_with_no_model_behind_them_go_without_a_passport() -> None:
    strict = RtAiHandler({"RT_AI_PASSPORT_MODE": "reject"})
    for call_type in ("list_mcp_tools", "call_mcp_tool"):  # инструменты MCP: модель не зовётся
        data: dict[str, Any] = {}
        assert pre_call(strict, data, call_type) is data and data == {}


def test_request_text_is_masked_by_policy_and_the_call_is_not_refused() -> None:
    secret = " ".join(PLANTED)

    def request(policy: str) -> dict[str, Any]:
        parts = [
            {"type": "text", "text": f"part {secret}"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,A1B2"}},
        ]
        return {
            "messages": [{"role": "user", "content": f"contact {secret}"}, {"role": "user", "content": parts}],
            "input": [f"emb {secret}"],
            "metadata": {"passport": passport(pii_policy=policy)},
        }

    strict = pre_call(RtAiHandler({}), request("strict"))
    sent = json.dumps([strict["messages"], strict["input"]], ensure_ascii=False)
    assert all(value not in sent for value in PLANTED)
    assert "data:image/png;base64,A1B2" in sent and strict["metadata"]["trace_id"] == "trace-17"
    business = pre_call(RtAiHandler({}), request("business"))
    sent = json.dumps(business["messages"], ensure_ascii=False)
    assert "AA1234567" not in sent and "4111 1111 1111 1111" not in sent  # паспорт и карта скрыты всегда
    assert "anna.petrova@example.org" in sent and "+998 90 123 45 67" in sent  # деловая: почта и телефон остаются
    plain = pre_call(RtAiHandler({}), {"messages": [{"role": "user", "content": f"x {secret}"}], "metadata": {}})
    assert "AA1234567" not in json.dumps(plain["messages"])  # без паспорта — политика по умолчанию


def test_journal_mask_is_installed_before_any_refusal_so_failed_calls_are_masked_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Штатная маска Langfuse (`langfuse_masking_function`) действует на успех, сбой вызова и отказ прокси."""
    fake_fastapi(monkeypatch)
    secret = " ".join(PLANTED)
    payload = {"messages": [{"role": "user", "content": [{"type": "text", "text": secret}]}], "n": 3}
    for metadata in ({"passport": passport(pii_policy="business")}, {"passport": passport(pii_policy="strict")}, {}):
        out = pre_call(RtAiHandler({}), {"metadata": dict(metadata)})
        mask = out["metadata"]["langfuse_masking_function"]
        masked = json.dumps(mask(payload), ensure_ascii=False)
        assert all(value not in masked for value in PLANTED) and '"n": 3' in masked
        assert mask("data:image/png;base64,AAAA") == "[binary]"
    refused: dict[str, Any] = {"messages": [{"role": "user", "content": secret}], "metadata": {}}
    with pytest.raises(Exception):  # noqa: B017 - заглушка HTTPException
        pre_call(RtAiHandler({"RT_AI_PASSPORT_MODE": "reject"}), refused)
    assert callable(refused["metadata"]["langfuse_masking_function"])
    assert "AA1234567" not in json.dumps(refused["messages"])


def test_gateway_never_disables_callbacks_so_spend_and_budget_count_every_call() -> None:
    """LiteLLM при `no-log` пропускает все колбэки без `_PROXY_` в имени класса — `_ProxyDBLogger` (расход ключа,
    «Расходы» CRM) и `RouterBudgetLimiting` (дневной предел поставщика). Поэтому ни один вызов, в том числе CRM без
    паспорта, не получает флага отключения колбэков: красный тест — расход вызова CRM не учтён."""
    handler_ = RtAiHandler({})
    disabling = {"no-log", "no_log", "litellm_disable_callbacks", "disable_callbacks"}
    calls = [
        {"metadata": {"tags": ["system=crm", "feature=dialog"]}},
        {"metadata": {"passport": passport("crm", "dialog"), "tags": ["system=crm"]}},
        {"metadata": {"tags": ["system=erp"]}},
        {"metadata": {}},
    ]
    for call in calls:
        out = pre_call(handler_, call)
        assert not disabling & set(out), out
        assert not disabling & set(out["metadata"]), out["metadata"]
    with_flag = {"no-log": True, "metadata": {"tags": ["system=crm"]}}  # чужое поле клиента шлюз не сохраняет
    assert pre_call(handler_, with_flag).get("no-log") is not True


def test_logging_hook_masks_request_and_response_but_not_the_client_answer() -> None:
    class Message:
        def __init__(self, content: str) -> None:
            self.content = content

    class Choice:
        def __init__(self, content: str) -> None:
            self.message = Message(content)

    class Result:
        def __init__(self, content: str) -> None:
            self.choices = [Choice(content)]

    secret = " ".join(PLANTED)
    result = Result(f"reply {secret}")
    kwargs = {
        "messages": [
            {"role": "user", "content": f"hello {secret}"},
            {"role": "user", "content": "data:image/png;base64,AAAA"},
        ],
        "standard_logging_object": {"messages": [{"content": secret}], "response": {"choices": [{"text": secret}]}},
    }
    out_kwargs, out_result = RtAiHandler({}).logging_hook(kwargs, result, "acompletion")
    logged = json.dumps([out_kwargs, out_result.choices[0].message.content], ensure_ascii=False)  # type: ignore[attr-defined]
    for value in PLANTED:
        assert value not in logged
    assert "[binary]" in logged and "hello" in logged
    assert result.choices[0].message.content == f"reply {secret}"
    embedded, _ = run(RtAiHandler({}).async_logging_hook({"input": [secret]}, None, "aembedding"))
    assert all(value not in json.dumps(embedded) for value in PLANTED)


def test_stub_model_only_by_dev_variable_or_empty_provider_keys() -> None:
    keys = {"ANTHROPIC_API_KEY": "k", "GEMINI_API_KEY": ""}
    assert handler.stub_enabled({"RT_AI_STUB_MODE": "auto"}) is True
    assert handler.stub_enabled({"RT_AI_STUB_MODE": "auto", **keys}) is False
    assert handler.stub_enabled({"RT_AI_STUB_MODE": "on", **keys}) is True
    assert handler.stub_enabled({"RT_AI_STUB_MODE": "off"}) is False
    assert handler.stub_enabled({}) is False
    out = pre_call(
        RtAiHandler({"RT_AI_STUB_MODE": "on"}), {"metadata": {"passport": passport(function="no_such_function")}}
    )
    assert out["mock_response"] == handler.STUB_TEXT
    assert "mock_response" not in pre_call(RtAiHandler({}), {"metadata": {"passport": passport()}})


def test_stub_answers_by_function_from_passport_or_feature_tag() -> None:
    h = RtAiHandler({"RT_AI_STUB_MODE": "on"})
    for system, function in [("erp", "intake"), ("erp", "price_list"), ("erp", "letter_header")]:
        out = pre_call(h, {"metadata": {"passport": passport(system, function)}})
        assert json.loads(out["mock_response"]) == handler.STUB_ANSWERS[function]
    # EDS: помощник письма — функции без паспорта (до ИИ-2), только метка feature=
    out = pre_call(h, {"metadata": {"tags": ["system=eds", "feature=letter_intake"]}})
    assert json.loads(out["mock_response"]) == handler.STUB_ANSWERS["letter_intake"]
    for function in ("letter_draft", "letter_translate"):
        out = pre_call(h, {"metadata": {"tags": ["system=eds", f"feature={function}"]}})
        assert "{{" not in out["mock_response"]
    # клиент без паспорта (до ИИ-2): функция — из метки feature=
    out = pre_call(h, {"metadata": {"tags": ["system=erp", "feature=letter_header"]}})
    assert json.loads(out["mock_response"])["kind"] == "request"
    # функция без подставного разбора и вызов без функции — текст-заглушка
    unknown = {"metadata": {"passport": passport("erp", "no_such_function")}}
    assert pre_call(h, unknown)["mock_response"] == handler.STUB_TEXT
    assert pre_call(h, {"metadata": {}})["mock_response"] == handler.STUB_TEXT
    # без режима подставной модели ответа нет, даже с известной функцией
    assert "mock_response" not in pre_call(RtAiHandler({}), {"metadata": {"passport": passport("erp", "intake")}})


def test_stub_draft_and_translation_repeat_request_context() -> None:
    """Контекст дошёл до модели: тема, поручение, входящее письмо и текст перевода видны в подставном ответе."""
    h = RtAiHandler({"RT_AI_STUB_MODE": "on"})
    tags = {"tags": ["system=eds", "feature=letter_draft"]}
    user = (
        "<lang>ru</lang>\n<brief>\nответить про сроки\n</brief>\n<subject>Тема-117</subject>\n"
        "<incoming>\nПросим КП\n</incoming>"
    )
    out = pre_call(
        h, {"metadata": dict(tags), "messages": [{"role": "user", "content": [{"type": "text", "text": user}]}]}
    )
    markdown = json.loads(out["mock_response"])["markdown"]
    assert "Тема-117" in markdown and "ответить про сроки" in markdown and "Просим КП" in markdown
    out = pre_call(h, {"metadata": dict(tags), "messages": [{"role": "user", "content": "<lang>ru</lang>"}]})
    assert handler.STUB_CONTEXT_EMPTY in json.loads(out["mock_response"])["markdown"]
    translate = {"tags": ["system=eds", "feature=letter_translate"]}
    letter = "<letter>\nДобрый день, партнёр\n</letter>"
    out = pre_call(h, {"metadata": translate, "messages": [{"role": "user", "content": letter}]})
    answer = json.loads(out["mock_response"])
    assert "Добрый день, партнёр" in answer["markdown"] and "Добрый день, партнёр" in answer["back_translation"]


def test_vendored_copies_match_sources() -> None:
    pairs = [
        (SCHEMA_FILE, GATEWAY / "rt_ai_gateway" / "call-passport.schema.json"),
        (CONTRACTS / "ai" / "stub-answers.json", GATEWAY / "rt_ai_gateway" / "stub-answers.json"),
        (ROOT / "packages" / "rt-ai" / "rt_ai" / "masking.py", GATEWAY / "rt_ai" / "masking.py"),
        (ROOT / "packages" / "rt-ai" / "rt_ai" / "__init__.py", GATEWAY / "rt_ai" / "__init__.py"),
    ]
    for source, copy_ in pairs:
        assert source.read_bytes() == copy_.read_bytes(), f"{copy_} расходится с {source}"


def test_masking_matches_shared_policy_vectors() -> None:
    from rt_ai.masking import mask_text

    vectors = json.loads((CONTRACTS / "pii" / "policy-vectors.json").read_text(encoding="utf-8"))["vectors"]
    for vector in vectors:
        masked = mask_text(vector["text"])
        for hidden in vector["strict_hidden"]:
            assert hidden not in masked, (vector["text"], hidden)


def test_reversible_mask_roundtrips_every_shared_vector_and_matches_the_irreversible_one() -> None:
    import re

    from rt_ai.masking import TokenMap, mask_for_model, mask_for_model_reversible, restore

    vectors = json.loads((CONTRACTS / "pii" / "policy-vectors.json").read_text(encoding="utf-8"))["vectors"]
    for vector in vectors:
        for policy in ("business", "strict"):
            tokens = TokenMap()
            masked = mask_for_model_reversible(vector["text"], policy, tokens)  # type: ignore[arg-type]
            assert restore(masked, tokens) == vector["text"], (policy, vector["text"])
            plain = mask_for_model(vector["text"], policy)  # type: ignore[arg-type]
            assert re.sub(r"\[([a-z]+)-\d+\]", r"[\1]", masked) == plain, (policy, vector["text"])


def test_reversible_tokens_are_stable_numbered_and_restore_touches_only_known_tokens() -> None:
    from rt_ai.masking import TokenMap, mask_for_model_reversible, restore

    tokens = TokenMap()
    text = "арт. AB1234567 / GTIN 14601234567890 / снова AB1234567 / VIN-код XTA21099 / д.р. 01.02.1990"
    first = mask_for_model_reversible(text, "business", tokens)
    second = mask_for_model_reversible("ещё CD7654321 и AB1234567", "business", tokens)  # тот же вызов, другой текст
    assert first.count("[passport-1]") == 2 and "[pinfl-1]" in first and "[date-1]" in first
    assert "[passport-2]" in second and "[passport-1]" in second  # номера общие на вызов, значение — один токен
    assert restore("[passport-1] [passport-9] [other-1]", tokens) == "AB1234567 [passport-9] [other-1]"
    assert restore("x", {}) == "x"


class _Fn:
    def __init__(self, arguments: str) -> None:
        self.arguments = arguments


class _ToolCall:
    def __init__(self, arguments: str) -> None:
        self.function = _Fn(arguments)


class _Msg:
    def __init__(self, content: str, tool_args: str | None = None) -> None:
        self.content = content
        self.tool_calls = [_ToolCall(tool_args)] if tool_args else None


class _Choice:
    def __init__(self, content: str, tool_args: str | None = None) -> None:
        self.message = _Msg(content, tool_args)


class _Response:
    def __init__(self, content: str, tool_args: str | None = None) -> None:
        self.choices = [_Choice(content, tool_args)]


def _echo_call(h: RtAiHandler, call_id: str, content: str, **extra: Any) -> tuple[dict[str, Any], str]:
    """Вызов через хук до модели; «модель» возвращает ровно то, что получила (эхо)."""
    data = {
        "litellm_call_id": call_id,
        "messages": [{"role": "user", "content": content}],
        "metadata": {"passport": passport()},
        **extra,
    }
    out = pre_call(h, data)
    return out, out["messages"][0]["content"]


def test_model_sees_tokens_and_client_gets_original_values_back() -> None:
    h = RtAiHandler({})
    out, seen = _echo_call(h, "call-1", "арт. AB1234567 и GTIN 14601234567890")
    assert "AB1234567" not in seen and "14601234567890" not in seen and "[passport-1]" in seen and "[pinfl-1]" in seen
    assert "call-1" in h._token_maps
    response = _Response(f"Нашёл {seen}", tool_args=json.dumps({"sku": "[passport-1]", "gtin": "[pinfl-1]"}))
    answer = run(h.async_post_call_success_hook(out, None, response))
    assert answer.choices[0].message.content == "Нашёл арт. AB1234567 и GTIN 14601234567890"
    assert json.loads(answer.choices[0].message.tool_calls[0].function.arguments) == {
        "sku": "AB1234567",
        "gtin": "14601234567890",
    }
    assert "call-1" not in h._token_maps  # словарь снят на успехе


def test_token_map_is_never_in_metadata_or_logged_fields() -> None:
    h = RtAiHandler({})
    out, _ = _echo_call(h, "call-2", "AB1234567")
    dumped = json.dumps({k: v for k, v in out.items() if k != "metadata"}, ensure_ascii=False, default=str)
    meta = json.dumps({k: v for k, v in out["metadata"].items() if k != "langfuse_masking_function"}, default=str)
    assert "AB1234567" not in dumped and "AB1234567" not in meta


def test_restored_answer_still_reaches_the_journal_masked() -> None:
    """Клиент получил исходные значения, но журнал (логгер и маска Langfuse) их не видит: строгая маска независима."""
    h = RtAiHandler({})
    out, seen = _echo_call(h, "call-3", "арт. AB1234567, GTIN 14601234567890, тел +998 90 123 45 67")
    answer = run(h.async_post_call_success_hook(out, None, _Response(f"echo {seen}")))
    assert "AB1234567" in answer.choices[0].message.content  # клиенту — оригинал
    kwargs, logged = h.logging_hook(
        {
            "messages": [{"role": "user", "content": "AB1234567"}],
            "standard_logging_object": {"response": {"c": "AB1234567"}},
        },
        answer,
        "acompletion",
    )
    journal = json.dumps([kwargs, logged.choices[0].message.content], ensure_ascii=False)  # type: ignore[attr-defined]
    assert "AB1234567" not in journal and "14601234567890" not in journal and "+998 90 123 45 67" not in journal
    mask = out["metadata"]["langfuse_masking_function"]
    assert "AB1234567" not in json.dumps(mask({"output": answer.choices[0].message.content}), ensure_ascii=False)
    assert answer.choices[0].message.content != logged.choices[0].message.content  # type: ignore[attr-defined]


def test_failure_hook_drops_the_map_and_lost_calls_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    h = RtAiHandler({})
    out, _ = _echo_call(h, "call-4", "AB1234567")
    assert "call-4" in h._token_maps
    assert run(h.async_post_call_failure_hook(out, RuntimeError("boom"), None)) is None
    assert "call-4" not in h._token_maps
    monkeypatch.setattr(handler, "TOKEN_MAPS_LIMIT", 4)
    for i in range(10):  # вызовы, до которых не дошёл ни один из хуков ответа
        _echo_call(h, f"lost-{i}", "AB1234567")
    assert len(h._token_maps) <= 4 and "lost-9" in h._token_maps and "lost-0" not in h._token_maps
    now = [1000.0]
    monkeypatch.setattr(handler.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(handler, "TOKEN_MAPS_LIMIT", 100)
    h2 = RtAiHandler({})
    for i in range(60):
        _echo_call(h2, f"old-{i}", "AB1234567")
    now[0] += handler.TOKEN_TTL_SECONDS + 1
    _echo_call(h2, "fresh", "AB1234567")
    assert list(h2._token_maps) == ["fresh"]  # просроченные выгнаны


def test_streaming_embeddings_and_reused_ids_use_the_irreversible_mask() -> None:
    h = RtAiHandler({})
    _, streamed = _echo_call(h, "call-5", "AB1234567", stream=True)
    assert streamed == "[passport]" and "call-5" not in h._token_maps
    data = {"litellm_call_id": "call-6", "input": ["AB1234567"], "metadata": {"passport": passport()}}
    assert pre_call(h, data, "aembedding")["input"] == ["[passport]"] and "call-6" not in h._token_maps
    _, first = _echo_call(h, "call-7", "AB1234567")
    _, again = _echo_call(h, "call-7", "CD7654321")  # тот же id у другого запроса: чужой словарь не затираем
    assert first == "[passport-1]" and again == "[passport]"
    no_id = pre_call(h, {"messages": [{"role": "user", "content": "AB1234567"}], "metadata": {}})
    assert no_id["messages"][0]["content"] == "[passport]"


# AI-REJECT-1: шлюз по умолчанию отказывает вызову без паспорта.


def test_compose_default_refuses_a_call_without_a_passport(monkeypatch: pytest.MonkeyPatch) -> None:
    compose = (ROOT / "infra" / "compose" / "base.yml").read_text(encoding="utf-8")
    default = re.search(r"RT_AI_PASSPORT_MODE: \$\{RT_AI_PASSPORT_MODE:-(\w+)\}", compose)
    assert default is not None
    fake_fastapi(monkeypatch)
    with pytest.raises(Exception) as caught:
        pre_call(RtAiHandler({"RT_AI_PASSPORT_MODE": default.group(1)}), {"metadata": {}})
    assert caught.value.status_code == 422  # type: ignore[attr-defined]


def test_every_function_the_domains_call_is_in_the_contract() -> None:
    """Функция вне закрытого перечня — отказ 422 на работающем сервисе. Списки читаются из исходников клиентов."""
    crm = ROOT / "apps" / "crm" / "backend" / "app" / "integrations" / "llm_usage.py"
    callers = {
        "crm": set(dict_literal(crm, "FEATURE_BY_PURPOSE").values()),
        "erp": set(dict_literal(ROOT / "apps/erp/backend/ai/services/gateway.py", "FEATURE_ALIASES")),
        "eds": set(dict_literal(ROOT / "apps/eds/app/ai/calls.py", "FUNCTION_ALIASES")),
    }
    for system, functions in callers.items():
        assert functions, system
        refused = sorted(f for f in functions if passport_problems({"passport": passport(system, f)}))
        assert not refused, f"{system}: {refused} нет в call-passport.schema.json"
