"""Какая версия КП «заменила» эту — одно правило для проверки по QR (`/v/<код>`), личной ссылки (`/d/<токен>`) и страницы ERP."""

from __future__ import annotations

from typing import Optional


def newer_issued_quote(quote):
    """Ближайшая выпущенная клиенту (замороженная) версия заявки после этой — или `None`.

    «Отозвано нами» версия клиента не заменяет: он получил документ и тут же узнал, что тот отозван, а исправленного нет.
    Черновик не в счёт: у него нет `frozen_at`."""
    from django.db.models import Q
    from sales.models import Quote

    from crm.constants import QuoteStatusCode

    # Отказ директора КП клиенту не отправляет (как в `calculation.quote_sent_to_client`): такая версия ничего не заменяет
    issued = Q(frozen_at__isnull=False) | Q(
        status__code__in=(QuoteStatusCode.SENT, QuoteStatusCode.APPROVED, QuoteStatusCode.REJECTED)
    )
    directors_rejection = Q(status__code=QuoteStatusCode.REJECTED, director_decision="reject")
    return (
        Quote.objects.filter(deal_id=quote.deal_id, version__gt=quote.version)
        .filter(issued)
        .exclude(directors_rejection)
        .exclude(status__code=QuoteStatusCode.WITHDRAWN)
        .order_by("version")
        .first()
    )


def newer_issued_version(quote) -> Optional[int]:
    newer = newer_issued_quote(quote)
    return newer.version if newer else None
