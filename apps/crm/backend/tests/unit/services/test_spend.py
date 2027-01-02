"""«Расходы» и «Модели ИИ»: сборка отчёта, каталог LiteLLM, статусы, проверка, запись учёта."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest

from app.domain import external_vendor
from app.integrations.litellm_catalog import ModelEntry, parse_model_info
from app.integrations.llm_usage import UsageEvent
from app.models.system import SystemAlert
from app.schemas.settings import ModelKeyMask
from app.schemas.spend import ModelStatus
from app.services import models_status
from app.services.llm_usage import DbUsageRecorder
from app.services.spend import provider_rows, series
from tests.gateway_proxy import Proxy

MODEL_INFO = {
    "data": [
        {
            "model_name": "dialog-model",
            "litellm_params": {"model": "anthropic/claude-sonnet-5-5", "api_key": "sk-secret"},
            "model_info": {"litellm_provider": "anthropic"},
        },
        {"model_name": "embed-model", "litellm_params": {"model": "gemini/gemini-embedding-2"}},
        {"model_name": "bare", "litellm_params": {"model": "gpt-x"}},
        {"model_name": 7},
        "junk",
    ]
}


def test_parse_model_info_takes_provider_and_model_only() -> None:
    entries = parse_model_info(MODEL_INFO)
    assert entries == {
        "dialog-model": ModelEntry("dialog-model", "anthropic", "anthropic/claude-sonnet-5-5"),
        "embed-model": ModelEntry("embed-model", "gemini", "gemini/gemini-embedding-2"),
        "bare": ModelEntry("bare", None, "gpt-x"),
    }
    assert "sk-secret" not in repr(entries)


def test_series_fills_empty_days() -> None:
    by_day = {date(2026, 10, 11): {"work": 0.5, "test": 0.25}}
    rows = series(date(2026, 10, 12), 3, by_day)
    assert [(r.day.day, r.work_usd, r.test_usd) for r in rows] == [
        (10, 0.0, 0.0),
        (11, 0.5, 0.25),
        (12, 0.0, 0.0),
    ]


def test_provider_rows_union_of_limits_and_spend() -> None:
    rows = provider_rows({"anthropic": 3.0, "gemini": 1.0}, {"openai": 0.1, "anthropic": 1.5})
    assert [(r.provider, r.spent_usd, r.limit_usd) for r in rows] == [
        ("anthropic", 1.5, 3.0),
        ("gemini", 0.0, 1.0),
        ("openai", 0.1, 0.0),
    ]


def test_statuses_health_from_monitor() -> None:
    now = datetime(2026, 10, 12, tzinfo=UTC)
    alerts = {
        "model:dialog-model": SystemAlert(
            key="model:dialog-model", active=True, detail="нет кредитов", updated_at=now
        ),
        "model:fallback-model": SystemAlert(
            key="model:fallback-model", active=False, updated_at=now
        ),
    }
    entries = {"dialog-model": ModelEntry("dialog-model", "anthropic", "anthropic/x")}
    rows = {r.alias: r for r in models_status.statuses(entries, alerts, {"dialog-model": 0.4})}
    assert (rows["dialog-model"].health, rows["dialog-model"].health_detail) == (
        "problem",
        "нет кредитов",
    )
    assert rows["dialog-model"].today_usd == 0.4
    assert rows["fallback-model"].health == "ok"
    assert (rows["embed-model"].health, rows["embed-model"].provider) == ("unknown", None)


def test_health_detail_from_monitor_is_masked() -> None:
    """Сырой текст провайдера в «Требует внимания» идёт только замаскированным (W15-H3)."""
    now = datetime(2026, 10, 12, tzinfo=UTC)
    raw = "401: Error code: 401 - Authorization: Bearer sk-ant-abcdef0123456789 rejected"
    alerts = {
        "model:dialog-model": SystemAlert(
            key="model:dialog-model", active=True, detail=raw, updated_at=now
        )
    }
    entries = {"dialog-model": ModelEntry("dialog-model", "anthropic", "anthropic/x")}
    row = next(r for r in models_status.statuses(entries, alerts, {}) if r.alias == "dialog-model")
    assert row.health_detail is not None
    assert "sk-ant-abcdef" not in row.health_detail
    assert "401" in row.health_detail


def llm(fail: bool = False) -> Proxy:
    def answer(path: str, body: dict[str, Any]) -> httpx.Response:
        if fail:
            raise httpx.ConnectError("down")
        headers = {"x-litellm-response-cost": "0.00001"}
        if path.endswith("/embeddings"):
            data = [{"index": 0, "embedding": [1.0]}]
            return httpx.Response(200, json={"model": "served", "data": data}, headers=headers)
        choice = {"message": {"content": "ok"}}
        payload = {"model": "served", "choices": [choice]}
        return httpx.Response(200, json=payload, headers=headers)

    return Proxy(answer)


class Sink:
    def __init__(self) -> None:
        self.events: list[UsageEvent] = []

    async def record(self, event: UsageEvent) -> None:
        self.events.append(event)


@pytest.mark.parametrize("alias", ["dialog-model", "embed-model"])
async def test_probe_is_minimal_and_recorded(alias: str) -> None:
    proxy, sink = llm(), Sink()
    result = await models_status.probe(proxy.client(), alias, sink)
    assert result.ok is True
    assert result.cost_usd == pytest.approx(0.00001)
    sent = proxy.bodies[0]
    assert sent["metadata"]["tags"] == ["system=crm", "feature=probe", f"model={alias}"]
    if alias == "embed-model":
        assert sent["input"] == ["ping"]
        assert "disable_fallbacks" not in sent
    else:
        assert (sent["max_tokens"], sent["disable_fallbacks"]) == (1, True)
    assert [(e.purpose, e.alias) for e in sink.events] == [("probe", alias)]


async def test_probe_failure_is_reported_not_raised() -> None:
    sink = Sink()
    result = await models_status.probe(llm(fail=True).client(), "dialog-model", sink)
    assert result.ok is False
    assert result.detail == "GatewayConnectionError: Connection error."
    assert sink.events == []


async def test_recorder_never_breaks_the_call() -> None:
    def broken_sessions() -> Any:
        raise RuntimeError("db down")

    recorder = DbUsageRecorder(cast(Any, broken_sessions), None)
    await recorder.record(UsageEvent("dialog", "dialog-model", "m", 1, 1, 0.1))


def test_statuses_expose_key_mask_but_no_key() -> None:
    now = datetime(2026, 10, 12, tzinfo=UTC)
    keys = {
        "dialog-model": ModelKeyMask(source="crm", last4="4321", updated_at=now),
        "fallback-model": ModelKeyMask(source="env", updated_at=now),
    }
    rows = {r.alias: r for r in models_status.statuses({}, {}, {}, keys)}
    assert (rows["dialog-model"].key_source, rows["dialog-model"].key_last4) == ("crm", "4321")
    assert (rows["fallback-model"].key_source, rows["fallback-model"].key_last4) == ("env", None)
    assert (rows["embed-model"].key_source, rows["embed-model"].key_last4) == (None, None)
    assert set(rows["dialog-model"].model_dump()) == {
        "alias",
        "provider",
        "model",
        "health",
        "health_detail",
        "checked_at",
        "today_usd",
        "key_source",
        "key_last4",
        "api_base",
        "provider_problem",
        "check_stale",
    }


def _entry(alias: str, provider: str) -> ModelEntry:
    return ModelEntry(alias=alias, provider=provider, model=f"{provider}/demo")


def _ok_alert(alias: str, at: datetime) -> SystemAlert:
    return SystemAlert(key=f"model:{alias}", active=False, detail=None, updated_at=at)


def test_rejected_provider_key_takes_works_away_from_every_role_of_the_provider() -> None:
    """Одна роль провайдера проверена «хорошо» два месяца назад, другая — только что: обе не
    «Работает», пока центр внешних сервисов считает ключ провайдера отклонённым (AI-KEY-ONE-1)."""
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    entries = {
        "dialog-model": _entry("dialog-model", "anthropic"),
        "qualifier-model": _entry("qualifier-model", "anthropic"),
        "intake-model": _entry("intake-model", "anthropic"),
        "fallback-model": _entry("fallback-model", "gemini"),
    }
    alerts = {
        "model:dialog-model": _ok_alert("dialog-model", now),
        "model:qualifier-model": _ok_alert("qualifier-model", now - timedelta(days=66)),
        "model:fallback-model": _ok_alert("fallback-model", now),
    }
    rows = {
        r.alias: r
        for r in models_status.statuses(
            entries, alerts, {}, now=now, provider_problems={"anthropic": "key_rejected"}
        )
    }
    for alias in ("dialog-model", "qualifier-model", "intake-model"):
        assert (rows[alias].health, rows[alias].provider_problem) == ("problem", "key_rejected")
    assert (rows["fallback-model"].health, rows["fallback-model"].provider_problem) == ("ok", None)


def test_check_older_than_the_probe_period_is_not_works() -> None:
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    entries = {"qualifier-model": _entry("qualifier-model", "anthropic")}
    old = {"model:qualifier-model": _ok_alert("qualifier-model", now - timedelta(days=66))}
    fresh = {"model:qualifier-model": _ok_alert("qualifier-model", now - timedelta(minutes=59))}

    def row(alerts: dict[str, SystemAlert]) -> ModelStatus:
        found = models_status.statuses(entries, alerts, {}, now=now)
        return next(r for r in found if r.alias == "qualifier-model")

    assert (row(old).health, row(old).check_stale) == ("unknown", True)
    assert row(old).checked_at == now - timedelta(days=66)  # дата остаётся на экране
    assert (row(fresh).health, row(fresh).check_stale) == ("ok", False)
    broken = {
        "model:qualifier-model": SystemAlert(
            key="model:qualifier-model",
            active=True,
            detail="x",
            updated_at=now - timedelta(days=1),
        )
    }
    assert row(broken).health == "problem"  # старый сбой не становится «нет данных»


def test_provider_problems_follow_the_external_services_center() -> None:
    def service(
        key: str, state: str, action: str | None, cause: str = "provider_errors"
    ) -> SimpleNamespace:
        return SimpleNamespace(key=key, state=state, action=action, cause_key=f"{key}:{cause}")

    # кончились кредиты или квота — ждать бесполезно, это отдельная причина
    for state in ("broken", "unstable"):
        assert models_status.provider_problems(
            [service("vendor.openai", state, "write_owner", "quota")]
        ) == {"openai": "quota"}

    assert models_status.provider_problems(
        [
            service("vendor.anthropic", "broken", "enter_key"),
            service("vendor.gemini", "broken", "write_owner"),
            service("vendor.openai", "unstable", "recheck"),
            service("smtp", "broken", "reconnect"),
        ]
    ) == {"anthropic": "key_rejected", "gemini": "unavailable"}
    assert models_status.provider_problems(
        [service("vendor.anthropic", "unstable", "enter_key")]
    ) == {"anthropic": "key_rejected"}
    assert (
        models_status.provider_problems([service("vendor.anthropic", "expected", "recheck")]) == {}
    )


def test_quota_sentence_of_a_role_is_the_one_of_the_service_row() -> None:
    """Один текст на строку сервиса и строку роли (AI-KEY-ONE-1)."""
    locale = Path(__file__).resolve().parents[5] / "platform/web/src/shared/i18n/ru"
    models = json.loads((locale / "integrations.json").read_text(encoding="utf-8"))["models"]
    assert models["problem"]["quota"] == external_vendor._HINTS["quota"] + "."
