"""Итог письма по журналу писем: «передано почте» не значит «отправлено» (ФРОНТ-1.6, ui-standard §14.1).

Письмо уходит через почтовый сервис CRM: `EmailLog` создаётся в `QUEUED`, итог (`SENT` или `FAILED` с причиной) приходит
событием позже. Экран говорит «отправлено» только по `SENT`; до итога — «в очереди»; сбой — «не отправлено» с кодом причины.
"""

from datetime import datetime, timedelta
from typing import Optional

QUEUED, SENT, FAILED = "queued", "sent", "failed"


def fact_of_log(log) -> tuple[str, str]:
    """(состояние, код причины) по строке журнала писем."""
    from core.models import EmailLog

    if log.status == EmailLog.STATUS_SENT:
        return SENT, ""
    if log.status == EmailLog.STATUS_QUEUED:
        return QUEUED, ""
    return FAILED, (log.error or "").split(":", 1)[0].strip()


def logged_fact(
    template: str, address: str, since: Optional[datetime], *, until: Optional[datetime] = None
) -> Optional[tuple[str, str]]:
    """(состояние, код причины) последнего письма по шаблону этому адресу, созданного с минуты до `since`; письма в
    журнале нет — `None`. `until` ограничивает окно сверху (письмо по конкретной передаче).

    Адрес сравнивается без учёта регистра: `send_templated_email` хранит адреса как переданы, а `@>` Postgres различает
    регистр. Где у записи есть ссылка на строку журнала, читают её (`fact_of_log`), а это — запасной путь."""
    from core.models import EmailLog

    wanted = (address or "").strip().lower()
    if since is None or not wanted:
        return None
    rows = EmailLog.objects.filter(template=template, created_at__gte=since - timedelta(minutes=1))
    if until is not None:
        rows = rows.filter(created_at__lte=until + timedelta(minutes=1))
    for log in rows.order_by("-id"):
        if any(str(a).strip().lower() == wanted for a in (log.to_emails or [])):
            return fact_of_log(log)
    return None


def delivery_fact(
    template: str, address: str, since: Optional[datetime], *, until: Optional[datetime] = None
) -> tuple[str, str]:
    """То же, но письма в журнале ещё нет — «в очереди»: итога нет, «отправлено» писать нельзя."""
    return logged_fact(template, address, since, until=until) or (QUEUED, "")
