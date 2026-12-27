"""Контакт заявки «Создать заявку» (CRM-03, W16-D1-2): контакт клиента или новый с каналом.

E-mail не обязателен — нужен хотя бы один канал: телефон, e-mail или Telegram лида (422
`contact_channel_required`).
"""

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import events as bus_events
from app.domain.client_requests import contact_channels
from app.domain.contacts import contact_email
from app.domain.errors import ConflictError, Reason, ValidationFailedError
from app.domain.lead_sources import normalize_phone_e164
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.schemas.client_requests import RequestContactIn
from app.security import audit
from app.security.principal import Principal
from app.services import contact_person
from app.services.contact_identity import bound_elsewhere


async def lead_identity(session: AsyncSession, lead: Lead | None) -> TelegramIdentity | None:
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


# `details.reason` of the 409 «this person already is a contact of the company». A string outside
# `Reason`, like the second-factor codes: the response enum stays as it is, the contract additive.
CONTACT_MATCHES_EXISTING = "contact_matches_existing"


async def same_person(
    session: AsyncSession,
    client: Client,
    *,
    phone: str | None,
    email: str | None,
    identity: TelegramIdentity | None,
) -> tuple[ClientContact, str] | None:
    """The only matcher: a contact of this client that already is the given person (same phone
    E.164, e-mail case-insensitive or Telegram identity) and the channel that matched. Several
    matches: the primary one, then the lowest id. The form never repeats these rules.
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
    found = await session.scalar(
        select(ClientContact)
        .where(ClientContact.client_id == client.id, or_(*conditions))
        .order_by(ClientContact.is_primary.desc(), ClientContact.id)
        .limit(1)
    )
    if found is None:
        return None
    # Почта первой: один адрес — один контакт, поэтому при совпадении и телефона, и почты форма
    # предлагает только «Это он» (иначе «другой человек» упрётся в занятый адрес).
    if email and (found.email or "").lower() == email.lower():
        return found, "email"
    if phone and found.phone_e164 == phone:
        return found, "phone"
    return found, "telegram"


async def lead_person_contact(
    session: AsyncSession, client: Client, lead: Lead
) -> ClientContact | None:
    """The contact of the lead's client that is this lead's person, by the one matcher (the same
    as `request_contact` uses). `None` — the lead is a new person for the company. Never the
    company's main contact by default.
    """
    # Each channel on its own: a broken e-mail of the lead must not drop the phone match.
    try:
        phone = _phone(lead.phone_e164)
    except ValidationFailedError:
        phone = None
    try:
        email = _email(lead.email)
    except ValidationFailedError:
        email = None
    identity = await lead_identity(session, lead)
    found = await same_person(
        session,
        client,
        phone=phone or (identity.phone_e164 if identity else None),
        email=email,
        identity=identity,
    )
    return found[0] if found else None


async def messenger_holder(session: AsyncSession, lead: Lead) -> tuple[int, str, str] | None:
    """(contact id, contact name, company name) of whoever holds the lead's account."""
    identity = await lead_identity(session, lead)
    if identity is None:
        return None
    row = (
        await session.execute(
            select(ClientContact.id, ClientContact.full_name, Client.name)
            .join(Client, Client.id == ClientContact.client_id)
            .where(ClientContact.telegram_identity_id == identity.id)
            .order_by(ClientContact.id)
            .limit(1)
        )
    ).first()
    return None if row is None else (row[0], row[1], row[2])


async def request_contact(
    session: AsyncSession, client: Client, lead: Lead | None, data: RequestContactIn, who: Principal
) -> ClientContact:
    """Контакт заявки: существующий контакт клиента (`contact_id`) или новый; хотя бы один канал —
    иначе 422. Новый контакт с каналом человека, уже известного компании, — 409
    `contact_matches_existing` (`details.contact_*`), если сотрудник не сказал `new_person`."""
    if data.contact_id is not None:
        contact = await session.get(ClientContact, data.contact_id)
        if contact is None or contact.client_id != client.id:
            raise ValidationFailedError(
                "contact does not belong to the client", field="contact.contact_id"
            )
        if data.use_lead_telegram and contact.telegram_identity_id is None:
            identity = await lead_identity(session, lead)
            if identity is not None and not await bound_elsewhere(session, identity.id, contact.id):
                contact.telegram_identity_id = identity.id
                await _confirmed_telegram(session, contact, identity, who)
                await bus_events.contact_updated(session, contact, who.actor)
    else:
        identity = await lead_identity(session, lead) if data.use_lead_telegram else None
        has_primary = await session.scalar(
            select(ClientContact.id)
            .where(ClientContact.client_id == client.id, ClientContact.is_primary)
            .limit(1)
        )
        # Same normaliser as the web intake (+998 and 9 digits, other countries E.164): duplicate
        # search by phone, the hand-over and the bus snapshot all expect E.164 (G6).
        phone = _phone(data.phone)
        email = _email(data.email)
        # The person is already a contact of the company: the server never substitutes silently and
        # never makes a twin — it answers 409 with the match; the manager then picks the existing
        # contact (`contact_id`) or «another person» (`new_person`). Explicit choice only.
        match = (
            None
            if data.new_person
            else await same_person(
                session,
                client,
                phone=phone or (identity.phone_e164 if identity else None),
                email=email,
                identity=identity,
            )
        )
        if match is not None:
            found, channel = match
            raise ConflictError(
                "the person already is a contact of the company",
                reason=CONTACT_MATCHES_EXISTING,
                field="contact",
                contact_id=found.id,
                contact_name=found.full_name,
                contact_channel=channel,
            )
        if identity is not None and await bound_elsewhere(session, identity.id, None):
            identity = None
        contact = contact_person.new_contact(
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
        if contact.telegram_identity_id is not None and identity is not None:
            await _confirmed_telegram(session, contact, identity, who)
    return contact


async def _confirmed_telegram(
    session: AsyncSession, contact: ClientContact, identity: TelegramIdentity, who: Principal
) -> None:
    """The employee's own statement «this Telegram is this person's»: who and when."""
    await audit.record(
        session,
        who.actor,
        "contact.lead_telegram_confirmed",
        "client_contact",
        contact.id,
        after={"telegram_identity_id": identity.id, "lead_id": identity.lead_id},
    )
