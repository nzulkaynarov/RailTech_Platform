"""Вызовы моделей ERP через клиент шлюза `rt-ai`: паспорт, маска, ошибки, бюджет, журнал (M1-ERP-06, AI-CLIENT-ERP)."""

from decimal import Decimal

import pytest
from ai.models import AICall
from ai.services.context import trace_scope
from ai.services.errors import AI_GATEWAY_ERROR, AI_GATEWAY_UNAVAILABLE, AIBudgetExceeded
from ai.services.gateway import FEATURE_ALIASES, JsonCall, alias_for, call_json, text_block, trace_id_for
from ai.services.prompts import load_prompt

SCHEMA = {"type": "object", "properties": {"items": {"type": "array"}}, "required": ["items"]}


def _call(feature="compose", **overrides):
    prompt = load_prompt("compose")
    params = {
        "feature": feature,
        "prompt": prompt,
        "system": prompt.render(),
        "user_content": [text_block("нужны болты М12, 100 шт")],
        "schema": SCHEMA,
        "max_tokens": 100,
    }
    params.update(overrides)
    return JsonCall(**params)


@pytest.mark.django_db
def test_body_carries_alias_passport_and_structured_output(fake_gateway):
    fake_gateway.reply_json({"items": []}, cost="0.000321")

    result = call_json(_call())

    assert result.ok and result.data == {"items": []}
    request = fake_gateway.requests[0]
    assert request["url"] == "http://litellm.test/v1/chat/completions"
    assert request["headers"]["authorization"] == "Bearer sk-erp-test"
    body = request["body"]
    assert body["model"] == "intake-model"
    assert body["metadata"]["passport"]["model_alias"] == "intake-model"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["response_format"]["json_schema"]["strict"] is True
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert result.usage.cost_usd == Decimal("0.000321")


@pytest.mark.django_db
def test_passport_comes_from_the_job_scope_not_the_model(fake_gateway):
    fake_gateway.reply_json({"items": []})
    job_id = "6f1c1f0e-3a54-4d4b-9a59-2f0b1b7c9d11"

    with trace_scope(job_id, user_id=42, job_feature="draft_quote") as trace:
        call_json(_call(feature="match"))

    passport = fake_gateway.last_body["metadata"]["passport"]
    prompt = load_prompt("compose")
    assert passport == {
        "system": "erp",
        "function": "match",
        "model_alias": "match-model",
        "prompt": {"name": "compose", "version": prompt.version},
        "session_id": job_id,
        "trace_id": trace_id_for(job_id),
        "author": {"kind": "employee", "id": "erp-staff-42"},
        "record": {"kind": "request", "id": job_id},
        "pii_policy": "business",
    }
    assert passport["trace_id"] == job_id.replace("-", "")
    assert trace.calls == 1 and trace.prompt_versions == {"compose": prompt.version}


@pytest.mark.django_db
def test_every_call_lands_in_the_ledger_with_prompt_version(fake_gateway):
    fake_gateway.reply_json({"items": []}, cost="0.002", tokens=(120, 30))

    with trace_scope("job-1", user_id=7):
        call_json(_call())

    row = AICall.objects.get()
    assert (row.session_id, row.user_id, row.feature, row.model_alias) == ("job-1", 7, "compose", "intake-model")
    assert row.prompt_name == "compose" and row.prompt_version == load_prompt("compose").version
    assert (row.status, row.input_tokens, row.output_tokens, row.cost_usd) == ("ok", 120, 30, Decimal("0.002"))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "arrange, status, code",
    [
        (lambda gw: gw.reply_transport_error(), "error", AI_GATEWAY_UNAVAILABLE),
        (lambda gw: gw.reply_http_error(500), "error", AI_GATEWAY_ERROR),
        (lambda gw: gw.reply_http_error(400, "invalid_request_error"), "error", AI_GATEWAY_ERROR),
        (lambda gw: gw.reply_http_error(422, "passport_incomplete"), "error", AI_GATEWAY_ERROR),
        (lambda gw: gw.reply_refusal(), "refusal", ""),
        (lambda gw: gw.reply_text("not json at all"), "invalid_json", "AI_BAD_RESPONSE"),
        (lambda gw: gw.reply_text('{"items": [', finish_reason="length"), "invalid_json", "AI_BAD_RESPONSE"),
        (lambda gw: gw.reply_text('["a list, not an object"]'), "invalid_json", "AI_BAD_RESPONSE"),
    ],
)
def test_failures_are_logged_noops_not_exceptions(fake_gateway, arrange, status, code):
    arrange(fake_gateway)

    result = call_json(_call())

    assert (result.status, result.error_code, result.data) == (status, code, None)
    assert not result.ok
    assert AICall.objects.get().status == status


@pytest.mark.django_db
def test_a_passport_refusal_is_not_repeated(fake_gateway):
    """AI-REJECT-1: шлюз в `reject` отвечает 422 — повторы клиента его не касаются, задача получает «не вышло»."""
    fake_gateway.reply_http_error(422, "passport_incomplete")

    assert call_json(_call(retries=2)).error_code == AI_GATEWAY_ERROR
    assert fake_gateway.calls == 1


@pytest.mark.django_db
def test_fenced_json_is_accepted(fake_gateway):
    fake_gateway.reply_text('```json\n{"items": [1]}\n```')
    assert call_json(_call()).data == {"items": [1]}


@pytest.mark.django_db
def test_gateway_key_budget_is_raised_as_budget_exceeded(fake_gateway):
    fake_gateway.reply_budget_exceeded()

    with pytest.raises(AIBudgetExceeded):
        call_json(_call())

    assert AICall.objects.get().status == "budget"


@pytest.mark.django_db
def test_erp_daily_budget_stops_before_the_call(fake_gateway, settings):
    settings.AI_DAILY_BUDGET_USD = 0.01
    AICall.objects.create(
        session_id="earlier",
        feature="compose",
        model_alias="intake-model",
        prompt_name="compose",
        prompt_version="x",
        status="ok",
        cost_usd=Decimal("0.0100"),
    )

    with pytest.raises(AIBudgetExceeded):
        call_json(_call())

    assert fake_gateway.calls == 0, "бюджет исчерпан — вызова к шлюзу нет"


@pytest.mark.django_db
def test_budget_counts_only_today(fake_gateway, settings):
    from datetime import timedelta

    from django.utils import timezone

    settings.AI_DAILY_BUDGET_USD = 0.01
    old = AICall.objects.create(
        session_id="yesterday",
        feature="compose",
        model_alias="intake-model",
        prompt_name="compose",
        prompt_version="x",
        status="ok",
        cost_usd=Decimal("5"),
    )
    AICall.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=1, hours=1))
    fake_gateway.reply_json({"items": []})

    assert call_json(_call()).ok


def test_disabled_ai_makes_no_call(settings):
    settings.AI_IMPORT_ENABLED = False
    result = call_json(_call())
    assert (result.status, result.error_code) == ("disabled", AI_GATEWAY_UNAVAILABLE)


def test_every_feature_maps_to_an_erp_alias():
    assert set(FEATURE_ALIASES.values()) == {"intake-model", "match-model", "draft-model", "enrich-model"}
    with pytest.raises(KeyError):
        alias_for("unknown-feature")


@pytest.mark.django_db
def test_adhoc_call_has_a_system_rule_author(fake_gateway):
    fake_gateway.reply_json({"items": []})

    call_json(_call(feature="hs"))

    passport = fake_gateway.last_body["metadata"]["passport"]
    assert passport["author"] == {"kind": "system_rule", "rule": "erp-adhoc"}
    assert passport["session_id"] == "adhoc" and passport["record"]["kind"] == "catalog_item"


@pytest.mark.django_db
def test_trace_scope_names_the_record_and_the_cabinet_author(fake_gateway):
    fake_gateway.reply_json({"items": []})

    with trace_scope(
        "import-7",
        pii_policy="business",
        user_label="cabinet-user-3",
        author_kind="cabinet_user",
        record_kind="import",
        record_id="import-7",
    ):
        call_json(_call(feature="letter_header"))

    passport = fake_gateway.last_body["metadata"]["passport"]
    assert passport["author"] == {"kind": "cabinet_user", "id": "cabinet-user-3"}
    assert passport["record"] == {"kind": "import", "id": "import-7"}


@pytest.mark.django_db
def test_text_is_masked_by_the_shared_client_and_values_return_in_the_answer(fake_gateway):
    """Маска — клиента rt-ai: до модели уходит токен, а ответ возвращается с исходным значением."""
    fake_gateway.reply_json({"items": [{"name": "паспорт [passport-1]"}]})
    text = "поставщик, паспорт AA1234567, нужны болты"

    with trace_scope("job-mask", pii_policy="business"):
        result = call_json(_call(user_content=[text_block(text)]))

    sent = fake_gateway.user_text()
    assert "AA1234567" not in sent and "[passport-1]" in sent, "до модели уходит токен, а не значение"
    assert result.data == {"items": [{"name": "паспорт AA1234567"}]}, "в ответе токен заменён исходным значением"
    assert fake_gateway.last_body["metadata"]["passport"]["pii_policy"] == "business"


@pytest.mark.django_db
def test_strict_policy_masks_contacts_and_keeps_scans_out(fake_gateway):
    fake_gateway.reply_json({"items": []})

    with trace_scope("job-strict", pii_policy="strict"):
        call_json(_call(user_content=[text_block("пишите info@demo.test, тел. +998 90 123 45 67")]))
        scan = call_json(_call(user_content=[{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}]))

    sent = fake_gateway.user_text()
    assert "info@demo.test" not in sent and "123 45 67" not in sent
    assert fake_gateway.last_body["metadata"]["passport"]["pii_policy"] == "strict"
    assert (scan.status, scan.error_code) == ("disabled", "AI_POLICY_STRICT")
    assert fake_gateway.calls == 1, "скан в модель не уходит"


def test_feature_names_are_the_erp_passport_functions():
    """Функции ERP в коде — ровно перечень ERP закрытой схемы паспорта (шлюз отклонил бы иное)."""
    import json
    from pathlib import Path

    relative = Path("packages") / "contracts" / "ai" / "call-passport.schema.json"
    found = next(
        (b / relative for b in (Path("/"), *Path(__file__).resolve().parents) if (b / relative).exists()), None
    )
    if found is None:
        pytest.skip("packages/contracts не смонтирован")
    schema = json.loads(found.read_text(encoding="utf-8"))
    erp = next(rule for rule in schema["allOf"] if rule["if"]["properties"]["system"]["const"] == "erp")
    assert set(FEATURE_ALIASES) == set(erp["then"]["properties"]["function"]["enum"])
