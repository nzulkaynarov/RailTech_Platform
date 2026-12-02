"""Паспорт вызова ИИ и обработчик шлюза (ADR-0035, ИИ-1): схема, перечни функций, проверка паспорта, маска, заглушка."""

from __future__ import annotations

import asyncio
import json
import sys
import types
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
    erp = {"intake", "compose", "preflight", "extract", "match", "canonicalize", "hs", "diff", "enrich", "price_list"}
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


def test_other_call_types_are_not_checked() -> None:
    data: dict[str, Any] = {}
    assert pre_call(RtAiHandler({"RT_AI_PASSPORT_MODE": "reject"}), data, "moderation") is data


def test_strict_policy_refuses_unmasked_personal_data(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_fastapi(monkeypatch)
    h = RtAiHandler({})
    for value in PLANTED:
        data = {"messages": [{"role": "user", "content": [{"type": "text", "text": f"contact {value}"}]}]}
        data["metadata"] = {"passport": passport(pii_policy="strict")}
        with pytest.raises(Exception) as caught:
            pre_call(h, data)
        assert caught.value.detail == {"error": "pii_unmasked", "policy": "strict"}  # type: ignore[attr-defined]
    masked = {"messages": [{"role": "user", "content": "contact [email] [number]"}], "input": "x"}
    masked["metadata"] = {"passport": passport(pii_policy="strict")}
    assert pre_call(h, masked)["metadata"]["trace_id"] == "trace-17"
    business = {"messages": [{"role": "user", "content": "anna.petrova@example.org"}]}
    business["metadata"] = {"passport": passport(pii_policy="business")}
    assert pre_call(h, business)["metadata"]["trace_id"] == "trace-17"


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
    out = pre_call(RtAiHandler({"RT_AI_STUB_MODE": "on"}), {"metadata": {"passport": passport()}})
    assert out["mock_response"] == handler.STUB_TEXT
    assert "mock_response" not in pre_call(RtAiHandler({}), {"metadata": {"passport": passport()}})


def test_vendored_copies_match_sources() -> None:
    pairs = [
        (SCHEMA_FILE, GATEWAY / "rt_ai_gateway" / "call-passport.schema.json"),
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
