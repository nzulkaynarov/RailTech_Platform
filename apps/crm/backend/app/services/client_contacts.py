"""Контакты клиента (Q-011, Q-020): CRUD с аудитом и подсказки из подтверждённого Telegram.

Основной контакт — один на клиента: при отметке нового прежний снимается в той же транзакции,
частичный уникальный индекс `uq_client_contacts_primary` страхует от гонки.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.domain.contacts import contact_email, contact_phone, suggested_name
from app.domain.errors import (
    ConflictError,
    DomainError,
    ErpRateLimitedError,
    NotFoundError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.integrations.erp_contacts import ErpContactLink, ErpContacts
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.schemas.clients import (
    ClientContacts,
    ContactCreateIn,
    ContactIn,
    ContactOut,
    ContactSuggestion,
)
from app.security import audit
from app.security.principal import Principal
from app.services import bounces, contact_person
from app.services.request_contacts import (
    CONTACT_MATCHES_EXISTING,
    lead_identity,
    lead_person_contact,
    same_person,
)

logger = structlog.get_logger(__name__)

#: A client card does not wait for ERP longer than this: it shows the CRM copy instead
ERP_READ_TIMEOUT_S = 3.0

#: A save: wait for its turn, then for ERP. Together less than the 5 s the BFF waits for CRM.
EDIT_WAIT_S = 1.0
ERP_WRITE_TIMEOUT_S = 3.0
EDIT_RETRY_S = 0.05
#: Saves that may hold a database connection while waiting for ERP (the pool is 5 + 10)
EDITS_IN_ERP = 4

AUDITED = (
    "full_name",
    "position",
    "phone_e164",
    "email",
    "is_primary",
    "telegram_identity_id",
    "preferred_channel",
)


#: Имя поля в `ContactIn.edited_fields` → колонка
_EDITED_FIELDS = {
    "full_name": "full_name",
    "position": "position",
    "email": "email",
    "phone": "phone_e164",
}


def _values(body: ContactIn) -> dict[str, Any]:
    return {
        "full_name": body.full_name.strip(),
        "position": (body.position or "").strip() or None,
        "phone_e164": contact_phone(body.phone),
        "email": contact_email(body.email),
        "is_primary": body.is_primary,
        "note": (body.note or "").strip() or None,
        "telegram_identity_id": body.telegram_identity_id,
        "preferred_channel": body.preferred_channel,
    }


def _snapshot(row: ClientContact) -> dict[str, Any]:
    return {k: getattr(row, k) for k in AUDITED}


def lead_contact_values(
    client_id: int, lead: Lead, identity: TelegramIdentity | None
) -> dict[str, Any] | None:
    """Поля контакта из лида для «Добавить в контакты»; `None` — имени или канала нет.

    Один источник правды: по нему и действие, и флаг `can_add_contact` в карточке клиента.
    Telegram берётся, только если привязка этого клиента подтверждена; почта — если валидна."""
    name = lead.display_name.strip() or (
        suggested_name(identity.tg_first_name, identity.tg_username, identity.phone_e164 or "")
        if identity
        else ""
    )
    try:
        email = contact_email(lead.email)
    except ValidationFailedError:
        email = None
    phone = lead.phone_e164 or (identity.phone_e164 if identity else None)
    linked = (
        identity
        if identity is not None
        and identity.client_id == client_id
        and identity.verified_at is not None
        else None
    )
    if not name or not (phone or email or linked):
        return None
    return {
        "full_name": name,
        "position": None,
        "phone_e164": phone,
        "email": email,
        "is_primary": False,
        "note": None,
        "telegram_identity_id": linked.id if linked else None,
        "preferred_channel": None,
    }


class ClientContactService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], erp: ErpContacts) -> None:
        self._sessions = sessions
        self._erp = erp
        self._erp_slots = asyncio.Semaphore(EDITS_IN_ERP)

    async def overview(self, client_id: int) -> ClientContacts:
        async with self._sessions() as session:
            company_id = (await _client(session, client_id)).erp_company_id
            rows = (
                await session.scalars(
                    select(ClientContact)
                    .where(ClientContact.client_id == client_id)
                    .order_by(ClientContact.is_primary.desc(), ClientContact.full_name)
                )
            ).all()
            identities = (
                await session.scalars(
                    select(TelegramIdentity)
                    .where(
                        TelegramIdentity.client_id == client_id,
                        TelegramIdentity.verified_at.is_not(None),
                        TelegramIdentity.phone_e164.is_not(None),
                    )
                    .order_by(TelegramIdentity.id)
                )
            ).all()
        # no database connection is held while ERP answers: its client needs one of its own
        links = await self._erp_links(company_id) if company_id and rows else {}
        contacts = [ContactOut.model_validate(r, from_attributes=True) for r in rows]
        contacts = [
            c.model_copy(update=contact_person.master_values(links[c.id])) if c.id in links else c
            for c in contacts
        ]
        async with self._sessions() as session:
            bad = await bounces.states(session, [c.email for c in contacts])
        for out in contacts:
            out.email_undeliverable = bounces.undeliverable_out(bad.get((out.email or "").lower()))
        linked = {r.telegram_identity_id for r in rows}
        phones = {r.phone_e164 for r in rows} | {c.phone_e164 for c in contacts}
        suggestions = [
            ContactSuggestion(
                telegram_identity_id=i.id,
                tg_user_id=i.tg_user_id,
                tg_username=i.tg_username,
                full_name=suggested_name(i.tg_first_name, i.tg_username, i.phone_e164 or ""),
                phone_e164=i.phone_e164 or "",
            )
            for i in identities
            if i.id not in linked and i.phone_e164 not in phones
        ]
        return ClientContacts(contacts=contacts, suggestions=suggestions)

    async def _erp_links(self, erp_company_id: int) -> dict[int, ErpContactLink]:
        """ERP links of a handed-over company by CRM contact; ERP silent: empty, CRM copy stays."""
        try:
            async with asyncio.timeout(ERP_READ_TIMEOUT_S):
                links = await self._erp.company_contacts(erp_company_id)
        except (DomainError, TimeoutError) as exc:
            logger.warning(
                "contacts_shown_from_copy", erp_company_id=erp_company_id, error=type(exc).__name__
            )
            return {}
        return {link.crm_contact_id: link for link in links or [] if link.crm_contact_id}

    async def create(
        self, who: Principal, client_id: int, body: ContactIn | ContactCreateIn
    ) -> int:
        values = _values(body)
        async with self._sessions() as session, session.begin():
            client = await _client(session, client_id, lock=True)
            await _check_identity(session, client_id, values["telegram_identity_id"])
            if not (isinstance(body, ContactCreateIn) and body.new_person):
                # The only matcher of the system: the person already is a contact — the server
                # never makes a twin, the manager picks «this one» or «another person».
                identity = (
                    await session.get(TelegramIdentity, values["telegram_identity_id"])
                    if values["telegram_identity_id"]
                    else None
                )
                match = await same_person(
                    session,
                    client,
                    phone=values["phone_e164"],
                    email=values["email"],
                    identity=identity,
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
            return await _insert(session, who, client_id, values)

    async def add_from_lead(self, who: Principal, client_id: int, lead_id: int) -> int:
        """«Добавить в контакты» из переписки: имя и каналы — из лида, вводить нечего. Человек уже
        контакт компании — его id, второго не создаём."""
        async with self._sessions() as session, session.begin():
            client = await _client(session, client_id, lock=True)
            lead = await session.get(Lead, lead_id)
            if lead is None or lead.client_id != client_id:
                raise NotFoundError("lead not found")
            known = await lead_person_contact(session, client, lead)
            if known is not None:
                return known.id
            identity = await lead_identity(session, lead)
            values = lead_contact_values(client_id, lead, identity)
            if values is None:
                raise ValidationFailedError(
                    "the lead has no name or channel to make a contact",
                    reason=Reason.CONTACT_CHANNEL_REQUIRED,
                    field="lead",
                )
            return await _insert(session, who, client_id, values, lead_id=lead_id)

    async def update(
        self, who: Principal, client_id: int, contact_id: int, body: ContactIn
    ) -> None:
        """One transaction; saves of one contact are serialized by an advisory lock, so CRM and ERP
        get them in the same order. Row locks are taken only after ERP has answered; what other
        writers (bot, ERP snapshot) put there meanwhile is not overwritten by the form.

        While ERP is awaited only the connection of this transaction is held: the address and token
        of ERP are read before it, and `EDITS_IN_ERP` saves at most stand there at once."""
        for_erp = await self._goes_to_erp(client_id, contact_id, body)
        deadline = asyncio.get_running_loop().time() + EDIT_WAIT_S
        if not for_erp:
            await self._save(who, client_id, contact_id, body, None, deadline)
            return
        async with self._erp_slot(deadline):
            erp = await self._erp.prepared()
            await self._save(who, client_id, contact_id, body, erp, deadline)

    async def _goes_to_erp(self, client_id: int, contact_id: int, body: ContactIn) -> bool:
        """Whether this save has anything for ERP, read before the transaction: an edit of CRM's
        own fields needs neither the connector nor a place in the queue for ERP."""
        async with self._sessions() as session:
            client = await _client(session, client_id)
            if client.erp_company_id is None:
                return False
            row = await _contact(session, client_id, contact_id, lock=False)
        body = _without_stale_person_fields(client, row, body)
        return bool(_changed_person_fields(row, body, _values(body)))

    @asynccontextmanager
    async def _erp_slot(self, deadline: float) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout_at(deadline):
                await self._erp_slots.acquire()
        except TimeoutError as exc:
            raise _busy() from exc
        try:
            yield
        finally:
            self._erp_slots.release()

    async def _save(
        self,
        who: Principal,
        client_id: int,
        contact_id: int,
        body: ContactIn,
        erp: ErpContacts | None,
        deadline: float,
    ) -> None:
        async with self._sessions() as session, session.begin():
            await _lock_contact_edit(session, contact_id, deadline)
            client = await _client(session, client_id)
            row = await _contact(session, client_id, contact_id, lock=False)
            body = _without_stale_person_fields(client, row, body)
            values = _values(body)
            base = {column: getattr(row, column) for column in values}
            base_erp_at: datetime | None = row.erp_person_at
            sent = await self._edit_in_erp(session, erp, client, row, values, body)

            await _client(session, client_id, lock=True)
            row = await _contact(session, client_id, contact_id)
            values = _merge(row, values, base=base, sent=sent, base_erp_at=base_erp_at)
            await _check_identity(session, client_id, values.get("telegram_identity_id"))
            await _check_email_free(session, client_id, values.get("email"), contact_id)
            before = _snapshot(row)
            demoted = (
                await _clear_primary(session, client_id)
                if values.get("is_primary") and not row.is_primary
                else []
            )
            contact_person.write(row, values)
            await audit.record(
                session,
                who.actor,
                "client.contact_update",
                "client",
                client_id,
                before={"contact_id": contact_id, **before},
                after={"contact_id": contact_id, **_snapshot(row)},
            )
            await bus_events.contact_updated(session, row, who.actor)
            await _publish_demoted(session, demoted, who)

    async def _edit_in_erp(
        self,
        session: AsyncSession,
        erp: ErpContacts | None,
        client: Client,
        row: ClientContact,
        values: dict[str, Any],
        body: ContactIn,
    ) -> set[str] | None:
        """Правка сотрудником у переданного клиента — сначала в ERP, только изменённые поля.

        `None` — клиент не передан: CRM пишет сама. Иначе колонки, принятые ERP. ERP отказала или
        недоступна — исключение, в CRM не меняется ничего.
        """
        if client.erp_company_id is None:
            return None
        await _check_identity(session, client.id, values["telegram_identity_id"])
        await _check_email_free(session, client.id, values["email"], row.id)
        changed = _changed_person_fields(row, body, values)
        if not changed:
            return changed
        if erp is None:
            # handed over or changed a moment ago: the next try reads ERP's address beforehand
            raise _busy()
        changes = {contact_person.ERP_NAMES[k]: values[k] or "" for k in sorted(changed)}
        # повтор той же правки после обрыва связи получает тот же ответ, а не вторую запись
        key = uuid5(NAMESPACE_URL, f"crm-contact/{row.id}/{row.updated_at.isoformat()}/{changes}")
        try:
            async with asyncio.timeout(ERP_WRITE_TIMEOUT_S):
                await erp.edit_contact(
                    client.erp_company_id,
                    row.id,
                    name=row.full_name,
                    changes=changes,
                    previous_email=row.email,
                    idempotency_key=str(key),
                )
        except (UpstreamUnavailableError, ErpRateLimitedError, TimeoutError) as exc:
            # 409, а не 502: причину должен увидеть BFF — ответы 5xx он заменяет общим отказом
            raise ConflictError("erp is unavailable", reason=Reason.ERP_UNAVAILABLE) from exc
        return changed

    async def delete(self, who: Principal, client_id: int, contact_id: int) -> None:
        async with self._sessions() as session, session.begin():
            row = await _contact(session, client_id, contact_id)
            before = _snapshot(row)
            erp_company_id = await session.scalar(
                select(Client.erp_company_id).where(Client.id == client_id)
            )
            await session.delete(row)
            await bus_events.contact_deleted(
                session,
                contact_id=contact_id,
                client_id=client_id,
                erp_company_id=erp_company_id,
                actor=who.actor,
            )
            await audit.record(
                session,
                who.actor,
                "client.contact_delete",
                "client",
                client_id,
                before={"contact_id": contact_id, **before},
            )


def _busy() -> ConflictError:
    return ConflictError("the contact is being saved, try again", failure_code="contact_busy")


async def _lock_contact_edit(session: AsyncSession, contact_id: int, deadline: float) -> None:
    lock = select(
        func.pg_try_advisory_xact_lock(func.hashtextextended(f"crm-contact-edit:{contact_id}", 0))
    )
    while not await session.scalar(lock):
        if asyncio.get_running_loop().time() >= deadline:
            raise _busy()
        await asyncio.sleep(EDIT_RETRY_S)


def _changed_person_fields(row: ClientContact, body: ContactIn, values: dict[str, Any]) -> set[str]:
    """Columns of the person the employee changed — the only ones ERP is sent."""
    if body.edited_fields is not None:
        return {_EDITED_FIELDS[name] for name in body.edited_fields}
    # не присланное поле — не стирание: прежние клиенты API шлют не все поля
    return {
        column
        for name, column in _EDITED_FIELDS.items()
        if name in body.model_fields_set and values[column] != getattr(row, column)
    }


def _without_stale_person_fields(client: Client, row: ClientContact, body: ContactIn) -> ContactIn:
    """A handed-over client's form names what the employee edited; the other person fields it
    carries are ERP's values shown on screen, not an edit, and are not validated or written."""
    if client.erp_company_id is None or body.edited_fields is None:
        return body
    own = {
        "full_name": row.full_name,
        "position": row.position,
        "email": row.email,
        "phone": row.phone_e164,
    }
    return body.model_copy(
        update={name: value for name, value in own.items() if name not in body.edited_fields}
    )


def _merge(
    row: ClientContact,
    values: dict[str, Any],
    *,
    base: dict[str, Any],
    sent: set[str] | None,
    base_erp_at: datetime | None,
) -> dict[str, Any]:
    """What of the form to write over `row`, which may have changed since `base` was read."""
    snapshot_applied = row.erp_person_at != base_erp_at
    out: dict[str, Any] = {}
    for column, value in values.items():
        current = getattr(row, column)
        changed_meanwhile = current != base[column]
        if sent is not None and column in contact_person.PERSON_FIELDS:
            # переданный клиент: из данных человека пишется только то, что принял ERP; снимок ERP,
            # пришедший за это время, новее формы (снимок самой правки несёт то же значение)
            if column not in sent or (changed_meanwhile and snapshot_applied):
                continue
        elif changed_meanwhile and value == base[column]:
            continue
        out[column] = value
    return out


async def _insert(
    session: AsyncSession,
    who: Principal,
    client_id: int,
    values: dict[str, Any],
    *,
    lead_id: int | None = None,
) -> int:
    await _check_email_free(session, client_id, values["email"], None)
    demoted = await _clear_primary(session, client_id) if values["is_primary"] else []
    row = contact_person.new_contact(client_id=client_id, **values)
    session.add(row)
    await session.flush()
    extra = {"from_lead": lead_id} if lead_id is not None else {}
    await audit.record(
        session,
        who.actor,
        "client.contact_create",
        "client",
        client_id,
        after={"contact_id": row.id, **_snapshot(row), **extra},
    )
    await bus_events.contact_created(session, row, who.actor)
    await _publish_demoted(session, demoted, who)
    return row.id


async def _client(session: AsyncSession, client_id: int, *, lock: bool = False) -> Client:
    client = await session.get(Client, client_id, with_for_update=lock, populate_existing=lock)
    if client is None:
        raise NotFoundError("client not found")
    return client


async def _contact(
    session: AsyncSession, client_id: int, contact_id: int, *, lock: bool = True
) -> ClientContact:
    row = await session.get(ClientContact, contact_id, with_for_update=lock, populate_existing=True)
    if row is None or row.client_id != client_id:
        raise NotFoundError("contact not found")
    return row


async def _check_email_free(
    session: AsyncSession, client_id: int, email: str | None, own_id: int | None
) -> None:
    """КОНТ-1: адрес — вход в Кабинет, у двух контактов клиента он один не бывает (409)."""
    if not email:
        return
    query = select(ClientContact.id).where(
        ClientContact.client_id == client_id, ClientContact.email == email
    )
    if own_id is not None:
        query = query.where(ClientContact.id != own_id)
    if await session.scalar(query.limit(1)) is not None:
        raise ConflictError("email is used by another contact", reason="email_taken", field="email")


async def _check_identity(session: AsyncSession, client_id: int, identity_id: int | None) -> None:
    """Связать можно только с подтверждённым Telegram-аккаунтом этого же клиента."""
    if identity_id is None:
        return
    identity = await session.get(TelegramIdentity, identity_id)
    if identity is None or identity.client_id != client_id or identity.verified_at is None:
        raise ValidationFailedError(
            "telegram account is not linked to this client",
            reason=Reason.TELEGRAM_NOT_LINKED,
            field="telegram_identity_id",
        )


async def _clear_primary(session: AsyncSession, client_id: int) -> list[int]:
    """Снимает признак «основной»; возвращает id контактов, которые его потеряли."""
    demoted = await session.scalars(
        update(ClientContact)
        .where(ClientContact.client_id == client_id, ClientContact.is_primary.is_(True))
        .values(is_primary=False)
        .returning(ClientContact.id)
    )
    ids = list(demoted.all())
    await session.flush()
    return ids


async def _publish_demoted(session: AsyncSession, contact_ids: list[int], who: Principal) -> None:
    """Контакты, потерявшие признак основного, — тоже изменились: `contact.updated` на каждый
    (массовый UPDATE объекты в сессии не обновляет — строки перечитываются).
    """
    for contact_id in contact_ids:
        contact = await session.get(ClientContact, contact_id, populate_existing=True)
        if contact is not None:
            await bus_events.contact_updated(session, contact, who.actor)
