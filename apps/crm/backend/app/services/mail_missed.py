"""«Не ушли, пока почта не была настроена» (СЦ-3, MAIL-MISSED-LIST-1): the waiting batch.

An item is a journal row (`email_log.id`): a letter that keeps its text, or the letter of a portal
invitation (issued again by ERP, it has no text). Nothing is sent by «whatever waits now»: the
caller names the ids it saw.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.clients import Client, ClientContact
from app.models.email import EmailLog
from app.models.leads import Lead
from app.security.principal import Principal
from app.services.mail import MailService, user_names
from app.services.portal_invites import MissedInvite, PortalInviteService, primary_contact


@dataclass(frozen=True, slots=True)
class MissedItem:
    id: int
    #: Purpose code (the same the delivery journal words).
    kind: str
    #: Where it goes now; empty - the contact of an invitation has no e-mail any more.
    to_email: str
    to_name: str | None
    subject: str
    created_at: datetime
    #: An invitation whose contact changed the address since the letter was written.
    previous_email: str | None = None
    #: The link in the letter no longer works.
    link_expired: bool = False
    #: The kept text does not open: the row can only be dropped.
    unreadable: bool = False


@dataclass(frozen=True, slots=True)
class SendFailure:
    id: int
    to_email: str
    reason: str


@dataclass(frozen=True, slots=True)
class SendResult:
    letters: int
    invitations: int
    failed: list[SendFailure]


async def batch(
    sessions: async_sessionmaker[AsyncSession], mail: MailService, invites: PortalInviteService
) -> list[MissedItem]:
    """What «Отправить» can take now, oldest first."""
    waiting = {p.email_log_id: p for p in await invites.missed()}
    async with sessions() as session:
        rows = {row.id: row for row in await mail.missed_rows(session)}
        if waiting:
            found = await session.scalars(select(EmailLog).where(EmailLog.id.in_(waiting)))
            rows.update({row.id: row for row in found.all()})
        ordered = [rows[key] for key in sorted(rows)]
        names = await _names(session, ordered, {k: p.client_id for k, p in waiting.items()})
        addresses = {key: await _address(session, p) for key, p in waiting.items()}
    items: list[MissedItem] = []
    for row in ordered:
        address = addresses.get(row.id, row.to_email)
        items.append(
            MissedItem(
                id=row.id,
                kind=row.purpose or row.template,
                to_email=address,
                to_name=names.get(row.id) or None,
                subject=row.subject,
                created_at=row.created_at,
                previous_email=row.to_email if address.lower() != row.to_email.lower() else None,
                link_expired=row.id not in waiting and mail.link_expired(row),
                unreadable=row.id not in waiting and mail.unreadable(row),
            )
        )
    return items


async def _address(session: AsyncSession, invite: MissedInvite) -> str:
    """The address a new issue goes to: the contact's current one."""
    contact = (
        await session.get(ClientContact, invite.contact_id)
        if invite.contact_id is not None
        else await primary_contact(session, invite.client_id)
    )
    return (contact.email or "").strip().lower() if contact is not None else ""


async def _names(
    session: AsyncSession, rows: list[EmailLog], invited: dict[int, int]
) -> dict[int, str]:
    """Row id → who it is addressed to: the client invited, the employee or the lead."""
    leads = {
        row.id: int(row.ref_id)
        for row in rows
        if row.ref_kind == "lead" and row.ref_id and row.ref_id.isdigit()
    }
    users = await user_names(session, {row.user_id for row in rows})
    client_names: dict[int, str] = {}
    lead_names: dict[int, str] = {}
    if invited:
        found = await session.execute(
            select(Client.id, Client.name).where(Client.id.in_(set(invited.values())))
        )
        client_names = {int(key): str(name) for key, name in found.all()}
    if leads:
        found = await session.execute(
            select(Lead.id, Lead.display_name).where(Lead.id.in_(set(leads.values())))
        )
        lead_names = {int(key): str(name) for key, name in found.all()}
    named: dict[int, str] = {}
    for row in rows:
        if row.id in invited:
            named[row.id] = client_names.get(invited[row.id], "")
        elif row.user_id is not None:
            named[row.id] = users.get(row.user_id, "")
        elif row.id in leads:
            named[row.id] = lead_names.get(leads[row.id], "")
    return named


async def send(
    mail: MailService, invites: PortalInviteService, who: Principal, ids: Collection[int]
) -> SendResult:
    """Queue the named letters and issue the named invitations; ids that no longer wait are
    skipped, an invitation ERP did not take is returned with the reason and keeps waiting."""
    letters = await mail.send_missed(ids, who.user_id)
    invited = await invites.send_missed(who, ids)
    failed: list[SendFailure] = []
    if invited.failed:
        pending = {p.email_log_id: p for p in await invites.missed()}
        async with invites.sessions() as session:
            for item in invited.failed:
                waiting = pending.get(item.email_log_id)
                address = await _address(session, waiting) if waiting else ""
                failed.append(SendFailure(item.email_log_id, address, item.reason))
    return SendResult(letters, invited.accepted, failed)


async def cancel(
    mail: MailService, invites: PortalInviteService, who: Principal, ids: Collection[int]
) -> list[int]:
    """Drop the named ids from the batch; returns the ids that were dropped."""
    dropped = await mail.cancel_missed(ids, who.user_id)
    return sorted([*dropped, *await invites.cancel_missed(ids, who.user_id)])
