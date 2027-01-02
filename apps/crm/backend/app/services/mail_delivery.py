"""SEND-TRUE-1: the state of a letter on its item, and the bell row of a refusal.

`refused` is called in the transaction that records a refusal (the send task and the delivery
report). It rings the person who asked for the letter (`email_log.requested_by`) once per letter;
only the letters listed in `_ABOUT` have an item to lead to. Another system's letters (ERP, EDS)
learn their result from the bus (`crm.mail.failed`) and ring their own people.
"""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import BigInteger, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import mail_delivery as rules
from app.models.auth import PasswordResetToken, User
from app.models.email import EmailLog
from app.models.leads import Conversation, Lead, Message
from app.models.staff_tickets import StaffNotification
from app.repositories import events
from app.services import staff_notifications


@dataclass(frozen=True, slots=True)
class _About:
    """What the notice is about: words of «who» and the item it opens."""

    who: str
    object_kind: str
    object_id: str
    object_number: str
    notice_key: str


async def _lead(session: AsyncSession, row: EmailLog) -> _About | None:
    if row.ref_kind != "lead" or not row.ref_id:
        return None
    number = f"L-{int(row.ref_id):04d}"
    key = rules.lead_notice_key(row.ref_id, row.id)
    return _About(number, "lead", row.ref_id, number, key)


async def _employee(session: AsyncSession, row: EmailLog) -> _About | None:
    if row.user_id is None:
        return None
    name = await session.scalar(select(User.full_name).where(User.id == row.user_id))
    key = f"{rules.employee_notice_prefix(row.user_id)}:{row.id}"
    return _About(name or row.to_email, "employee", str(row.user_id), str(row.user_id), key)


_ABOUT: dict[str, Callable[[AsyncSession, EmailLog], Awaitable[_About | None]]] = {
    rules.LEAD_REPLY: _lead,
    rules.INVITE: _employee,
    rules.PASSWORD_RESET: _employee,
}


def of(row: EmailLog) -> rules.Delivery:
    return rules.delivery_of(row.status, row.error, row.refusal_reason)


async def recount_answer(session: AsyncSession, lead_id: int) -> None:
    """`last_human_msg_at` = the latest reply of a person that went out: a letter that was refused
    is not an answer, so the lead returns to «Ждут ответа» with the time it was waiting from
    (LEADS-WAIT-1). Locks the lead: the send that queued the letter commits first."""
    lead = await session.get(Lead, lead_id, with_for_update=True)
    if lead is None or lead.erased_at is not None:
        return
    letter = cast(Message.meta["email_log_id"].astext, BigInteger)
    refused_letter = (
        select(EmailLog.id)
        .where(
            EmailLog.id == letter,
            or_(
                EmailLog.status.in_(("failed", "skipped_no_smtp")),
                EmailLog.refusal_reason.is_not(None),  # returned by a delivery report
            ),
        )
        .exists()
    )
    stmt = (
        select(func.max(Message.created_at))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == lead_id,
            Message.role == "manager",
            func.coalesce(Message.meta["delivery"].astext, "sent") == "sent",
            ~refused_letter,
        )
    )
    lead.last_human_msg_at = await session.scalar(stmt)
    await events.publish(session, "lead.updated", lead_id=lead_id, owner_mode=lead.owner_mode)


async def recount_after_refusal(session: AsyncSession, row: EmailLog) -> None:
    """The refused letter was a reply to a lead: that lead may be waiting again."""
    if row.template == rules.LEAD_REPLY and row.ref_kind == "lead" and row.ref_id:
        await recount_answer(session, int(row.ref_id))


async def refused(session: AsyncSession, row: EmailLog) -> None:
    delivery = of(row)
    about_of = _ABOUT.get(row.template)
    if delivery.reason is None or row.requested_by is None or about_of is None:
        return
    about = await about_of(session, row)
    if about is None:
        return
    known = await session.scalar(
        select(StaffNotification.id).where(StaffNotification.notice_key == about.notice_key)
    )
    if known is not None:
        return
    language = await session.scalar(select(User.language).where(User.id == row.requested_by))
    title, subtitle = rules.notice_words(language or "ru", row.template, about.who, delivery.reason)
    staff_notifications.add_in(
        session,
        [row.requested_by],
        kind=rules.NOTICE_KIND,
        tab="decisions",
        title=title,
        subtitle=subtitle,
        object_kind=about.object_kind,
        object_id=about.object_id,
        object_number=about.object_number,
        notice_key=about.notice_key,
    )


async def lead_reply_message(session: AsyncSession, row: EmailLog) -> Message | None:
    """The conversation message whose letter this row is, locked: one resend at a time."""
    stmt = (
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.lead_id == int(row.ref_id or 0),
            Message.meta["email_log_id"].astext == str(row.id),
        )
        .with_for_update(of=Message)
    )
    return (await session.scalars(stmt)).first()


@dataclass(frozen=True, slots=True)
class AccessLetter:
    kind: str
    delivery: rules.Delivery
    #: The link of the latest letter is past its term: it cannot be used any more.
    link_expired: bool = False


async def access_letters(session: AsyncSession, user_ids: Iterable[int]) -> dict[int, AccessLetter]:
    """The latest sign-in link letter of each employee who still waits for it: the password is not
    set yet and the link was neither used nor cancelled (a temporary password cancels it)."""
    ids = list(user_ids)
    if not ids:
        return {}
    waiting = (
        select(User.id)
        .join(PasswordResetToken, PasswordResetToken.user_id == User.id)
        .where(
            User.id.in_(ids),
            User.must_change_password.is_(True),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.channel == "email",
        )
    )
    latest = (
        select(func.max(EmailLog.id))
        .where(EmailLog.user_id.in_(waiting), EmailLog.template.in_(rules.ACCESS_LETTERS))
        .group_by(EmailLog.user_id)
    )
    rows = await session.scalars(select(EmailLog).where(EmailLog.id.in_(latest)))
    #: A new link cancels the previous ones, so each employee has one unused token.
    expired = set(
        await session.scalars(
            select(PasswordResetToken.user_id).where(
                PasswordResetToken.user_id.in_(ids),
                PasswordResetToken.used_at.is_(None),
                PasswordResetToken.channel == "email",
                PasswordResetToken.expires_at <= datetime.now(UTC),
            )
        )
    )
    return {
        row.user_id: AccessLetter(row.template, of(row), row.user_id in expired)
        for row in rows.all()
        if row.user_id is not None
    }
