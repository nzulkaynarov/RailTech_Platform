"""Перепроверка сохранённых писем кабинета по их стороне (ADR-0026 п. 2): отправитель или адресат — из EDS.

Считает, сколько строк остаётся, переезжает и убирается; меняет только с `apply`. Письмо, которого EDS не знает, и письмо,
по которому EDS не ответил, не трогаются — без ответа EDS судить не о чем.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone
from portal.models import PortalLetter
from portal.services import letters


@dataclass
class Report:
    total: int = 0
    stays: int = 0
    moves: int = 0
    removed: int = 0
    project_detached: int = 0
    unknown_to_eds: int = 0
    not_checked: int = 0


def recheck(*, apply: bool = False) -> Report:
    report = Report()
    for pk in list(PortalLetter.objects.order_by("pk").values_list("pk", flat=True)):
        row = PortalLetter.objects.filter(pk=pk).select_related("deal").first()
        if row is None:
            continue
        report.total += 1
        try:
            party = letters.letter_party(row)
        except letters.LetterFileUnavailable:
            report.not_checked += 1
            continue
        if party is None:
            report.unknown_to_eds += 1
            continue
        company = letters.party_company(*party)
        if company is None:
            report.removed += 1
            if apply:
                with transaction.atomic():
                    letters.drop_row(row)
            continue
        moved = company.pk != row.company_id
        detach = row.deal is not None and row.deal.company_id != company.pk
        report.moves += moved
        report.stays += not moved
        report.project_detached += detach
        if apply and (moved or detach):
            with transaction.atomic():
                changes = {"company": company, "updated_at": timezone.now()}
                if detach:
                    changes["deal"] = None
                PortalLetter.objects.filter(pk=row.pk).update(**changes)
                if moved:
                    letters.sync_answer(row.in_reply_to_eds_id or row.eds_id)
    return report
