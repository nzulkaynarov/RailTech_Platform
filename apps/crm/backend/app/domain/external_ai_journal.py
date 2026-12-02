"""Строка «Журнал ИИ» центра внешних сервисов (ADR-0035, срез ИИ-1).

Журнал вызовов моделей всех систем ведёт шлюз: штатная запись в Langfuse и обработчик паспорта
вызова. Строка отвечает на один вопрос — «ведётся ли журнал»: у шлюза должны быть обработчик и
ключи журнала; если вызовы идут, в журнале должна быть запись не раньше последнего вызова минус
`STALE_AFTER`. Источники: настройки шлюза (`/get/config/callbacks`), журнал расходов шлюза
(последний вызов) и Langfuse (есть ли запись в окне); платных вызовов моделей нет.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from app.domain.external_status import CheckResult
from app.domain.system_status import hosting_hint

KEY: Final = "ai_journal"
#: Запись в журнале может отставать от вызова не дольше этого; дольше — журнал не ведётся.
STALE_AFTER: Final = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class AiJournalFacts:
    gateway_known: bool = True  # шлюз ответил на запрос настроек
    handler: bool = False  # обработчик паспорта подключён
    keys: bool = False  # штатная запись Langfuse с ключами подключена
    last_call_at: datetime | None = None  # последний вызов модели за сутки
    # В журнале есть запись не раньше «последний вызов минус STALE_AFTER»; None — Langfuse молчит.
    written_since_call: bool | None = None


def ai_journal(f: AiJournalFacts, now: datetime) -> CheckResult:
    if not f.gateway_known:
        return CheckResult(KEY, "unknown", "Шлюз моделей не ответил — журнал ИИ не проверен")
    if not (f.handler and f.keys):
        missing = "обработчика паспорта вызова" if not f.handler else "ключей журнала (Langfuse)"
        return CheckResult(
            KEY,
            "fail",
            f"Журнал ИИ не ведётся: у шлюза нет {missing}",
            hint=hosting_hint(
                f"У шлюза моделей нет {missing}, вызовы ИИ не попадают в журнал",
                "Задать CRM_LANGFUSE_PUBLIC_KEY и CRM_LANGFUSE_SECRET_KEY в .env сервера "
                "и пересобрать шлюз (litellm)",
            ),
            cause="ai_journal_off",
        )
    metrics = {"last_call": f.last_call_at.isoformat() if f.last_call_at else None}
    if f.last_call_at is None:
        return CheckResult(
            KEY, "ok", "Журнал ИИ подключён, вызовов за сутки не было", metrics=metrics
        )
    if f.written_since_call is None:
        return CheckResult(
            KEY,
            "ok",
            "Журнал ИИ подключён; свежесть записей не проверена — Langfuse не ответил",
            metrics=metrics,
        )
    if not f.written_since_call:
        return CheckResult(
            KEY,
            "fail",
            "Журнал ИИ не ведётся: вызовы идут "
            f"(последний {f.last_call_at:%d.%m %H:%M} UTC), записей нет",
            hint=hosting_hint(
                "Вызовы моделей идут, а в журнале ИИ (Langfuse) новых записей нет",
                "Проверить Langfuse (langfuse-web, langfuse-worker) и ключи журнала "
                "у шлюза (litellm)",
            ),
            metrics=metrics,
            cause="ai_journal_stale",
        )
    return CheckResult(KEY, "ok", "Журнал ИИ ведётся", metrics=metrics)
