"""Signature and footer for a letter of a person (MAIL-SIG-1): data from the base at send time.

The name, position, phone and e-mail come from the staff profile, the company part from the
letterhead projection (ERP is its owner), the cabinet address from the company settings (the
logo in the header is fetched from there). Nothing
is typed into a letter by hand; if the letterhead has not arrived yet the person still signs with
the name, the position and the phone.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.mail_signature import Kind, Staff, attach, sign_off
from app.domain.staff_positions import display as display_position
from app.domain.staff_positions import find as find_position
from app.models.auth import User
from app.services import company_letterhead
from app.services.settings import SettingsService
from app.services.staff_positions import copy_in

__all__ = ["Kind", "sign_letter"]


async def sign_letter(
    session: AsyncSession,
    settings: SettingsService,
    user_id: int,
    kind: Kind,
    lang: str,
    text: str,
    html: str | None,
    reference: str = "",
) -> tuple[str, str | None]:
    """The letter: body, signature, footer; HTML goes out in the section 8 shell, plain stays plain.

    `reference` is the document number for the header (a lead letter - its `L-NNNN`)."""
    user = await session.get(User, user_id)
    if user is None:
        return text, html
    # Выбранная из справочника должность — на языке письма (пустой перевод — русский).
    chosen = (
        find_position(user.position_code, await copy_in(session)) if user.position_code else None
    )
    staff = Staff(
        name=(user.full_name or "").strip(),
        position=display_position(user.position, chosen.names() if chosen else None, lang) or "",
        phone=(user.phone or "").strip(),
        email=(user.email or "").strip(),
    )
    blank = company_letterhead.blank_for(await company_letterhead.current(session), lang)
    cabinet = (await settings.get()).company.cabinet_url
    return attach(
        text, html, sign_off(kind, lang, staff, blank, cabinet), blank, cabinet, reference
    )
