"""Letterhead of the own company as the mail sender knows it (MAIL-SIG-1).

ERP is the only owner of the company name, phone, e-mail, site, address and the footer text; it
publishes the whole snapshot `uz.railtech.erp.letterhead.updated.v1` and CRM keeps the last one in
`company_letterhead`. A snapshot older than the stored one is ignored, a repeat changes nothing. The
logo bytes are dropped on purpose; only the fingerprint of the public company logo is kept.
"""

from datetime import datetime
from typing import Any, Final

import structlog
from rt_bus import Event
from rt_bus.envelope import parse_time
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.mail_signature import Blank
from app.models.letterhead import CompanyLetterhead

logger = structlog.get_logger(__name__)

LETTERHEAD_UPDATED: Final = "uz.railtech.erp.letterhead.updated.v1"
_TEXT_FIELDS: Final = ("company_name", "brand_name", "inn", "legal_address", "footer_text")
_CONTACT_FIELDS: Final = (
    "phone",
    "email",
    "website",
    "country",
    "country_uz",
    "country_en",
    "logo_version",
)
_LANGS: Final = ("uz", "en")


def _text(value: Any, limit: int = 2000) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """The part of the event the signature needs, tolerant to unknown and missing fields."""
    head = data.get("letterhead")
    head = head if isinstance(head, dict) else {}
    contacts = head.get("contacts")
    contacts = contacts if isinstance(contacts, dict) else {}
    translations = head.get("translations")
    translations = translations if isinstance(translations, dict) else {}
    return {
        **{name: _text(head.get(name)) for name in _TEXT_FIELDS},
        "contacts": {name: _text(contacts.get(name), 255) for name in _CONTACT_FIELDS},
        "translations": {
            lang: {k: _text(v) for k, v in fields.items() if _text(v)}
            for lang in _LANGS
            if isinstance(fields := translations.get(lang), dict)
        },
    }


async def apply(session: AsyncSession, event: Event) -> bool:
    """Store the snapshot in the inbox transaction; `False` when it is older than the stored one."""
    company_id = event.data.get("erp_company_id")
    if not isinstance(company_id, int):
        logger.warning("letterhead_without_company", event_id=event.id)
        return False
    at: datetime = parse_time(event.time)
    snapshot = _snapshot(event.data)
    stmt = insert(CompanyLetterhead).values(
        erp_company_id=company_id, letterhead=snapshot, event_at=at
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[CompanyLetterhead.erp_company_id],
        set_={"letterhead": snapshot, "event_at": at},
        where=CompanyLetterhead.event_at < at,
    )
    result = await session.execute(stmt.returning(CompanyLetterhead.erp_company_id))
    applied = result.first() is not None
    if not applied:
        logger.info("letterhead_stale_ignored", event_id=event.id, company_id=company_id)
    return applied


def blank_for(snapshot: dict[str, Any] | None, lang: str) -> Blank:
    """`Blank` in the language of the letter: translated fields where ERP has them, else Russian."""
    if not snapshot:
        return Blank()
    own = (snapshot.get("translations") or {}).get(lang) or {}
    contacts = snapshot.get("contacts") or {}

    def pick(name: str) -> str:
        return str(own.get(name) or snapshot.get(name) or "")

    country = contacts.get(f"country_{lang}") or contacts.get("country") or ""
    legal = pick("company_name")
    return Blank(
        name=legal,
        brand=str(snapshot.get("brand_name") or legal),
        inn=str(snapshot.get("inn") or ""),
        legal_address=pick("legal_address"),
        footer_text=pick("footer_text"),
        phone=str(contacts.get("phone") or ""),
        email=str(contacts.get("email") or ""),
        website=str(contacts.get("website") or ""),
        country=str(country),
        logo_version=str(contacts.get("logo_version") or ""),
    )


async def current(session: AsyncSession) -> dict[str, Any] | None:
    """The stored letterhead (one own company); nothing yet - `None`."""
    stmt = select(CompanyLetterhead).order_by(CompanyLetterhead.event_at.desc()).limit(1)
    row = (await session.scalars(stmt)).first()
    return row.letterhead if row is not None else None
