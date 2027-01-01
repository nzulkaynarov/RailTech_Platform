"""Чьё значение человека берётся для клиента, переданного в ERP (PTY-16, срез 3).

Имя и адрес такого клиента ведёт ERP (`parties`), в CRM лежит копия, которая может отстать: правка
в ERP переписывает непустое значение, только если её сделал человек (`contact_person`), а архив
связи копию не трогает. Всё, что уходит клиенту, берёт значение здесь, а не из копии:

* у контакта есть связь ERP — действует она; пустое в ERP — пусто, архивный контакт не получает;
* связи нет (клиент не передан, контакт ERP неизвестен) — действует копия CRM: другого значения
  нет;
* ERP не ответила за `ERP_READ_TIMEOUT_S` — `ErpSilentError`. Что делать, решает вызывающий: письмо
  не уходит на адрес, который нечем проверить (карточка клиента в той же ситуации показывает копию —
  показ человек может перепроверить, отправленное письмо не вернуть).
"""

import asyncio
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


async def links_of(erp: ErpContactsReader, erp_company_id: int) -> dict[int, ErpContactLink]:
    """Связи компании по номеру контакта CRM. Соединение с базой на это время не держать."""
    try:
        async with asyncio.timeout(ERP_READ_TIMEOUT_S):
            links = await erp.company_contacts(erp_company_id)
    except (DomainError, TimeoutError) as exc:
        logger.warning(
            "erp_contacts_unanswered", erp_company_id=erp_company_id, error=type(exc).__name__
        )
        raise ErpSilentError from exc
    return {link.crm_contact_id: link for link in links or [] if link.crm_contact_id}


def _key(email: str | None) -> str:
    return (email or "").strip().lower()


async def client_email(
    sessions: async_sessionmaker[AsyncSession], erp: ErpContactsReader, client_id: int
) -> str | None:
    """Куда писать клиенту: основной контакт, любой контакт с адресом, почта лида клиента.

    Почта лида не берётся, если это прежний адрес копии у контакта, которого ведёт ERP: там он
    заменён, стёрт или контакт убран."""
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
        lead = await session.scalar(
            select(Lead.email)
            .where(Lead.client_id == client_id, Lead.email.is_not(None), Lead.erased_at.is_(None))
            .order_by(Lead.id.desc())
            .limit(1)
        )
    links = await links_of(erp, company_id) if company_id and rows else {}
    replaced: set[str] = set()
    for contact_id, copy in rows:
        value = copy
        if (link := links.get(contact_id)) is not None:
            value = None if link.archived else contact_person.master_values(link)["email"]
            replaced.add(_key(copy))
        if value and value.strip():
            return value.strip()
    if lead and lead.strip() and _key(lead) not in replaced:
        return lead.strip()
    return None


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
