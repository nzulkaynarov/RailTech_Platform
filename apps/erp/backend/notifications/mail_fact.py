"""Итог письма по журналу писем: «передано почте» не значит «отправлено» (ФРОНТ-1.6, ui-standard §14.1).

Письмо уходит через почтовый сервис CRM: `EmailLog` создаётся в `QUEUED`, итог (`SENT` или `FAILED` с причиной) приходит
событием позже. Экран говорит «отправлено» только по `SENT`; до итога — «в очереди»; сбой — «не отправлено» с кодом причины.
"""

from datetime import datetime, timedelta
from typing import Optional

QUEUED, SENT, FAILED = "queued", "sent", "failed"


def logged_fact(
    template: str, address: str, since: Optional[datetime], *, until: Optional[datetime] = None
) -> Optional[tuple[str, str]]:
    """(состояние, код причины) последнего письма по шаблону этому адресу, созданного с минуты до `since`; письма в
    журнале нет — `None`. `until` ограничивает окно сверху (письмо по конкретной передаче)."""
    from core.models import EmailLog

    if since is None or not (address or "").strip():
        return None
    rows = EmailLog.objects.filter(
        template=template,
        to_emails__contains=[address.strip().lower()],
        created_at__gte=since - timedelta(minutes=1),
    )
    if until is not None:
        rows = rows.filter(created_at__lte=until + timedelta(minutes=1))
    log = rows.order_by("-id").first()
    if log is None:
        return None
    if log.status == EmailLog.STATUS_SENT:
        return SENT, ""
    if log.status == EmailLog.STATUS_QUEUED:
        return QUEUED, ""
    return FAILED, (log.error or "").split(":", 1)[0].strip()


def delivery_fact(
    template: str, address: str, since: Optional[datetime], *, until: Optional[datetime] = None
) -> tuple[str, str]:
    """То же, но письма в журнале ещё нет — «в очереди»: итога нет, «отправлено» писать нельзя."""
    return logged_fact(template, address, since, until=until) or (QUEUED, "")
