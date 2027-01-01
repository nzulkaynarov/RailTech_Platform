"""Чьё значение человека берётся для клиента, переданного в ERP (PTY-16, срез 3).

Имя и адрес такого клиента ведёт ERP (`parties`), в CRM лежит копия, которая может отстать: правка
в ERP переписывает непустое значение, только если её сделал человек (`contact_person`), а архив
связи копию не трогает. Всё, что уходит клиенту, берёт значение здесь, а не из копии:

* клиент не передан — у CRM единственная запись: копия контакта, затем почта лида;
* клиент передан — адрес письма берётся только из связей ERP по контактам карточки: пустое в ERP —
  пусто, архивный контакт не получает, контакт без связи и компания, которой в ERP нет, — никому.
  Копия для отправки не источник никогда;
* почта лида у переданного клиента — только когда ERP не знает у компании ни одного контакта и в
  карточке их нет: иначе это обход стёртого, заменённого или архивного адреса;
* ERP не ответила за `ERP_READ_TIMEOUT_S` — `ErpSilentError`. Что делать, решает вызывающий: письмо
  не уходит на адрес, который нечем проверить (карточка клиента в той же ситуации показывает копию —
  показ человек может перепроверить, отправленное письмо не вернуть).
"""

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import DomainError
from app.integrations.erp_contacts import ErpContactLink, ErpContactsReader
from app.models.clients import Client, ClientContact
from app.models.leads import Lead
from app.services import contact_person

logger = structlog.get_logger(__name__)

#: Сколько ждём ERP — карточка клиента, письмо и приветствие бота
ERP_READ_TIMEOUT_S: Final = 3.0


class ErpSilentError(Exception):
    """ERP не ответила: какое значение действует, сейчас неизвестно."""


async def _company_links(
    erp: ErpContactsReader, erp_company_id: int
) -> list[ErpContactLink] | None:
    """Связи компании, `None` — такой компании в ERP нет. Соединение с базой на это время не
    держать."""
    try:
        async with asyncio.timeout(ERP_READ_TIMEOUT_S):
            return await erp.company_contacts(erp_company_id)
    except (DomainError, TimeoutError) as exc:
        logger.warning(
            "erp_contacts_unanswered", erp_company_id=erp_company_id, error=type(exc).__name__
        )
        raise ErpSilentError from exc


def _by_contact(links: list[ErpContactLink] | None) -> dict[int, ErpContactLink]:
    return {link.crm_contact_id: link for link in links or [] if link.crm_contact_id}


async def links_of(erp: ErpContactsReader, erp_company_id: int) -> dict[int, ErpContactLink]:
    """Связи компании по номеру контакта CRM."""
    return _by_contact(await _company_links(erp, erp_company_id))


class Refusal(StrEnum):
    """Почему переданному клиенту некуда писать, хотя ERP ответила."""

    NO_COMPANY = "no_company"
    #: ERP ответила, но связи с контактами карточки у неё нет
    NO_CONTACT = "no_contact"
    #: связь есть, действующего адреса в ней нет
    NO_ADDRESS = "no_address"
    #: контакты клиента в ERP — только архивные
    ARCHIVED = "archived"


@dataclass(frozen=True, slots=True)
class Recipient:
    email: str | None = None
    #: `None` при пустом `email` — письма никто и не ждал (e-mail у клиента нигде не было),
    #: говорить не о чем
    refusal: Refusal | None = None


def _filled(value: str | None) -> str | None:
    return (value or "").strip() or None


async def client_email(
    sessions: async_sessionmaker[AsyncSession], erp: ErpContactsReader, client_id: int
) -> Recipient:
    """Куда писать клиенту: основной контакт, любой контакт с адресом, почта лида клиента."""
    async with sessions() as session:
        company_id = await session.scalar(
            select(Client.erp_company_id).where(Client.id == client_id)
        )
        rows = (
            await session.execute(
                select(ClientContact.id, ClientContact.email)
                .where(ClientContact.client_id == client_id)
                .order_by(ClientContact.is_primary.desc(), ClientContact.id)
            )
        ).all()
        lead = _filled(
            await session.scalar(
                select(Lead.email)
                .where(
                    Lead.client_id == client_id, Lead.email.is_not(None), Lead.erased_at.is_(None)
                )
                .order_by(Lead.id.desc())
                .limit(1)
            )
        )
    if company_id is None:
        copies = (_filled(copy) for _, copy in rows)
        return Recipient(next((email for email in copies if email), lead))
    links = await _company_links(erp, company_id)
    known = _by_contact(links)
    for contact_id, _ in rows:
        link = known.get(contact_id)
        if link is None or link.archived:
            continue
        if email := _filled(contact_person.master_values(link)["email"]):
            return Recipient(email)
    if links == [] and not rows:
        return Recipient(lead)
    # Письмо ждали, только если у клиента где-то был e-mail или его контакт убран: клиенту с одним
    # телефоном ничего не обещано, и колокольчик о каждой его заявке ни о чём не говорит.
    emails = [lead, *(copy for _, copy in rows), *(link.email for link in links or [])]
    removed = bool(links) and all(link.archived for link in links or [])
    if not removed and not any(_filled(email) for email in emails):
        return Recipient()
    return Recipient(refusal=_refusal(links, [contact_id for contact_id, _ in rows]))


def _refusal(links: list[ErpContactLink] | None, contact_ids: list[int]) -> Refusal:
    """Причина по ответу ERP, без догадок."""
    if links is None:
        return Refusal.NO_COMPANY
    if links and all(link.archived for link in links):
        return Refusal.ARCHIVED
    known = _by_contact(links)
    if any(contact_id in known for contact_id in contact_ids):
        return Refusal.NO_ADDRESS
    return Refusal.NO_CONTACT


async def contact_name(
    erp: ErpContactsReader, erp_company_id: int | None, contact_id: int, copy: str
) -> str:
    """Имя для обращения к человеку. ERP молчит — копия: адресат выбран не по нему."""
    if erp_company_id is None:
        return copy
    try:
        link = (await links_of(erp, erp_company_id)).get(contact_id)
    except ErpSilentError:
        return copy
    return (link.name.strip() if link is not None else "") or copy
