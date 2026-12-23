"""Сверка контактов CRM со связями ERP (PTY-16, срез 3): только чтение.

Пока человек переезжает в ERP, у переданного клиента имя, должность, e-mail и телефон контакта
записаны дважды, и стороны могли разойтись. Сверка считает расхождения до того, как ERP начнёт
переписывать копию CRM: по полям — «разные», «в ERP пусто», «в CRM пусто»; разные непустые
значения — списком пар id. Значения полей в отчёт и журнал не попадают. Ничего не пишется ни в
CRM, ни в ERP.
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ErpRateLimitedError
from app.domain.person_keys import normalize_email, normalize_phone
from app.integrations.erp_contacts import ErpContactLink, ErpContactsReader
from app.models.clients import Client, ClientContact

logger = structlog.get_logger(__name__)

FIELDS = ("name", "position", "email", "phone")
RATE_LIMIT_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class CrmContactValues:
    id: int
    erp_company_id: int
    name: str
    position: str | None
    email: str | None
    phone: str | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Mismatch:
    crm_contact_id: int
    erp_contact_id: int
    fields: tuple[str, ...]
    #: Какая сторона правилась позже — подсказка человеку, не правило
    newer: str


@dataclass(slots=True)
class Report:
    clients: int = 0
    contacts: int = 0
    without_person_handed_over: int = 0
    without_person_not_handed_over: int = 0
    missing_companies: list[int] = field(default_factory=list)
    missing_in_erp: list[int] = field(default_factory=list)
    archived_in_erp: list[int] = field(default_factory=list)
    erp_links_without_crm: int = 0
    matched: int = 0
    equal: int = 0
    differ: Counter[str] = field(default_factory=Counter)
    erp_empty: Counter[str] = field(default_factory=Counter)
    crm_empty: Counter[str] = field(default_factory=Counter)
    mismatches: list[Mismatch] = field(default_factory=list)


def _normal(name: str, value: str | None) -> str:
    raw = " ".join((value or "").split())
    if name == "email":
        return normalize_email(raw) or raw.lower()
    if name == "phone":
        return normalize_phone(raw) or "".join(ch for ch in raw if ch.isdigit())
    return raw.casefold()


async def count_without_person(session: AsyncSession) -> tuple[int, int]:
    """Контактов без человека ERP: (у переданных клиентов, у остальных)."""
    handed = Client.erp_company_id.is_not(None)
    rows = (
        await session.execute(
            select(handed, func.count())
            .select_from(ClientContact)
            .join(Client, Client.id == ClientContact.client_id)
            .where(ClientContact.erp_person_id.is_(None))
            .group_by(handed)
        )
    ).all()
    found = {bool(is_handed): total for is_handed, total in rows}
    return found.get(True, 0), found.get(False, 0)


def compare(contact: CrmContactValues, link: ErpContactLink) -> dict[str, str]:
    """Поля, где стороны не совпали: `differ`, `erp_empty` или `crm_empty`."""
    result: dict[str, str] = {}
    for name in FIELDS:
        ours, theirs = _normal(name, getattr(contact, name)), _normal(name, getattr(link, name))
        if ours == theirs:
            continue
        result[name] = "erp_empty" if not theirs else "crm_empty" if not ours else "differ"
    return result


async def _read_crm(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[list[CrmContactValues], int, int]:
    """Контакты переданных клиентов и число контактов без человека ERP (переданные, остальные)."""
    async with session_factory() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        rows = (
            await session.execute(
                select(ClientContact, Client.erp_company_id)
                .join(Client, Client.id == ClientContact.client_id)
                .where(Client.erp_company_id.is_not(None))
                .order_by(ClientContact.id)
            )
        ).all()
        handed = [
            CrmContactValues(
                id=contact.id,
                erp_company_id=company_id,
                name=contact.full_name,
                position=contact.position,
                email=contact.email,
                phone=contact.phone_e164,
                updated_at=contact.updated_at,
            )
            for contact, company_id in rows
            if company_id is not None
        ]
        without_handed, without_other = await count_without_person(session)
    return handed, without_handed, without_other


async def _links(
    erp: ErpContactsReader, company_id: int, sleep: Callable[[float], Awaitable[object]]
) -> list[ErpContactLink] | None:
    for attempt in range(1, RATE_LIMIT_ATTEMPTS + 1):
        try:
            return await erp.company_contacts(company_id)
        except ErpRateLimitedError as exc:
            if attempt == RATE_LIMIT_ATTEMPTS:
                raise
            await sleep(exc.retry_after_s)
    return None  # pragma: no cover — цикл выше всегда возвращает или поднимает


async def reconcile(
    session_factory: async_sessionmaker[AsyncSession],
    erp: ErpContactsReader,
    *,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> Report:
    contacts, without_handed, without_other = await _read_crm(session_factory)
    report = Report(
        contacts=len(contacts),
        without_person_handed_over=without_handed,
        without_person_not_handed_over=without_other,
    )
    by_company: dict[int, list[CrmContactValues]] = {}
    for contact in contacts:
        by_company.setdefault(contact.erp_company_id, []).append(contact)
    report.clients = len(by_company)
    for company_id, ours in sorted(by_company.items()):
        links = await _links(erp, company_id, sleep)
        if links is None:
            report.missing_companies.append(company_id)
            continue
        report.erp_links_without_crm += sum(
            1 for link in links if link.crm_contact_id is None and not link.archived
        )
        mapped = {link.crm_contact_id: link for link in links if link.crm_contact_id is not None}
        for contact in ours:
            _account(report, contact, mapped.get(contact.id))
    logger.info(
        "contacts_reconcile",
        contacts=report.contacts,
        matched=report.matched,
        equal=report.equal,
        differ=dict(report.differ),
        erp_empty=dict(report.erp_empty),
        crm_empty=dict(report.crm_empty),
        without_person_handed_over=report.without_person_handed_over,
        without_person_not_handed_over=report.without_person_not_handed_over,
        pairs=[(m.crm_contact_id, m.erp_contact_id) for m in report.mismatches],
    )
    return report


def _account(report: Report, contact: CrmContactValues, link: ErpContactLink | None) -> None:
    if link is None:
        report.missing_in_erp.append(contact.id)
        return
    if link.archived:
        report.archived_in_erp.append(contact.id)
        return
    report.matched += 1
    found = compare(contact, link)
    if not found:
        report.equal += 1
        return
    for name, kind in found.items():
        getattr(report, kind)[name] += 1
    differing = tuple(name for name, kind in found.items() if kind == "differ")
    if differing:
        newer = "erp" if link.updated_at > contact.updated_at else "crm"
        report.mismatches.append(Mismatch(contact.id, link.erp_contact_id, differing, newer))
