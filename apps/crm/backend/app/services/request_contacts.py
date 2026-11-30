"""Контакт заявки «Создать заявку» (CRM-03, W16-D1-2): контакт клиента или новый с каналом.

E-mail не обязателен — нужен хотя бы один канал: телефон, e-mail или Telegram лида (422
`contact_channel_required`).
"""

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import events as bus_events
from app.domain.client_requests import contact_channels
from app.domain.contacts import contact_email
from app.domain.errors import Reason, ValidationFailedError
from app.domain.lead_sources import normalize_phone_e164
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.schemas.client_requests import RequestContactIn
from app.security.principal import Principal


async def _lead_identity(session: AsyncSession, lead: Lead | None) -> TelegramIdentity | None:
    if lead is None:
        return None
    return await session.scalar(
        select(TelegramIdentity)
        .where(
            TelegramIdentity.lead_id == lead.id,
            # Отключил Telegram в кабинете (NOTIFY-1): новый контакт заявки его попутно не получает.
            TelegramIdentity.notifications_off_at.is_(None),
        )
        .order_by(TelegramIdentity.id)
        .limit(1)
    )


def _phone(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    value = normalize_phone_e164(raw)
    if value is None:
        raise ValidationFailedError(
            "phone must be in international format",
            reason=Reason.INVALID_PHONE,
            field="contact.phone",
        )
    return value


def _email(raw: str | None) -> str | None:
    try:
        return contact_email(raw)
    except ValidationFailedError as exc:
        raise ValidationFailedError(
            "invalid email", reason=Reason.INVALID_EMAIL, field="contact.email"
        ) from exc


async def _same_person(
    session: AsyncSession,
    client: Client,
    *,
    phone: str | None,
    email: str | None,
    identity: TelegramIdentity | None,
) -> ClientContact | None:
    """A contact of this client that already is the given person: same phone (E.164), e-mail
    (case-insensitive) or Telegram identity. The same comparison as the lead intake uses.
    """
    conditions = []
    if phone:
        conditions.append(ClientContact.phone_e164 == phone)
    if email:
        conditions.append(func.lower(ClientContact.email) == email.lower())
    if identity is not None:
        conditions.append(ClientContact.telegram_identity_id == identity.id)
    if not conditions:
        return None
    return await session.scalar(
        select(ClientContact)
        .where(ClientContact.client_id == client.id, or_(*conditions))
        .order_by(ClientContact.is_primary.desc(), ClientContact.id)
        .limit(1)
    )


async def request_contact(
    session: AsyncSession, client: Client, lead: Lead | None, data: RequestContactIn, who: Principal
) -> ClientContact:
    """Контакт заявки: существующий контакт клиента или новый; хотя бы один канал — иначе 422."""
    if data.contact_id is not None:
        contact = await session.get(ClientContact, data.contact_id)
        if contact is None or contact.client_id != client.id:
            raise ValidationFailedError(
                "contact does not belong to the client", field="contact.contact_id"
            )
    else:
        identity = await _lead_identity(session, lead) if data.use_lead_telegram else None
        has_primary = await session.scalar(
            select(ClientContact.id)
            .where(ClientContact.client_id == client.id, ClientContact.is_primary)
            .limit(1)
        )
        # Same normaliser as the web intake (+998 and 9 digits, other countries E.164): duplicate
        # search by phone, the hand-over and the bus snapshot all expect E.164 (G6).
        phone = _phone(data.phone)
        email = _email(data.email)
        # The person is already a contact of the company (a repeat client): reuse it, never a twin.
        # Its Telegram binding, consent and channels stay on the existing record.
        existing = await _same_person(
            session,
            client,
            phone=phone or (identity.phone_e164 if identity else None),
            email=email,
            identity=identity,
        )
        contact = existing or ClientContact(
            client_id=client.id,
            full_name=(data.full_name or "").strip(),
            position=(data.position or "").strip() or None,
            phone_e164=phone or (identity.phone_e164 if identity else None),
            email=email,
            telegram_identity_id=identity.id if identity else None,
            is_primary=has_primary is None,
        )
    channels = contact_channels(
        phone=contact.phone_e164,
        email=contact.email,
        telegram=contact.telegram_identity_id is not None,
    )
    if not channels:
        raise ValidationFailedError(
            "the contact needs a phone, an e-mail or telegram",
            reason=Reason.CONTACT_CHANNEL_REQUIRED,
            field="contact",
        )
    if contact.id is None:
        session.add(contact)
        await session.flush()
        await bus_events.contact_created(session, contact, who.actor)
    return contact
