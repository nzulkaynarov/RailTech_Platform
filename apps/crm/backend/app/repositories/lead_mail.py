"""Letters of the shared mailbox that belong to a lead (CONV-1): the source of the lead
conversation items and of the «latest letter» a reply threads into.

A letter belongs to a lead when its row carries `lead_id` (the root made into a lead, a later
letter linked at ingest) or when its thread root does (children written before the link rule
existed carry no `lead_id` of their own: no data migration).
"""

from collections.abc import Callable, Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, ScalarSelect, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.email import EmailLog
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead

LEAD_REF = "lead"


def _of_lead(lead_id: int) -> ColumnElement[bool]:
    """A letter written «лично» to a colleague is never a letter of the lead, even in its thread."""
    roots = select(InboundMail.id).where(InboundMail.lead_id == lead_id)
    return and_(
        or_(InboundMail.lead_id == lead_id, InboundMail.thread_root_id.in_(roots)),
        InboundMail.personal.is_(False),
    )


def first_received(
    after: Callable[[ColumnElement[datetime]], ColumnElement[bool]],
) -> tuple[ScalarSelect[datetime], ScalarSelect[datetime]]:
    """The earliest letter of `Lead` that passes `after`, as two subqueries correlated to it: its
    own rows and the rows of its threads (the rule of `_of_lead`). Two, because one query with OR
    cannot use the indexes on `lead_id` and `thread_root_id`: it reads the whole mailbox."""
    root, child = aliased(InboundMail), aliased(InboundMail)
    own = (
        select(func.min(InboundMail.received_at))
        .where(
            InboundMail.lead_id == Lead.id,
            InboundMail.status != "spam",
            InboundMail.personal.is_(False),
            after(InboundMail.received_at.expression),
        )
        .correlate(Lead)
        .scalar_subquery()
    )
    threaded = (
        select(func.min(child.received_at))
        .select_from(root)
        .join(child, child.thread_root_id == root.id)
        .where(
            root.lead_id == Lead.id,
            child.status != "spam",
            child.personal.is_(False),
            after(child.received_at.expression),
        )
        .correlate(Lead)
        .scalar_subquery()
    )
    return own, threaded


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
        _of_lead(lead_id),
        InboundMail.status != "spam",
    )
    if since is not None:
        stmt = stmt.where(InboundMail.received_at >= since)
    if before is not None:
        stmt = stmt.where(InboundMail.received_at < before)
    return (await session.scalars(stmt.order_by(InboundMail.received_at, InboundMail.id))).all()


async def letter_ids(session: AsyncSession, lead_id: int) -> list[int]:
    stmt = select(InboundMail.id).where(
        _of_lead(lead_id),
        InboundMail.status != "spam",
    )
    return list((await session.scalars(stmt)).all())


async def latest_letter(
    session: AsyncSession, lead_id: int, *, verified: bool = False
) -> InboundMail | None:
    """The client's latest letter. `verified`: only letters whose sender passed SPF/DKIM/DMARC -
    the sender of an unchecked one must not pick the subject and headers of our answer."""
    stmt = select(InboundMail).where(_of_lead(lead_id), InboundMail.status != "spam")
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
