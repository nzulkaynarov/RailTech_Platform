"""Запрос клиента принимает обработчик шлюза (`infra/ai/litellm/rt_ai_gateway`): паспорт полный, журнал по нему."""

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from rt_ai.client import build_body
from rt_ai.masking import TokenMap
from rt_ai.passport import Author, Passport, PromptRef, RecordRef

GATEWAY = Path(__file__).resolve().parents[3] / "infra" / "ai" / "litellm"
sys.path.append(str(GATEWAY))  # в конец: `rt_ai` берётся из пакета, а не из копии образа шлюза

from rt_ai_gateway.handler import RtAiHandler, passport_problems  # noqa: E402


def body(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "system": "eds",
        "function": "letter_draft",
        "model_alias": "draft-model",
        "prompt": PromptRef("letter_draft", "0123456789ab"),
        "session_id": "s-1",
        "trace_id": "s-1",
        "author": Author("employee", id="42"),
        "record": RecordRef("letter", "L-1"),
        "pii_policy": "business",
    }
    base.update(over)
    return build_body(
        Passport(**base), system="S", user_content="Паспорт AA1234567", schema={}, max_tokens=10, tokens=TokenMap()
    )


def test_gateway_accepts_the_client_passport_and_builds_the_journal_fields() -> None:
    request = body()
    assert passport_problems(request["metadata"]) == []
    handler = RtAiHandler({})
    out = asyncio.run(handler.async_pre_call_hook({}, None, request, "acompletion"))
    meta = out["metadata"]
    assert meta["trace_name"] == "eds.letter_draft"
    assert meta["trace_user_id"] == "employee:42"
    assert "passport-violation" not in meta["tags"]
    assert {"system=eds", "feature=letter_draft", "model=draft-model"} <= set(meta["tags"])


@pytest.mark.parametrize("function", ["letter_intake", "letter_draft", "letter_translate"])
def test_every_eds_function_is_in_the_contract_list(function: str) -> None:
    assert passport_problems(body(function=function)["metadata"]) == []


def test_function_outside_the_contract_list_is_a_gateway_violation() -> None:
    assert passport_problems(body(function="invented")["metadata"]) == ["function"]


def test_every_generation_carries_session_user_tags_and_metadata_of_its_passport() -> None:
    """Шаг графа — тоже полноценная генерация: даже если клиент просит продолжить свой трейс, поля ставятся."""
    request = body(system="crm", function="dialog", session_id="lead-7", author=Author("external_sender", id="lead-7"))
    request["metadata"] |= {"step": "dialog.answer", "caller_trace": True, "tags": ["system=crm"]}
    meta = asyncio.run(RtAiHandler({}).async_pre_call_hook({}, None, request, "acompletion"))["metadata"]
    assert meta["generation_name"] == "crm.dialog:dialog.answer"
    assert (meta["trace_id"], meta["session_id"], meta["trace_user_id"]) == ("s-1", "lead-7", "external_sender:lead-7")
    assert meta["tags"] == ["system=crm", "feature=dialog", "model=draft-model"]
    assert meta["trace_metadata"]["record"] == {"kind": "letter", "id": "L-1"}
    assert "existing_trace_id" not in meta  # иначе журнал не пишет генерации сессию, пользователя и метки
