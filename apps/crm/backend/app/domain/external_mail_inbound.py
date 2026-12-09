"""Приём почты общего ящика в центре внешних сервисов (W18A-P2, B-INB-5): строка здоровья.

Чистая функция: итог последнего опроса IMAP (`inbound_mailbox`: когда опрашивали, когда удачно,
причина сбоя словом-кодом) → `CheckResult`. CRM не ходит в ящик ради проверки: опрос раз в 2 минуты
и так входит в ящик, проверка читает его итог. Опрос не идёт дольше 10 минут — воркер не работает.

Короткие сбои сети (`unavailable`: обрыв при соединении, следующий опрос проходит) — не
предупреждение: «Внимание» поднимается, только когда успешного опроса не было дольше порога
(`imap_warn_after_minutes`, по умолчанию 15 минут); текст говорит, с какого времени. Вход и
настройка (`auth_failed`, `mailbox_missing`, …) сами не пройдут — их показываем сразу.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from app.domain.external_status import CheckResult, Metric
from app.domain.system_status import stuck_hint

KEY: Final = "mail_inbound"
STALE_AFTER: Final = timedelta(minutes=10)
#: Сеть недоступна дольше этого без единого успешного опроса — «Внимание».
WARN_AFTER: Final = timedelta(minutes=15)
#: Сбои этого вида случайны и проходят сами; остальные требуют действий человека.
TRANSIENT_KIND: Final = "unavailable"
_HINTS: Final = {
    "auth_failed": "Почтовый сервер не принял логин или пароль приложения — введите их заново в "
    "«Подключениях» → «Почта» → «Приём»",
    "mailbox_missing": "Нет такой папки в ящике — проверьте поле «Папка» (обычно INBOX)",
    "invalid_host": "Проверьте адрес сервера IMAP (например, imap.yandex.ru)",
    "tls_failed": "Не удалось установить защищённое соединение — проверьте порт и способ "
    "шифрования (993 — SSL)",
    "unavailable": "Сервер IMAP не отвечает — проверьте адрес и порт, затем «Проверить приём»",
}


@dataclass(frozen=True, slots=True)
class InboundFacts:
    configured: bool
    last_poll_at: datetime | None = None
    last_ok_at: datetime | None = None
    error_kind: str | None = None
    error: str | None = None
    waiting: int = 0
    # Воркер очереди жив по сердцебиению (None — неизвестно).
    worker_alive: bool | None = None
    # Сколько терпим сбои сети без успешного опроса.
    warn_after: timedelta = WARN_AFTER


def mail_inbound(f: InboundFacts, now: datetime) -> CheckResult:
    metrics: dict[str, Metric] = {"waiting": f.waiting}
    if not f.configured:
        return CheckResult(
            KEY,
            "off",
            "Не подключён — письма общего ящика не попадают в очередь «Входящая почта»",
            hint="Подключите приём в «Подключениях» → «Почта» → «Приём»",
            metrics=metrics,
            cause="not_configured",
        )
    if (
        f.error_kind == TRANSIENT_KIND
        and f.last_ok_at is not None
        and now - f.last_ok_at <= f.warn_after
    ):
        return CheckResult(
            KEY, "ok", f"Ящик опрашивается; ждут разбора: {f.waiting}", metrics=metrics
        )
    if f.error_kind is not None:
        since = (
            f"Ящик не открывается с {f.last_ok_at:%d.%m %H:%M} UTC (последний удачный опрос)"
            if f.error_kind == TRANSIENT_KIND and f.last_ok_at is not None
            else "Ящик не открывается — новые письма не попадают в очередь"
        )
        return CheckResult(
            KEY,
            "fail",
            since,
            error=f"{f.error_kind}: {f.error}" if f.error else f.error_kind,
            hint=_HINTS.get(f.error_kind, _HINTS["unavailable"]),
            metrics=metrics,
            cause=f"imap_{f.error_kind}",
        )
    if f.last_poll_at is None or now - f.last_poll_at > STALE_AFTER:
        return CheckResult(
            KEY,
            "warn",
            "Ящик давно не опрашивался",
            hint=stuck_hint(
                "Опрос ящика идёт задачей фонового обработчика раз в 2 минуты",
                "Запустить crm-worker вместе с ансамблем",
                f.worker_alive,
                stalled_note="предыдущий опрос не завершился и не даёт начаться новому",
            ),
            metrics=metrics,
            cause="job_stalled" if f.worker_alive else "queue_stuck",
        )
    return CheckResult(KEY, "ok", f"Ящик опрашивается; ждут разбора: {f.waiting}", metrics=metrics)
