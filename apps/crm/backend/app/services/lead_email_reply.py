"""Ответ менеджера лиду письмом (CH-1): с почты компании, запись в переписку лида `channel=email`.

Письмо идёт обычным путём `MailService.send_rendered` (очередь, журнал, ошибки подключения).
Повтор с тем же ключом второго письма не шлёт: ответ ищется по ключу под блокировкой лида.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ConflictError, Reason, ValidationFailedError
from app.domain.inbound_mail import reply_subject, thread_references
from app.domain.inbound_mail_flow import lead_reply_allowed, lead_reply_copy
from app.domain.signature_sets import LetterFacts, SigSet
from app.models.leads import Conversation, Lead, Message
from app.repositories import crm as crm_repo
from app.repositories import inbound_mail as mail_repo
from app.repositories import lead_mail
from app.services import bounces, company_letterhead, message_log
from app.services.mail import LEAD_REPLY_TEMPLATE, MailService
from app.services.mail_signature import Kind, known_counterparty, lead_has_deal, sign_letter
from app.services.mail_templates import RenderedEmail
from app.services.settings import SettingsService

EMAIL = "email"
TEMPLATE = LEAD_REPLY_TEMPLATE
#: The subject of the first letter to a lead, in the language of the lead (uz: Latin, the new
#: alphabet). No `L-NNNN`: the number of the lead is an internal one, the client never sees it.
_FIRST_SUBJECT = {
    "ru": "Ответ на ваш запрос",
    "uz": "Sörovingizga javob",
    "en": "Reply to your request",
}


async def email_conversation(session: AsyncSession, lead_id: int) -> Conversation:
    stmt = (
        select(Conversation)
        .where(
            Conversation.lead_id == lead_id,
            Conversation.channel == EMAIL,
            Conversation.is_open,
        )
        .order_by(Conversation.id.desc())
        .limit(1)
    )
    found = (await session.scalars(stmt)).first()
    if found is not None:
        return found
    conversation = Conversation(lead_id=lead_id, channel=EMAIL, is_open=True)
    session.add(conversation)
    await session.flush()
    return conversation


async def _has_earlier_reply(session: AsyncSession, conversation_id: int) -> bool:
    stmt = select(Message.id).where(
        Message.conversation_id == conversation_id, Message.role == "manager"
    )
    return (await session.scalars(stmt.limit(1))).first() is not None


def first_subject(lang: str, brand: str) -> str:
    """«Ответ на ваш запрос — <бренд>» in the language of the lead; no brand - without the tail."""
    head = _FIRST_SUBJECT.get(lang, _FIRST_SUBJECT["ru"])
    return f"{head} — {brand}" if brand else head


async def _thread(
    session: AsyncSession, lead_id: int, lang: str = "ru"
) -> tuple[str, dict[str, str] | None]:
    """The reply goes into the client's latest VERIFIED letter: «Re: <its subject>» with
    `In-Reply-To` and `References` of that letter (a letter linked at ingest counts, not only the
    root a lead was made from). No verified letter: the root the lead was made from. A lead
    without a letter: «Ответ на ваш запрос — <brand>» in the language of the lead."""
    latest = await lead_mail.latest_letter(session, lead_id, verified=True)
    if latest is None:  # no verified letter: the letter the lead was made from, if any
        latest = await mail_repo.letter_of_lead(session, lead_id)
    if latest is None:
        blank = company_letterhead.blank_for(await company_letterhead.current(session), lang)
        return first_subject(lang, (blank.brand or blank.name).strip()), None
    return reply_subject(latest.subject), {
        "In-Reply-To": f"<{latest.message_id}>",
        "References": thread_references(latest.message_id, latest.references),
    }


async def copy_of(
    session: AsyncSession, lead_id: int, client: str, own: Sequence[str]
) -> tuple[list[str], set[str]]:
    """(default copy, addresses a copy may go to): Cc of the client's latest letter is kept, but
    only letters whose sender is verified (SPF/DKIM/DMARC) name addresses: a forged `From` could
    otherwise put anybody on the copy of our reply."""
    letters = [m for m in await lead_mail.letters(session, lead_id) if m.sender_auth == "verified"]
    if not letters:
        return [], set()
    latest = letters[-1]
    default = lead_reply_copy(latest.to_addrs or [], latest.cc_addrs or [], own, client)
    allowed = lead_reply_allowed(
        [(m.from_email, m.to_addrs or [], m.cc_addrs or []) for m in letters], own, client
    )
    return default, allowed


async def _copy(
    session: AsyncSession, mail: MailService, lead_id: int, client: str, asked: Sequence[str] | None
) -> list[str]:
    """Copy of the reply: exactly the list the manager saw in the field. No `cc` - no copy (a
    client that does not show the field, e.g. the screen of another channel, never copies
    strangers); an address outside the verified letters of the lead is refused."""
    if not asked:
        return []
    _, allowed = await copy_of(session, lead_id, client, await mail.own_addresses())
    chosen = list(dict.fromkeys(a.strip().lower() for a in asked if a.strip()))
    if any(a not in allowed for a in chosen):
        raise ValidationFailedError("copy address is not a participant of the letters", field="cc")
    return chosen


async def send_reply(
    sessions: async_sessionmaker[AsyncSession],
    mail: MailService,
    lead_id: int,
    text: str,
    key: str | None,
    *,
    sent_by_user_id: int,
    on_behalf_of: int | None = None,
    html: str | None = None,
    settings: SettingsService | None = None,
    cc: Sequence[str] | None = None,
    signature_set: SigSet | None = None,
) -> int:
    """Письмо клиенту и сообщение в переписке одной транзакцией: без почты (409
    `smtp_not_configured`) сообщения в переписке не остаётся. Возвращает id сообщения."""
    async with sessions() as session, session.begin():
        if key is not None:
            lock = func.hashtextextended(f"reply:{lead_id}:{key}", 0)
            await session.execute(select(func.pg_advisory_xact_lock(lock)))
            found = await crm_repo.reply_by_key(session, lead_id, key)
            if found is not None:
                return found.id
        lead = await session.get(Lead, lead_id, with_for_update=True)
        if lead is None or not (lead.email or "").strip():
            raise ConflictError("lead has no e-mail", reason=Reason.NO_REPLY_CHANNEL)
        if await bounces.is_blocked(session, lead.email):
            # Адрес мог стать недоставляемым после выбора канала: перепроверка под блокировкой лида.
            raise ConflictError("address is undeliverable", reason=Reason.EMAIL_UNDELIVERABLE)
        conversation = await email_conversation(session, lead_id)
        subject, headers = await _thread(session, lead_id, lead.language)
        copy = await _copy(session, mail, lead_id, lead.email or "", cc)
        # The footer: a new letter - the full one, a reply inside a thread - one line (a reply
        # into the client's own letter thread counts even if we never wrote there). The signature
        # set is the other axis: it comes from the facts of the letter (the person's wins).
        in_thread = headers is not None or await _has_earlier_reply(session, conversation.id)
        kind: Kind = "short" if in_thread else "full"
        meta: dict[str, Any] = {"mode": "manager", "channel": EMAIL, "delivery": "sent"}
        if key is not None:
            meta["client_message_id"] = key
        if on_behalf_of is not None:
            meta["on_behalf_of_user_id"] = on_behalf_of
        message = await message_log.add(
            session,
            conversation,
            role="manager",
            text=text,
            sent_by_user_id=sent_by_user_id,
            meta=meta,
        )
        mail_text, mail_html = text, html
        if settings is not None:
            mail_text, mail_html = await sign_letter(
                session,
                settings,
                sent_by_user_id,
                LetterFacts(
                    is_lead=True,
                    lead_has_deal=await lead_has_deal(session, lead),
                    inbound_known=await known_counterparty(session, lead.email),
                ),
                kind,
                lead.language,
                text,
                html,
                manual=signature_set,
            )
        sent = await mail.send_rendered(
            TEMPLATE,
            lead.email or "",
            RenderedEmail(subject=subject, body=mail_text, lang=lead.language, html=mail_html),
            requested_by=sent_by_user_id,
            ref=("lead", str(lead_id)),
            thread_headers=headers,
            cc=copy,
        )
        message.meta = {**message.meta, "email_log_id": sent.id, **({"cc": copy} if copy else {})}
        lead.last_human_msg_at = datetime.now(UTC)
        return message.id
