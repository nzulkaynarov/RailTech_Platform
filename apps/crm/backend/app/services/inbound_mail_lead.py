"""A new letter that belongs to an open lead joins it at ingest (CONV-1, ADR-0023 §1).

Three ways to know the lead, in this order:

* `thread` - the letter answers a letter whose thread root is a lead's letter;
* `sent` - it answers a letter WE sent to the lead (our Message-ID is only in `email_log`);
* `address` - it is unthreaded, from the VERIFIED address of EXACTLY ONE open lead.

Not sure (two open leads of the address, a closed or erased lead, a letter of the queue that is
no lead) - nothing is linked and the letter goes the old way: into the queue, a reply reopens its
root. The linked letter is done at once (outcome `lead`): the lead conversation shows it, the
queue does not ask anyone to process it again.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.stages import OwnerMode
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead
from app.repositories import events, lead_mail
from app.repositories import inbound_mail as mail_repo
from app.repositories import lead_intake as leads_repo
from app.security import audit

logger = structlog.get_logger(__name__)

How = Literal["thread", "sent", "address"]


@dataclass(frozen=True, slots=True)
class LetterLink:
    lead: Lead
    #: The letter the new one nests under in the queue (None - the lead has no letter of its own).
    root: InboundMail | None
    how: How


def is_open(lead: Lead | None) -> bool:
    return (
        lead is not None
        and lead.erased_at is None
        and lead.discarded_kind is None
        and lead.stage not in leads_repo.CLOSED_STAGES
    )


def single(leads: list[Lead]) -> Lead | None:
    """The one open lead of an address; two or none - not sure, so none."""
    return leads[0] if len(leads) == 1 else None


async def _locked(session: AsyncSession, lead_id: int) -> Lead | None:
    lead = await session.get(Lead, lead_id, with_for_update=True)
    return lead if is_open(lead) else None


async def resolve(
    session: AsyncSession,
    from_email: str,
    ids: list[str],
    root: InboundMail | None,
    *,
    verified: bool = False,
) -> LetterLink | None:
    """`verified`: the sender passed SPF/DKIM/DMARC. A bare `From` proves nothing (forged, or no
    check possible at all), so only a verified letter is linked by the address alone; a threaded
    answer needs the Message-ID of a letter of the lead and may join without it."""
    if root is not None:
        if root.lead_id is None:
            return None
        lead = await _locked(session, root.lead_id)
        return LetterLink(lead, root, "thread") if lead is not None else None
    sent = await lead_mail.lead_of_sent(session, ids)
    if sent is not None:
        lead = await _locked(session, sent)
        if lead is not None:
            return LetterLink(lead, await mail_repo.letter_of_lead(session, lead.id), "sent")
    if not from_email or not verified:
        return None
    found = single(await leads_repo.open_leads_by_email(session, from_email))
    if found is None:
        return None
    lead = await _locked(session, found.id)
    if lead is None:
        return None
    return LetterLink(lead, await mail_repo.letter_of_lead(session, lead.id), "address")


def mark(
    values: dict[str, object], link: LetterLink, now: datetime, *, keep_open: bool = False
) -> None:
    """The row of a linked letter: done with the outcome `lead`, nested under the lead's letter.

    `keep_open` (files, or a type given by a sender rule): the clerk still has to look at it.
    The letter belongs to the lead and keeps its thread link; an unthreaded one stays a root of
    the queue, `new`. A threaded one is a child (the queue lists roots): the ingest reopens its
    root like after any answer in the chain, so the clerk finds it there."""
    if keep_open:
        values.update(lead_id=link.lead.id)
        if link.root is not None:
            values.update(thread_root_id=link.root.id, status="done")
        return
    values.update(
        lead_id=link.lead.id,
        status="done",
        outcome="lead",
        handled_at=now,
        thread_root_id=link.root.id if link.root is not None else None,
    )


async def join(session: AsyncSession, link: LetterLink, mail_id: int, now: datetime) -> None:
    """The lead waits for an answer: unread, up in the lists, the Platform refreshes the card."""
    lead = link.lead
    lead.last_lead_msg_at = now
    handed_over = lead.owner_mode == OwnerMode.BOT and lead.assigned_user_id is None
    if handed_over:  # nobody leads it and the bot does not answer e-mail: wait for a person
        lead.owner_mode = OwnerMode.PAUSED.value
    if link.root is not None:
        link.root.activity_at = max(link.root.activity_at, now)
    await events.publish(session, "lead.updated", lead_id=lead.id)
    await audit.record(
        session,
        audit.Actor.system(),
        "inbound_mail.lead_link",
        "inbound_mail",
        mail_id,
        after={"lead_id": lead.id, "how": link.how},
    )
    logger.info("inbound_mail_joined_lead", mail_id=mail_id, lead_id=lead.id, how=link.how)
