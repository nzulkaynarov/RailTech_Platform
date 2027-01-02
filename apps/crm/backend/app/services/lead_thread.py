"""The lead conversation shows every inbound letter linked to the lead (CONV-1).

A letter is rendered from its `inbound_mail` row (sender, date, subject, text without the quote
and the signature, the quote collapsed, files as the same stored objects) - never copied into
`messages`. Its item gets the id `MAIL_ITEM_BASE + mail_id`: the numbers of real messages stay
far below, so `before_id` paging, the attachment route and «В заявку» keep working with one
integer id. The subject-only message that «Создать лид» wrote for the letter is replaced by the
item (same `meta.inbound_mail_id`), so the letter never shows twice. Old leads need no data
migration: the items come from `inbound_mail.lead_id` and from the thread roots.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailLog
from app.models.inbound_mail import InboundMail
from app.models.leads import Conversation, Lead, Message
from app.models.qualification import QualifierRun
from app.repositories import crm, lead_mail, lead_views
from app.schemas.leads import MessageMailOut, MessageOut
from app.services import bounces, mail_delivery
from app.services.mail import can_resend

#: Real message ids are far below; the item of a letter is `MAIL_ITEM_BASE + inbound_mail.id`.
MAIL_ITEM_BASE = 2_000_000_000
#: The collapsed quote of a letter in the item: the rest stays in the letter card.
QUOTE_MAX = 6_000
MAX_FILES = 20
#: The item of the site request (LEADS-WAIT-1). One per lead: letter ids start at 1, so the number
#: is free, and as a cursor (the oldest item of a page) it means «nothing is earlier».
WEB_REQUEST_ITEM_ID = MAIL_ITEM_BASE


def mail_id_of_item(message_id: int) -> int | None:
    """The letter an item id stands for; a real message id - None."""
    return message_id - MAIL_ITEM_BASE if message_id > MAIL_ITEM_BASE else None


def files_of(row: InboundMail) -> list[dict[str, Any]]:
    """Files of the letter shown in the conversation, in the order of the item's attachments:
    stored ones only, inline pictures (a signature logo) are not the client's files."""
    files = [
        item
        for item in row.attachments or []
        if isinstance(item, dict) and item.get("storage_key") and not item.get("inline")
    ]
    return files[:MAX_FILES]


def item_of(row: InboundMail) -> MessageOut:
    name = (row.from_name or "").strip() or row.from_email
    return MessageOut(
        id=MAIL_ITEM_BASE + row.id,
        role="lead",
        text=row.text or "",
        channel="email",
        author_name=name or None,
        attachments=[
            {
                "kind": "file",
                "name": str(f.get("name") or "file"),
                "mime": str(f.get("content_type") or "application/octet-stream"),
                "size": int(f.get("size") or 0),
                "stored": True,
            }
            for f in files_of(row)
        ],
        sent_by_user_id=None,
        created_at=row.received_at,
        meta={
            "channel": "email",
            "inbound_mail_id": row.id,
            "letter": {
                "mail_id": row.thread_root_id or row.id,
                "subject": row.subject or "",
                "from_email": row.from_email,
                "from_name": row.from_name or None,
                "cc": [str(a) for a in row.cc_addrs or []],
                "quote": (row.text_tail or "")[:QUOTE_MAX] or None,
                "sender_check": row.sender_auth if row.sender_auth != "verified" else None,
            },
        },
    )


async def web_request_item(session: AsyncSession, lead_id: int) -> MessageOut | None:
    """The request of the site form as the client's first message (LEADS-WAIT-1).

    The form writes the request as a message. Leads created before that keep it only in
    `need_summary`, so for them the conversation draws it from the lead's fields (no data
    migration). A repeat request is a message of its own, whatever its words. Not drawn when the
    request is a message already (the original or the bot's copy), or a successful qualifier run
    has rewritten the summary in its own words."""
    saved = exists().where(
        Message.conversation_id == Conversation.id,
        Conversation.lead_id == lead_id,
        or_(Message.meta["saved_request"].is_not(None), Message.meta["site_request"].is_not(None)),
    )
    rewritten = exists().where(QualifierRun.lead_id == lead_id, QualifierRun.error.is_(None))
    stmt = select(Lead).where(
        Lead.id == lead_id,
        Lead.need_summary.is_not(None),
        lead_views.came_by_site_form(),
        ~saved,
        ~rewritten,
    )
    lead = await session.scalar(stmt)
    if lead is None or not lead.need_summary:
        return None
    return MessageOut(
        id=WEB_REQUEST_ITEM_ID,
        role="lead",
        text=lead.need_summary,
        channel="web",
        author_name=lead.display_name or None,
        attachments=[],
        sent_by_user_id=None,
        created_at=lead.created_at,
        meta={"channel": "web", "web_request": True},
    )


async def with_mail(
    session: AsyncSession,
    lead_id: int,
    items: list[MessageOut],
    reader_id: int,
    *,
    sees_all: bool,
) -> list[MessageOut]:
    """SEND-TRUE-1: a reply by e-mail carries the state of its letter. «Send again» is offered to
    whoever may resend it in the mail journal, for a refused letter, while the lead still has that
    address and the address is not marked undeliverable."""
    ids = {
        m.id: m.meta["email_log_id"] for m in items if isinstance(m.meta.get("email_log_id"), int)
    }
    if not ids:
        return items
    rows = await session.scalars(select(EmailLog).where(EmailLog.id.in_(ids.values())))
    letters = {row.id: row for row in rows.all()}
    lead = await session.get(Lead, lead_id)
    address = (lead.email or "").strip().lower() if lead is not None else ""
    blocked = await bounces.is_blocked(session, address)
    for item in items:
        row = letters.get(ids.get(item.id, 0))
        if row is None:
            continue
        delivery = mail_delivery.of(row)
        item.mail = MessageMailOut(
            email_log_id=row.id,
            state=delivery.state,
            reason=delivery.reason,
            can_resend=delivery.state == "failed"
            and (sees_all or row.requested_by == reader_id)
            and row.to_email == address
            and not blocked
            and can_resend(row),
        )
    return items


async def page(
    session: AsyncSession,
    lead_id: int,
    limit: int,
    before_id: int | None,
    message_out: Callable[[Message], MessageOut],
) -> list[MessageOut]:
    """One page of the conversation, oldest first: messages and letters in ONE date order.

    The cursor stays a message id (`before_id`: the oldest message of the page above). A page
    holds `limit` messages and the letters of its time window: from its oldest message (the
    last page - from the beginning) up to the message of the cursor (the first page - up to now),
    so «show earlier» never puts a letter above older messages. The subject-only message that
    «Создать лид» wrote for a letter is dropped on every page: the letter item replaces it. The
    site request is the oldest item: it comes with the page that reaches the beginning."""
    if before_id is not None and before_id >= WEB_REQUEST_ITEM_ID:
        return []
    letter_ids = await lead_mail.letter_ids(session, lead_id)
    upper = None
    if before_id is not None:
        edge = await crm.lead_message(session, lead_id, before_id)
        upper = edge.created_at if edge is not None else None
    rows = await crm.messages(session, lead_id, limit, before_id, skip_mail_ids=letter_ids)
    # The screen cursor is the OLDEST message by date, which need not be the smallest id
    lower = min(m.created_at for m in rows) if len(rows) >= limit else None
    letters = await lead_mail.letters(session, lead_id, since=lower, before=upper)
    items = [message_out(m) for m in rows] + [item_of(row) for row in letters]
    if len(rows) < limit and (request := await web_request_item(session, lead_id)):
        items.append(request)
    return sorted(items, key=lambda m: (m.created_at, m.id))
