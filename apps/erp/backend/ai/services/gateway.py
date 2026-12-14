"""Вызовы моделей ERP через общий клиент шлюза `packages/rt-ai` (ADR-0035, AI-CLIENT-ERP).

Своего HTTP-клиента шлюза и своей маски в ERP нет: паспорт вызова, политика защиты данных до модели (обратимые токены
`[вид-N]`, значения возвращаются в ответе), ретраи и разбор ответа — в `rt_ai.client.GatewayClient`. Здесь остаётся
то, что принадлежит домену: функция → алиас (четыре алиаса ERP), промпты и схемы ответа, бюджет дня, журнал `ai.AICall`,
отказ скана при «Строгой» политике и перевод результата клиента в статусы ERP.

Паспорт собирает код из контекста задачи (`ai.services.context.trace_scope`), не модель и не тело запроса: сессия и трейс =
id задачи, автор — сотрудник (или пользователь Кабинета, или правило системы вне задачи), запись — вид и id из контекста
(по умолчанию вид по функции, id задачи). Журнал расхода, метки и трейсы Langfuse пишет шлюз по паспорту; ERP с Langfuse
напрямую не говорит. Адрес и ключ шлюза — прежние `LITELLM_BASE_URL` и `LITELLM_API_KEY`.

Структурный вывод — `response_format: json_schema`. Ошибки — логируемый no-op: `JsonResult` со статусом, сервис возвращает
нейтральный результат и никогда не роняет задачу. Исключение одно — исчерпанный бюджет (`AIBudgetExceeded`).
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Final

import httpx
from django.conf import settings
from rt_ai.client import GatewayClient, GatewayConfig, Result, Usage
from rt_ai.passport import Author, Passport, PromptRef, RecordRef

from core.external_status import is_enabled

from .budget import assert_budget_available
from .context import CallTrace, current_trace
from .errors import AI_BAD_RESPONSE, AI_GATEWAY_ERROR, AI_GATEWAY_UNAVAILABLE, AI_POLICY_STRICT, AIBudgetExceeded
from .ledger import CallRecord, CallUsage, record_call
from .prompts import Prompt

logger = logging.getLogger(__name__)

INTAKE_MODEL = "intake-model"
MATCH_MODEL = "match-model"
DRAFT_MODEL = "draft-model"
ENRICH_MODEL = "enrich-model"

#: Функция → алиас (DECISIONS 2026-10-14, по рекомендации). Новая функция без строки здесь не
#: позовёт модель: `alias_for` бросит KeyError — ошибка кода, а не тихий выбор модели. Имена функций — перечень ERP в
#: `packages/contracts/ai/call-passport.schema.json`.
FEATURE_ALIASES: dict[str, str] = {
    "intake": INTAKE_MODEL,  # файл клиента (Excel/CSV/PDF/фото) → строки запроса
    "compose": INTAKE_MODEL,  # свободный текст → строки запроса
    "preflight": INTAKE_MODEL,  # советы по качеству строк запроса
    "extract": INTAKE_MODEL,  # договор/встречный счёт → денежные поля
    "match": MATCH_MODEL,  # строки запроса → позиции каталога (и черновик КП)
    "canonicalize": MATCH_MODEL,  # нормализация наименований для поиска
    "hs": MATCH_MODEL,  # подбор кода ТН ВЭД из кандидатов справочника
    "diff": DRAFT_MODEL,  # КП против запроса: смысловые расхождения
    "enrich": ENRICH_MODEL,  # черновик карточки товара/услуги
    "price_list": ENRICH_MODEL,  # прайс-лист поставщика → строки каталога
    "letter_header": INTAKE_MODEL,  # входящее письмо → шапка (кто, номер, тема, суть, срок); контрагента сопоставляет код
}

#: Вид записи паспорта по функции, если задача не назвала запись сама (`trace_scope(record_kind=…)`).
FEATURE_RECORD_KINDS: Final[dict[str, str]] = {
    "intake": "request",
    "compose": "request",
    "preflight": "request",
    "extract": "document",
    "match": "request",
    "canonicalize": "catalog_item",
    "hs": "catalog_item",
    "diff": "quote",
    "enrich": "catalog_item",
    "price_list": "import",
    "letter_header": "letter",
}

AD_HOC_SESSION: Final = "adhoc"
AD_HOC_RULE: Final = "erp-adhoc"

#: Транспорт HTTP клиента шлюза: тесты подменяют его (`ai.testing.FakeGateway` — `httpx.BaseTransport`), корневой conftest
#: блокирует; пусто — настоящая сеть (evals).
TRANSPORT: httpx.BaseTransport | None = None


def alias_for(feature: str) -> str:
    return FEATURE_ALIASES[feature]


@dataclass(frozen=True)
class JsonCall:
    """Один структурный вызов: системный промпт из файла + данные пользователя отдельным блоком."""

    feature: str
    prompt: Prompt
    system: str
    user_content: list[dict]
    schema: dict
    max_tokens: int
    retries: int = 0


@dataclass(frozen=True)
class JsonResult:
    status: str  # ok | refusal | invalid_json | error | disabled
    data: dict | None = None
    error_code: str = ""
    usage: CallUsage = field(default_factory=CallUsage)

    @property
    def ok(self) -> bool:
        return self.status == "ok" and isinstance(self.data, dict)


def trace_id_for(session_id: str) -> str:
    """Один трейс Langfuse на задачу: 32 hex из UUID задачи или из хэша иного идентификатора."""
    try:
        return uuid.UUID(session_id).hex
    except ValueError:
        return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]


def _author(trace: CallTrace | None, call: JsonCall) -> Author:
    if trace is None:
        return Author("system_rule", rule=AD_HOC_RULE)
    if trace.user_label:
        return Author("cabinet_user" if trace.author_kind == "cabinet_user" else "employee", id=trace.user_label)
    if trace.user_id:
        return Author("employee", id=f"erp-staff-{trace.user_id}")
    return Author("system_rule", rule=f"erp.{trace.job_feature or call.feature}")


def build_passport(call: JsonCall, trace: CallTrace | None) -> Passport:
    """Паспорт вызова (ADR-0035 п. 1) из контекста задачи. Без политики в контексте — «Деловая», как прежде у шлюза."""
    session_id = trace.session_id if trace else AD_HOC_SESSION
    policy = trace.pii_policy if trace is not None and trace.pii_policy is not None else "business"
    return Passport(
        system="erp",
        function=call.feature,
        model_alias=alias_for(call.feature),
        prompt=PromptRef(call.prompt.name, call.prompt.version),
        session_id=session_id,
        trace_id=trace_id_for(session_id),
        author=_author(trace, call),
        record=RecordRef(
            (trace.record_kind if trace else "") or FEATURE_RECORD_KINDS[call.feature],
            (trace.record_id if trace else "") or session_id,
        ),
        pii_policy="business" if policy == "business" else "strict",  # неизвестное значение — как «Строгая»
    )


def _client(retries: int) -> GatewayClient:
    config = GatewayConfig(
        base_url=settings.LITELLM_BASE_URL,
        api_key=settings.LITELLM_API_KEY,
        timeout_s=settings.AI_REQUEST_TIMEOUT,
        retries=retries,
    )
    return GatewayClient(config, sync_transport=TRANSPORT)


def _usage(usage: Usage, latency_ms: int) -> CallUsage:
    return CallUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=usage.cost_usd,
        latency_ms=latency_ms,
    )


def _interpret(result: Result) -> tuple[str, dict | None, str]:
    """Результат клиента rt-ai → (статус ERP, данные, код ошибки). Без исключений."""
    if result.status == "ok":
        return "ok", result.data, ""
    if result.status == "refusal":
        return "refusal", None, ""
    if result.status == "invalid" or result.error_code == "bad_response":
        return "invalid_json", None, AI_BAD_RESPONSE
    if result.error_code == "unavailable":
        return "error", None, AI_GATEWAY_UNAVAILABLE
    return "error", None, AI_GATEWAY_ERROR


def _record(call: JsonCall, status: str, error_code: str, usage: CallUsage) -> None:
    trace = current_trace()
    if trace is not None:
        trace.add_call(prompt=call.prompt.name, version=call.prompt.version, usage=usage, error_code=error_code)
    record_call(
        CallRecord(
            session_id=trace.session_id if trace else AD_HOC_SESSION,
            user_id=trace.user_id if trace else None,
            feature=call.feature,
            alias=alias_for(call.feature),
            prompt_name=call.prompt.name,
            prompt_version=call.prompt.version,
            status=status,
            error_code=error_code,
            usage=usage,
        )
    )


def call_json(call: JsonCall) -> JsonResult:
    """Структурный вызов модели через шлюз. Никогда не бросает, кроме ``AIBudgetExceeded``."""
    if not getattr(settings, "AI_IMPORT_ENABLED", False):
        return JsonResult(status="disabled", error_code=AI_GATEWAY_UNAVAILABLE)
    if not is_enabled("litellm"):  # выключатель из CRM (M3-ERP-06): вызова нет, ни платного, ни в журнале
        return JsonResult(status="disabled", error_code=AI_GATEWAY_UNAVAILABLE)
    assert_budget_available()
    trace = current_trace()
    if trace is not None and trace.pii_policy is not None and trace.pii_policy != "business":
        # «Строгая» (и неизвестное значение): скан или фото в модель не уходит — файл читается кодом (ADR-0034 §8).
        if any(block.get("type") != "text" for block in call.user_content):
            return JsonResult(status="disabled", error_code=AI_POLICY_STRICT)
    passport = build_passport(call, trace)
    started = time.monotonic()
    result = _client(call.retries).call_json_sync(
        passport,
        system=call.system,
        user_content=call.user_content,
        schema=call.schema,
        max_tokens=call.max_tokens,
    )
    usage = _usage(result.usage, int((time.monotonic() - started) * 1000))
    if result.status == "budget":
        _record(call, "budget", AIBudgetExceeded.code, usage)
        raise AIBudgetExceeded("litellm-key")
    status, data, error_code = _interpret(result)
    _record(call, status, error_code, usage)
    _log_outcome(call, status, result, usage)
    return JsonResult(status=status, data=data, error_code=error_code, usage=usage)


def _log_outcome(call: JsonCall, status: str, result: Result, usage: CallUsage) -> None:
    if status == "ok":
        logger.info(
            "AI %s ok: model=%s in=%s out=%s cost=%s prompt=%s@%s",
            call.feature,
            alias_for(call.feature),
            usage.input_tokens,
            usage.output_tokens,
            usage.cost_usd,
            call.prompt.name,
            call.prompt.version,
        )
        return
    logger.warning("AI %s %s (%s)", call.feature, status, result.error_code or "-")


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}
