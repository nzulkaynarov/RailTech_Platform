"""Whose Telegram a company contact is (SEC-CRM-4): the one rule of the hand-over to ERP,
invitations and acceptance codes.

A contact has a Telegram only when it is bound to that very contact (`telegram_identity_id`: set
in the contact card, from the cabinet, or by the employee's tick in the request form), or — for the
primary contact — when the number Telegram itself gave for an account of this company equals the
contact's phone. Being linked to the company is not enough.
"""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.clients import ClientContact
from app.models.leads import Lead, TelegramIdentity


async def bound_elsewhere(session: AsyncSession, identity_id: int, contact_id: int | None) -> bool:
    """Another contact already holds this Telegram: one account is one person."""
    query = select(ClientContact.id).where(ClientContact.telegram_identity_id == identity_id)
    if contact_id is not None:
        query = query.where(ClientContact.id != contact_id)
    return await session.scalar(query.limit(1)) is not None


async def company_has_number(session: AsyncSession, client_id: int, phone: str) -> bool:
    """A contact of this company has this phone."""
    found = select(ClientContact.id).where(
        ClientContact.client_id == client_id, ClientContact.phone_e164 == phone
    )
    return await session.scalar(found.limit(1)) is not None


async def proves_company(session: AsyncSession, identity: TelegramIdentity, client_id: int) -> bool:
    """Whether the chat may be treated as verified for the company (access to its documents in
    the bot): a contact of this company is bound to the account (the employee's own statement), or
    the number Telegram itself gave for the account is a contact's number. Nothing else counts."""
    bound = select(ClientContact.id).where(
        ClientContact.client_id == client_id, ClientContact.telegram_identity_id == identity.id
    )
    if await session.scalar(bound.limit(1)) is not None:
        return True
    phone = identity.phone_e164
    return bool(phone) and await company_has_number(session, client_id, phone or "")


async def contact_identity(
    session: AsyncSession, contact: ClientContact
) -> TelegramIdentity | None:
    """The Telegram account of the contact; who may be written to (blocked, switched off) is the
    caller's question for the contact's own binding."""
    if contact.telegram_identity_id is not None:
        return await session.get(TelegramIdentity, contact.telegram_identity_id)
    if not contact.is_primary or not contact.phone_e164:
        return None
    held = select(ClientContact.telegram_identity_id).where(
        ClientContact.telegram_identity_id.is_not(None)
    )
    of_company = select(Lead.id).where(Lead.client_id == contact.client_id)
    return await session.scalar(
        select(TelegramIdentity)
        .where(
            TelegramIdentity.phone_e164 == contact.phone_e164,
            or_(
                TelegramIdentity.client_id == contact.client_id,
                TelegramIdentity.client_id.is_(None) & TelegramIdentity.lead_id.in_(of_company),
            ),
            TelegramIdentity.id.not_in(held),
            TelegramIdentity.is_blocked.is_(False),
            TelegramIdentity.notifications_off_at.is_(None),  # switched off in the cabinet
        )
        .order_by(TelegramIdentity.id)
        .limit(1)
    )
