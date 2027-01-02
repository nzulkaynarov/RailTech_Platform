"""Delivery reports (bounces) of our letters: link to the letter, mark the address, stop auto mail.

A bounce read from the shared mailbox (`domain/bounce.py`) is never a lead or a «Входящие» item:
`apply` links it to our outgoing letter (`email_log`), records the failure in the log row and marks
the failed address in `email_undeliverable`. Only an address we really mailed can be marked: a
forged «bounce» for a stranger's address is ignored (linked by Message-ID or by a letter sent to
that very address in the last `RECENT_DAYS`).

Permanent (5.x.x) blocks at once; soft (4.x.x) counts reports and blocks from `SOFT_LIMIT`.
Automatic mail to a blocked address is skipped (`is_blocked`); editing the address in the card
lifts the block, because the mark belongs to the address.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import events as bus_events
from app.domain.bounce import Bounce
from app.models.email import EmailLog, EmailUndeliverable
from app.schemas.notices import EmailUndeliverableOut
from app.security import audit
from app.services import mail_delivery
from app.services.mail_outgoing import CC_KEY, parse_cc

logger = structlog.get_logger(__name__)

SOFT_LIMIT: Final = 3
RECENT_DAYS: Final = 30


@dataclass(frozen=True, slots=True)
class Undeliverable:
    """What a card shows for an address: kind, plain-words reason code, when, how many reports."""

    email: str
    kind: str
    reason: str
    last_at: datetime
    reports: int

    @property
    def blocked(self) -> bool:
        return self.kind == "permanent" or self.reports >= SOFT_LIMIT


def _view(row: EmailUndeliverable) -> Undeliverable:
    return Undeliverable(row.email, row.kind, row.reason, row.last_at, row.reports)


def undeliverable_out(state: Undeliverable | None) -> EmailUndeliverableOut | None:
    """API form of a card state; `None` stays `None`."""
    if state is None:
        return None
    return EmailUndeliverableOut.model_validate(
        {
            "kind": state.kind,
            "reason": state.reason,
            "last_at": state.last_at,
            "reports": state.reports,
        }
    )


async def states(session: AsyncSession, emails: Iterable[str | None]) -> dict[str, Undeliverable]:
    """Blocked addresses among `emails` (lower-cased keys); soft ones under the limit not."""
    wanted = {e.strip().lower() for e in emails if e and e.strip()}
    if not wanted:
        return {}
    rows = await session.scalars(
        select(EmailUndeliverable).where(EmailUndeliverable.email.in_(wanted))
    )
    return {v.email: v for v in map(_view, rows) if v.blocked}


async def is_blocked(session: AsyncSession, email: str | None) -> bool:
    return bool(email) and bool(await states(session, [email]))


@dataclass(frozen=True, slots=True)
class Applied:
    """`linked` — the report is about one of our letters (by id or by address); `marked` — the
    addresses blocked for it (only a link by OUR Message-ID may mark)."""

    linked: bool
    marked: tuple[str, ...] = ()


async def _link(
    session: AsyncSession, bounce: Bounce, now: datetime
) -> tuple[EmailLog | None, bool]:
    """Our letter the report is about and whether it is proven by our Message-ID. Message-ID of the
    attached copy, of the text or of the report's references proves it; the failed recipient with
    a recent sent letter only annotates the log row: anyone can write a «report» for an address
    we mailed, so it must never mark the address."""
    for message_id in (bounce.original_message_id, *bounce.reply_ids):
        if not message_id:
            continue
        row = await session.scalar(
            select(EmailLog).where(EmailLog.message_id == message_id).limit(1)
        )
        if row is not None:
            return row, True
    since = now - timedelta(days=RECENT_DAYS)
    for address in bounce.recipients:
        row = await session.scalar(
            select(EmailLog)
            .where(
                EmailLog.to_email == address,
                EmailLog.status == "sent",
                EmailLog.sent_at >= since,
            )
            .order_by(EmailLog.sent_at.desc())
            .limit(1)
        )
        if row is not None:
            return row, False
    return None, False


def _letter_addresses(row: EmailLog) -> set[str]:
    cc = parse_cc((row.thread_headers or {}).get(CC_KEY))
    return {row.to_email, *(a.lower() for a in cc)}


def _reported_address(row: EmailLog, bounce: Bounce) -> str:
    """The address the journal names for a report: the main recipient when the report is about it
    or names nobody, otherwise the first address of this letter it names."""
    main = row.to_email.lower()
    if not bounce.recipients or main in bounce.recipients:
        return main
    ours = _letter_addresses(row)
    named = next((a for a in bounce.recipients if a in ours), bounce.recipients[0])
    return named[:320]


async def apply(
    session: AsyncSession, bounce: Bounce, report_id: str, now: datetime | None = None
) -> Applied:
    """Record the report. Not linked — nothing is written; linked by address — only the log row;
    linked by our Message-ID — the failed addresses of that very letter are marked too."""
    moment = now or datetime.now(UTC)
    row, proven = await _link(session, bounce, moment)
    if row is None:
        logger.info("bounce_unlinked", recipients=len(bounce.recipients))
        return Applied(False)
    if row.bounce_message_id == report_id:
        return Applied(True)  # the same report read again (a reset mailbox position)
    row.bounced_at, row.bounce_message_id = moment, report_id[:255]
    row.bounce_status = bounce.status
    row.bounce_reason = bounce.reason
    row.bounce_address = _reported_address(row, bounce)
    marked: list[str] = []
    if proven:
        # A report that names recipients marks those of this letter (the Cc address itself, not
        # the main one); only a report that names nobody falls back to the main recipient.
        allowed = _letter_addresses(row)
        addresses = (
            [a for a in bounce.recipients if a in allowed] if bounce.recipients else [row.to_email]
        )
        marked = [await _mark(session, a, bounce, row.id, report_id, moment) for a in addresses]
    if proven and await _refuses(session, row, bounce):
        row.refusal_reason = bounce.reason
        # Письмо другой системы (ERP, EDS) с просьбой об итоге: адресат не получит его — отправитель
        # узнаёт событием `crm.mail.failed` с причиной отчёта (УВ-2).
        await bus_events.mail_result(session, row, bounce_reason=bounce.reason)
        # SEND-TRUE-1: the person who sent the letter learns it came back
        await mail_delivery.refused(session, row)
        await mail_delivery.recount_after_refusal(session, row)
    await audit.record(
        session,
        audit.Actor.system(),
        "email.bounce",
        "email_log",
        row.id,
        after={"kind": bounce.severity, "reason": bounce.reason, "status": bounce.status},
    )
    logger.info("bounce_applied", email_log_id=row.id, kind=bounce.severity, reason=bounce.reason)
    return Applied(True, tuple(marked))


async def _refuses(session: AsyncSession, row: EmailLog, bounce: Bounce) -> bool:
    """The one finality rule for the bus event, the state on the item and the bell: a report about
    the main recipient (or naming nobody) that is permanent, or soft for an address that has
    collected `SOFT_LIMIT` reports. A letter is refused once and no later report lifts it; a report
    about a copy address does not change the letter."""
    main = row.to_email.lower()
    if row.refusal_reason is not None:
        return False
    if bounce.recipients and main not in bounce.recipients:
        return False
    return bounce.severity == "permanent" or main in await states(session, [main])


async def _mark(
    session: AsyncSession,
    email: str,
    bounce: Bounce,
    email_log_id: int,
    report_id: str,
    now: datetime,
) -> str:
    current = await session.scalar(
        select(EmailUndeliverable).where(EmailUndeliverable.email == email).with_for_update()
    )
    if current is None:
        session.add(
            EmailUndeliverable(
                email=email,
                kind=bounce.severity,
                reports=1,
                reason=bounce.reason,
                status_code=bounce.status,
                diagnostic=bounce.diagnostic or None,
                first_at=now,
                last_at=now,
                last_report_id=report_id[:255],
                email_log_id=email_log_id,
            )
        )
        return email
    if current.last_report_id == report_id:
        return email
    current.reports += 1
    current.last_at, current.last_report_id = now, report_id[:255]
    current.email_log_id = email_log_id
    if bounce.severity == "permanent" or current.kind == "permanent":
        current.kind = "permanent"
    current.reason, current.status_code = bounce.reason, bounce.status
    current.diagnostic = bounce.diagnostic or current.diagnostic
    return email
