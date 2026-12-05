"""Ответ менеджера лиду письмом (CH-1): с почты компании, запись в переписку лида `channel=email`.

Письмо идёт обычным путём `MailService.send_rendered` (очередь, журнал, ошибки подключения).
Повтор с тем же ключом второго письма не шлёт: ответ ищется по ключу под блокировкой лида.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import ConflictError, Reason
from app.domain.inbound_mail import reply_subject, thread_references
from app.models.inbound_mail import InboundMail
from app.models.leads import Conversation, Lead, Message
from app.repositories import crm as crm_repo
from app.repositories import inbound_mail_views as views
from app.services import bounces, message_log
from app.services.mail import MailService
from app.services.mail_signature import Kind, sign_letter
from app.services.mail_templates import RenderedEmail
from app.services.settings import SettingsService

EMAIL = "email"
TEMPLATE = "lead_reply"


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


async def _thread(session: AsyncSession, lead_id: int) -> tuple[str, dict[str, str] | None]:
    """The reply of a lead made from a letter goes into the same mail thread: «Re: <subject>» with
    `In-Reply-To`/`References` of the client's last letter. Other leads: the lead number."""
    root = (
        await session.scalars(
            select(InboundMail)
            .where(InboundMail.lead_id == lead_id, InboundMail.thread_root_id.is_(None))
            .order_by(InboundMail.id.desc())
            .limit(1)
        )
    ).first()
    if root is None:
        return f"L-{lead_id:04d}", None
    latest = await views.latest_incoming(session, root.id) or root
    return reply_subject(root.subject), {
        "In-Reply-To": f"<{latest.message_id}>",
        "References": thread_references(latest.message_id, latest.references),
    }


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
        subject, headers = await _thread(session, lead_id)
        # New letter - full signature and footer; a reply inside a thread - the short ones. A reply
        # into the client's own letter thread counts as a reply even if we never wrote there before.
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
                kind,
                lead.language,
                text,
                html,
                f"L-{lead_id:04d}",
            )
        sent = await mail.send_rendered(
            TEMPLATE,
            lead.email or "",
            RenderedEmail(subject=subject, body=mail_text, lang=lead.language, html=mail_html),
            requested_by=sent_by_user_id,
            ref=("lead", str(lead_id)),
            thread_headers=headers,
        )
        message.meta = {**message.meta, "email_log_id": sent.id}
        lead.last_human_msg_at = datetime.now(UTC)
        return message.id
