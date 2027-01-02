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

from app.models.clients import Client
from app.models.email import EmailLog
from app.models.leads import Lead
from app.security.principal import Principal
from app.services.mail import MailService, user_names
from app.services.portal_invites import PortalInviteService


@dataclass(frozen=True, slots=True)
class MissedItem:
    id: int
    #: Purpose code (the same the delivery journal words).
    kind: str
    to_email: str
    to_name: str | None
    subject: str
    created_at: datetime


async def batch(
    sessions: async_sessionmaker[AsyncSession], mail: MailService, invites: PortalInviteService
) -> list[MissedItem]:
    """What «Отправить» can take now, oldest first."""
    pending = {p.email_log_id: p.client_id for p in await invites.missed()}
    async with sessions() as session:
        rows = {row.id: row for row in await mail.missed_rows(session)}
        if pending:
            found = await session.scalars(select(EmailLog).where(EmailLog.id.in_(pending)))
            rows.update({row.id: row for row in found.all()})
        ordered = [rows[key] for key in sorted(rows)]
        names = await _names(session, ordered, pending)
    return [
        MissedItem(
            id=row.id,
            kind=row.purpose or row.template,
            to_email=row.to_email,
            to_name=names.get(row.id) or None,
            subject=row.subject,
            created_at=row.created_at,
        )
        for row in ordered
    ]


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
) -> tuple[int, int]:
    """(letters queued, invitations accepted) out of the named ids; ids that no longer wait are
    skipped."""
    letters = await mail.send_missed(ids, who.user_id)
    return letters, await invites.send_missed(who, ids)


async def cancel(
    mail: MailService, invites: PortalInviteService, who: Principal, ids: Collection[int]
) -> list[int]:
    """Drop the named ids from the batch; returns the ids that were dropped."""
    dropped = await mail.cancel_missed(ids, who.user_id)
    return sorted([*dropped, *await invites.cancel_missed(ids, who.user_id)])
