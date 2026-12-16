"""Letters of the shared mailbox that belong to a lead (CONV-1): the source of the lead
conversation items and of the «latest letter» a reply threads into.

A letter belongs to a lead when its row carries `lead_id` (the root made into a lead, a later
letter linked at ingest) or when its thread root does (children written before the link rule
existed carry no `lead_id` of their own: no data migration).
"""

from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailLog
from app.models.inbound_mail import InboundMail

LEAD_REF = "lead"


def _of_lead(lead_id: int) -> object:
    roots = select(InboundMail.id).where(InboundMail.lead_id == lead_id)
    return or_(InboundMail.lead_id == lead_id, InboundMail.thread_root_id.in_(roots))


async def letters(session: AsyncSession, lead_id: int) -> Sequence[InboundMail]:
    """Every inbound letter of the lead, oldest first. Spam is never a letter of a lead."""
    stmt = (
        select(InboundMail)
        .where(_of_lead(lead_id), InboundMail.status != "spam")  # type: ignore[arg-type]
        .order_by(InboundMail.received_at, InboundMail.id)
    )
    return (await session.scalars(stmt)).all()


async def latest_letter(session: AsyncSession, lead_id: int) -> InboundMail | None:
    """The client's latest letter: the one a reply of the manager answers."""
    stmt = (
        select(InboundMail)
        .where(_of_lead(lead_id), InboundMail.status != "spam")  # type: ignore[arg-type]
        .order_by(InboundMail.received_at.desc(), InboundMail.id.desc())
        .limit(1)
    )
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
