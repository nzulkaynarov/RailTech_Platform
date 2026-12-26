"""Перепроверка сохранённых писем кабинета по их стороне (ADR-0026 п. 2): отправитель или адресат — из EDS.

Считает, что сделала бы, и меняет только с `apply`. Сторона без ссылки на компанию и без ИНН («не опознана») может быть
самой компанией, названной в письме текстом: такие строки убираются только с `remove_unidentified`. Убранную строку
заново никто не пришлёт. Письмо, которого EDS не знает или по которому не ответил, не трогается. Строка, изменившаяся,
пока отвечал EDS (пришло событие), тоже не трогается — повторить запуск.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from django.db import transaction
from django.utils import timezone
from parties.models import Company
from portal.models import PortalLetter
from portal.services import letters


@dataclass
class Report:
    total: int = 0
    stays: int = 0
    moves: int = 0
    no_company: int = 0
    unidentified: int = 0
    project_detached: int = 0
    unknown_to_eds: int = 0
    changed_meanwhile: int = 0
    not_checked: int = 0
    changed: int = 0


def recheck(report: Report, *, apply: bool = False, remove_unidentified: bool = False) -> None:
    """Заполняет `report` по ходу: при `LetterPartyRouteMissing` в нём остаётся сделанное до отказа."""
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
        company_id, inn = party
        company = None
        if not company_id and not inn:
            report.unidentified += 1
            if not remove_unidentified:
                continue
        else:
            company = letters.party_company(company_id, inn)
            if company is None:
                report.no_company += 1
        detach = False
        if company is not None:
            moved = company.pk != row.company_id
            detach = row.deal is not None and row.deal.company_id != company.pk
            report.moves += moved
            report.stays += not moved
            report.project_detached += detach
            if not moved and not detach:
                continue
        if apply:
            if _write(row, company, detach=detach):
                report.changed += 1
            else:
                report.changed_meanwhile += 1


def _write(seen: PortalLetter, company: Optional[Company], *, detach: bool) -> bool:
    """Одна строка — одна транзакция под блокировкой; `False` — строка уже не та, о которой спрашивали EDS."""
    with transaction.atomic():
        row = PortalLetter.objects.select_for_update().filter(pk=seen.pk).first()
        if row is None or (row.company_id, row.deal_id, row.updated_at) != (
            seen.company_id,
            seen.deal_id,
            seen.updated_at,
        ):
            return False
        if company is None:
            letters.drop_row(row)
            return True
        moved = company.pk != row.company_id
        changes = {"company": company, "updated_at": timezone.now()}
        if detach:
            changes["deal"] = None
        PortalLetter.objects.filter(pk=row.pk).update(**changes)
        if moved:
            letters.sync_answer(row.in_reply_to_eds_id or row.eds_id)
        return True
