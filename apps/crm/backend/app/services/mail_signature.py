"""Signature and footer for a letter of a person (MAIL-SIG-1, SIG-1): data from the base.

The one builder of every letter that goes out of the ensemble. The name, position, phone and e-mail
come from the staff profile, the company part from the letterhead projection (ERP is its owner),
the cabinet address from the company settings (the logo in the header is fetched from there).
Nothing is typed into a letter by hand; if the letterhead has not arrived yet the person still
signs with the name and the position.

Which lines the letter gets is the set (`company` or `direct`), chosen by one rule from the facts
of the letter (`domain/signature_sets.py`, the rule and the lines of each set are the setting
`mail_signature`); the footer (full or one line) is the other axis and depends on the thread.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.mail_signature import Kind, Signed, Staff, attach, sign_off, signature
from app.domain.signature_sets import LetterFacts, SigSet, pick_set
from app.domain.staff_positions import display as display_position
from app.domain.staff_positions import find as find_position
from app.models.auth import User
from app.models.deals import Deal
from app.models.leads import Lead
from app.repositories import inbound_mail as inbound_repo
from app.services import company_letterhead
from app.services.settings import SettingsService
from app.services.staff_positions import copy_in

__all__ = ["Kind", "choose_set", "lead_has_deal", "sign_letter", "signature_of_executor"]


async def choose_set(
    settings: SettingsService, facts: LetterFacts, manual: SigSet | None = None
) -> SigSet:
    """The one place where the set of a letter is decided: the person's choice, else the rule."""
    rules = (await settings.get()).mail_signature.rule_map()
    return pick_set(facts, rules, manual)  # type: ignore[arg-type]


async def known_counterparty(session: AsyncSession, email: str | None) -> bool:
    """The address is a contact of an active client in the base. The only sign of «known» for the
    signature: an INN named in the text of a letter proves nothing (anyone can write it)."""
    address = (email or "").strip().lower()
    if not address:
        return False
    return await inbound_repo.client_by_email(session, address) is not None


async def lead_has_deal(session: AsyncSession, lead: Lead) -> bool:
    """A request or a deal of the lead (or of the client it became): from data, not from numbers."""
    cond = Deal.lead_id == lead.id
    if lead.client_id is not None:
        cond = cond | (Deal.client_id == lead.client_id)
    return (await session.scalars(select(Deal.id).where(cond).limit(1))).first() is not None


async def _staff(
    session: AsyncSession, user_id: int, lang: str, *, active_only: bool = False
) -> Staff | None:
    user = await session.get(User, user_id)
    if user is None or (active_only and not user.is_active):
        return None
    # The position from the directory is in the language of the letter (no translation: Russian).
    chosen = (
        find_position(user.position_code, await copy_in(session)) if user.position_code else None
    )
    return Staff(
        name=(user.full_name or "").strip(),
        position=display_position(user.position, chosen.names() if chosen else None, lang) or "",
        phone=(user.phone or "").strip(),
        email=(user.email or "").strip(),
    )


async def sign_letter(
    session: AsyncSession,
    settings: SettingsService,
    user_id: int,
    facts: LetterFacts,
    kind: Kind,
    lang: str,
    text: str,
    html: str | None,
    reference: str = "",
    manual: SigSet | None = None,
) -> tuple[str, str | None]:
    """The letter: body, signature, footer; HTML goes out in the section 8 shell, plain stays plain.

    `facts` choose the set of the signature, `manual` (the choice of the person) overrides the rule;
    `kind` is the footer. `reference` is the document number for the header: a letter to a lead has
    none, a letter with a document keeps the number of the document."""
    staff = await _staff(session, user_id, lang)
    if staff is None:
        return text, html
    sig_set = await choose_set(settings, facts, manual)
    cfg = await settings.get()
    blank = company_letterhead.blank_for(await company_letterhead.current(session), lang)
    cabinet = cfg.company.cabinet_url
    rows = cfg.mail_signature.rows_of(sig_set)
    return attach(
        text,
        html,
        sign_off(sig_set, kind, lang, staff, blank, cabinet, rows),
        blank,
        cabinet,
        reference,
    )


async def signature_of_executor(
    session: AsyncSession,
    settings: SettingsService,
    executor_id: int | None,
    lang: str,
    facts: LetterFacts,
) -> Signed:
    """The signature block only (no footer, no shell) of a letter that another system renders
    (a letter with a document from ERP): built from the data of the executor in CRM. No executor
    (or none known here): the company signs, without a name."""
    staff = (
        await _staff(session, executor_id, lang, active_only=True)
        if executor_id is not None
        else None
    )
    sig_set = await choose_set(settings, facts)
    cfg = await settings.get()
    blank = company_letterhead.blank_for(await company_letterhead.current(session), lang)
    return signature(
        sig_set,
        lang,
        staff or Staff(),
        blank,
        cfg.company.cabinet_url,
        cfg.mail_signature.rows_of(sig_set),
    )
