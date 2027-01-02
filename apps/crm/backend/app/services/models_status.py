"""«Модели ИИ» (только чтение): роль → провайдер, модель, здоровье, расход за сутки; проверка.

Модели и провайдеры — из каталога LiteLLM (`/model/info`), ключи провайдеров сюда не попадают.
Здоровье — последнее состояние монитора (`system_alerts`, ключ `model:<alias>`); поверх него —
состояние провайдера из центра внешних сервисов и давность проверки (AI-KEY-ONE-1).
Проверка — один минимальный платный запрос (1 токен или эмбеддинг слова) по нажатию админа.
"""

import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Final, Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.alerts import MODEL_CHECK_FRESH, provider_problem
from app.domain.budget import Route
from app.domain.external_registry import vendor_of
from app.integrations.litellm import EMBED_ALIAS, GatewayError, GatewayStatusError, LlmGateway
from app.integrations.litellm_catalog import ModelEntry
from app.integrations.llm_usage import UsageEvent, UsageSink
from app.models.system import SystemAlert
from app.schemas.settings import ModelKeyMask
from app.schemas.spend import ModelStatus, ModelTestResult
from app.security.log_mask import mask_secrets

ALIASES: Final = ("dialog-model", "qualifier-model", "fallback-model", "embed-model", "judge-model")

ProviderProblem = Literal["key_rejected", "quota", "unavailable"]


class ServiceState(Protocol):
    """Что нужно от строки центра внешних сервисов."""

    @property
    def key(self) -> str: ...
    @property
    def state(self) -> str: ...
    @property
    def action(self) -> str | None: ...
    @property
    def cause_key(self) -> str: ...


def provider_problems(services: Sequence[ServiceState]) -> dict[str, ProviderProblem]:
    """Провайдер → почему его роли сейчас не «работают»; читается из строк `vendor.<провайдер>`."""
    out: dict[str, ProviderProblem] = {}
    for service in services:
        provider = vendor_of(service.key)
        if provider is None:
            continue
        if service.action == "enter_key":  # это действие есть только у отклонённого ключа
            out[provider] = "key_rejected"
        elif service.state in ("broken", "unstable") and service.cause_key.endswith(":quota"):
            out[provider] = "quota"
        elif service.state == "broken":
            out[provider] = "unavailable"
    return out


def statuses(
    entries: Mapping[str, ModelEntry],
    alerts: Mapping[str, SystemAlert],
    today: Mapping[str, float],
    keys: Mapping[str, ModelKeyMask] | None = None,
    *,
    now: datetime | None = None,
    provider_problems: Mapping[str, ProviderProblem] | None = None,
) -> list[ModelStatus]:
    aliases = list(ALIASES) + sorted(set(entries) - set(ALIASES))
    out: list[ModelStatus] = []
    for alias in aliases:
        entry = entries.get(alias)
        alert = alerts.get(f"model:{alias}")
        health = "unknown" if alert is None else ("problem" if alert.active else "ok")
        checked_at = alert.updated_at if alert is not None else None
        stale = now is not None and checked_at is not None and now - checked_at > MODEL_CHECK_FRESH
        provider = entry.provider if entry else None
        blocked = (provider_problems or {}).get(provider) if provider else None
        if blocked:
            health = "problem"
        elif stale and health == "ok":
            health = "unknown"
        mask = (keys or {}).get(alias)
        out.append(
            ModelStatus(
                alias=alias,
                provider=entry.provider if entry else None,
                model=entry.model if entry else None,
                health=health,
                health_detail=(
                    mask_secrets(alert.detail)
                    if alert is not None and alert.active and alert.detail
                    else None
                ),
                checked_at=checked_at,
                today_usd=round(today.get(alias, 0.0), 4),
                key_source=mask.source if mask else None,
                key_last4=mask.last4 if mask else None,
                api_base=entry.api_base if entry else None,
                provider_problem=blocked,
                check_stale=stale,
            )
        )
    return out


async def probe(client: LlmGateway, alias: str, usage: UsageSink | None) -> ModelTestResult:
    """Один минимальный запрос мимо резерва LiteLLM (`disable_fallbacks`): сбой виден честно."""
    started = time.monotonic()
    try:
        cost = await ping(client, alias, usage)
    except GatewayError as exc:
        detail = mask_secrets(f"{exc.status_code or type(exc).__name__}: {exc.message}")[:200]
        return ModelTestResult(
            alias=alias, ok=False, detail=detail, latency_ms=_ms(started), cost_usd=None
        )
    return ModelTestResult(
        alias=alias, ok=True, detail=None, latency_ms=_ms(started), cost_usd=cost
    )


async def ping(client: LlmGateway, alias: str, usage: UsageSink | None) -> float | None:
    """Платный запрос в 1 токен (или эмбеддинг слова); успешный — строка `probe` в учёте.

    Ошибку (`GatewayError`) пробрасывает: её разбирает вызывающий (кнопка «Проверить», монитор).
    """
    if alias == EMBED_ALIAS:
        embedded = await client.embed(["ping"], purpose="probe")
        model, spent = embedded.model, embedded.usage
    else:
        reply = await client.chat(
            alias,
            [{"role": "user", "content": "ping"}],
            purpose="probe",
            max_tokens=1,
            step="probe",
            disable_fallbacks=True,
        )
        model, spent = reply.model, reply.usage
    cost = float(spent.cost_usd) if spent.cost_usd is not None else None
    if usage is not None:
        event = UsageEvent("probe", alias, model, spent.input_tokens, spent.output_tokens, cost)
        await usage.record(event)
    return cost


class RouteGuard(Protocol):
    async def route(self, alias: str, *, allows_fallback: bool) -> Route: ...


async def monitor_probe(
    client: LlmGateway, aliases: Sequence[str], usage: UsageSink | None, guard: RouteGuard
) -> dict[str, str | None]:
    """Часовая проверка монитора: по алиасу — проблема провайдера или None (всё хорошо).

    Вызовы учитываются как любые другие (`llm_usage`, purpose `probe`) и проходят BudgetGuard:
    провайдер сверх дневного лимита не проверяется (алиас не попадает в результат — состояние
    алерта не меняется). Таймаут/сеть — тоже без результата: причина неизвестна.
    """
    result: dict[str, str | None] = {}
    for alias in aliases:
        if await guard.route(alias, allows_fallback=False) is Route.UNAVAILABLE:
            continue
        try:
            await ping(client, alias, usage)
            result[alias] = None
        except GatewayStatusError as exc:
            result[alias] = provider_problem(exc.status_code, exc.message)
        except GatewayError:
            continue
    return result


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


async def record_probe(
    session: AsyncSession, alias: str, ok: bool, detail: str | None, now: datetime
) -> None:
    """Результат «Проверить» — в состояние монитора (`system_alerts`, `model:<alias>`).

    Тогда «Состояние системы», чек-лист и «Модели ИИ» показывают одно и то же. `sent_at`
    не трогаем: о новом сбое в канал по-прежнему сообщает монитор.
    """
    key = f"model:{alias}"
    row = await session.get(SystemAlert, key)
    if row is None:
        row = SystemAlert(key=key, active=False)
        session.add(row)
    if ok:
        if row.active:
            row.active, row.resolved_at, row.first_seen_at, row.sent_at = False, now, None, None
        row.detail = None
    else:
        if not row.active:
            row.active, row.first_seen_at, row.sent_at, row.resolved_at = True, now, None, None
        row.detail = detail
    row.updated_at = now
