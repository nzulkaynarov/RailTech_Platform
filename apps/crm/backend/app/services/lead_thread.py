"""The lead conversation shows every inbound letter linked to the lead (CONV-1).

A letter is rendered from its `inbound_mail` row (sender, date, subject, text without the quote
and the signature, the quote collapsed, files as the same stored objects) - never copied into
`messages`. Its item gets the id `MAIL_ITEM_BASE + mail_id`: the numbers of real messages stay
far below, so `before_id` paging, the attachment route and «В заявку» keep working with one
integer id. The subject-only message that «Создать лид» wrote for the letter is replaced by the
item (same `meta.inbound_mail_id`), so the letter never shows twice. Old leads need no data
migration: the items come from `inbound_mail.lead_id` and from the thread roots.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inbound_mail import InboundMail
from app.repositories import lead_mail
from app.schemas.leads import MessageOut

#: Real message ids are far below; the item of a letter is `MAIL_ITEM_BASE + inbound_mail.id`.
MAIL_ITEM_BASE = 2_000_000_000
#: The collapsed quote of a letter in the item: the rest stays in the letter card.
QUOTE_MAX = 6_000
MAX_FILES = 20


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
                "mail_id": row.id,
                "subject": row.subject or "",
                "from_email": row.from_email,
                "from_name": row.from_name or None,
                "cc": [str(a) for a in row.cc_addrs or []],
                "quote": (row.text_tail or "")[:QUOTE_MAX] or None,
            },
        },
    )


async def with_letters(
    session: AsyncSession, lead_id: int, messages: Sequence[MessageOut], *, first_page: bool
) -> list[MessageOut]:
    """The page of messages plus the letters of the lead, oldest first. Letters are few and come
    with the first page (the newest one); older pages are messages only."""
    if not first_page:
        return list(messages)
    rows = await lead_mail.letters(session, lead_id)
    if not rows:
        return list(messages)
    shown = {row.id for row in rows}
    kept = [m for m in messages if m.meta.get("inbound_mail_id") not in shown]
    items = [item_of(row) for row in rows]
    return sorted([*kept, *items], key=lambda m: (m.created_at, m.id))
