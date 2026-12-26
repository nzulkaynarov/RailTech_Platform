"""A signature belongs to the content the signer saw (SEC-EDS-1).

The mark is one digest of everything the signer is shown and that goes out. It is computed, not stored: the card
returns it, `sign` requires it back and compares it under the document row lock.
"""

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import EdsError
from app.models import Document, JournalEntry
from app.schemas.common import FileRef
from app.services import files, journal, renders, signing_state

#: Journal facts that change the content of a letter awaiting signature.
CONTENT_CHANGED = "document.content_changed"
_CHANGE_ACTIONS = (CONTENT_CHANGED, "file.version_added")


async def preview_hash(session: AsyncSession, document: Document) -> str | None:
    """The digest of everything the preview PDF of this letter prints now (letterhead, signature block, executor);
    `None` when there is no such preview."""
    if document.kind != "letter_out" or document.body is None or renders.is_final(document):
        return None
    try:
        payload, _ = await renders.build_payload(session, document)
    except EdsError:
        return None
    return renders.digest(payload)


def digest(document: Document, attachments: Sequence[FileRef], preview: str | None) -> str:
    content = {
        "preview": preview,
        "kind": document.kind,
        "subject": document.subject,
        "text": document.text,
        "body": document.body,
        "recipient": [
            document.recipient_name,
            document.recipient_inn,
            document.recipient_company_id,
            document.recipient_contact_id,
            document.recipient_attention,
            document.recipient_email,
        ],
        "amount": None if document.amount is None else f"{document.amount:.2f}",
        "currency": None if document.amount is None else document.currency,
        "due_date": document.due_date.isoformat() if document.due_date else None,
        "invoice_later": bool(document.invoice_later),
        "signer": [document.chosen_signer_crm_user_id, document.signatory_name, document.signatory_position],
        "addressee": document.addressee_crm_user_id,
        "in_reply_to": str(document.in_reply_to) if document.in_reply_to else None,
        "deal": [document.erp_deal_id, document.deal_number],
        "files": sorted([str(f.id), f.version, f.sha256] for f in attachments),
    }
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def current(session: AsyncSession, document: Document) -> str:
    attachments = await files.refs_for(session, document_id=document.id)
    return digest(document, attachments, await preview_hash(session, document))


async def of_render(session: AsyncSession, document: Document, render_hash: str) -> str | None:
    """The mark the PDF `render_hash` describes: the current one if it is the PDF of the current content."""
    if render_hash != await preview_hash(session, document):
        return None
    return await current(session, document)


async def note_change(session: AsyncSession, document: Document, before: str, *, by: int) -> None:
    """Journal the fact that the content differs from `before` (the signer's task shows when it last did)."""
    if await current(session, document) != before:
        await journal.record(session, CONTENT_CHANGED, by=by, document_id=document.id)


async def changed_at(session: AsyncSession, document: Document) -> datetime | None:
    """When the content of a letter awaiting signature last changed after it was handed over."""
    if not signing_state.is_awaiting_signature(document) or document.registration_requested_at is None:
        return None
    found = await session.execute(
        select(func.max(JournalEntry.at)).where(
            JournalEntry.document_id == document.id,
            JournalEntry.action.in_(_CHANGE_ACTIONS),
            JournalEntry.at > document.registration_requested_at,
        )
    )
    return found.scalar_one()
