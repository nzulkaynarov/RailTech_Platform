"""Letters of the shared mailbox that belong to a lead (CONV-1): the source of the lead
conversation items and of the «latest letter» a reply threads into.

A letter belongs to a lead when its row carries `lead_id` (the root made into a lead, a later
letter linked at ingest) or when its thread root does (children written before the link rule
existed carry no `lead_id` of their own: no data migration).
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.models.email import EmailLog
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead

LEAD_REF = "lead"


def of_lead(lead_id: int | InstrumentedAttribute[int]) -> ColumnElement[bool]:
    """Which rows of `inbound_mail` are letters of the lead (an id, or `Lead.id` for a correlated
    subquery). A letter written «лично» to a colleague is never one, even in the lead's thread."""
    root = aliased(InboundMail)
    roots = select(root.id).where(root.lead_id == lead_id)
    if not isinstance(lead_id, int):
        roots = roots.correlate(Lead)
    return and_(
        or_(InboundMail.lead_id == lead_id, InboundMail.thread_root_id.in_(roots)),
        InboundMail.personal.is_(False),
    )


async def letters(
    session: AsyncSession,
    lead_id: int,
    *,
    since: datetime | None = None,
    before: datetime | None = None,
) -> Sequence[InboundMail]:
    """Inbound letters of the lead, oldest first (`since` inclusive, `before` exclusive).
    Spam is never a letter of a lead."""
    stmt = select(InboundMail).where(
        of_lead(lead_id),
        InboundMail.status != "spam",
    )
    if since is not None:
        stmt = stmt.where(InboundMail.received_at >= since)
    if before is not None:
        stmt = stmt.where(InboundMail.received_at < before)
    return (await session.scalars(stmt.order_by(InboundMail.received_at, InboundMail.id))).all()


async def letter_ids(session: AsyncSession, lead_id: int) -> list[int]:
    stmt = select(InboundMail.id).where(
        of_lead(lead_id),
        InboundMail.status != "spam",
    )
    return list((await session.scalars(stmt)).all())


async def latest_letter(
    session: AsyncSession, lead_id: int, *, verified: bool = False
) -> InboundMail | None:
    """The client's latest letter. `verified`: only letters whose sender passed SPF/DKIM/DMARC -
    the sender of an unchecked one must not pick the subject and headers of our answer."""
    stmt = select(InboundMail).where(of_lead(lead_id), InboundMail.status != "spam")
    if verified:
        stmt = stmt.where(InboundMail.sender_auth == "verified")
    stmt = stmt.order_by(InboundMail.received_at.desc(), InboundMail.id.desc()).limit(1)
    return (await session.scalars(stmt)).first()


async def lead_of_sent(session: AsyncSession, message_ids: Sequence[str]) -> int | None:
    """The lead a letter WE sent belongs to (`email_log.ref` of a lead reply): a client's answer to
    it carries our Message-ID in `In-Reply-To`/`References`. The nearest id wins."""
    ids = list(message_ids)
    if not ids:
        return None
    rows = (
        await session.execute(
            select(EmailLog.message_id, EmailLog.ref_id).where(
                EmailLog.message_id.in_(ids), EmailLog.ref_kind == LEAD_REF
            )
        )
    ).all()
    by_id = {str(m): str(r) for m, r in rows}
    for message_id in ids:
        found = by_id.get(message_id)
        if found is not None and found.isdigit():
            return int(found)
    return None
