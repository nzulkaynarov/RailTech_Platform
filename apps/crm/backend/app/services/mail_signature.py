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

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import NotFoundError
from app.domain.mail_signature import Kind, Signed, Staff, attach, sign_off, signature
from app.domain.signature_sets import SETS, LetterFacts, SigSet, pick_set
from app.domain.staff_positions import display as display_position
from app.domain.staff_positions import find as find_position
from app.models.auth import User
from app.models.deals import Deal
from app.models.leads import Lead
from app.repositories import inbound_mail as inbound_repo
from app.repositories import mail_signature_choices as choices
from app.services import company_letterhead
from app.services.settings import SettingsService
from app.services.staff_positions import copy_in

__all__ = [
    "Kind",
    "choose_set",
    "lead_has_deal",
    "lead_letter_facts",
    "preview",
    "sign_letter",
    "signature_of_executor",
]


async def choose_set(
    session: AsyncSession,
    settings: SettingsService,
    facts: LetterFacts,
    to: Iterable[str | None],
    manual: SigSet | None = None,
) -> SigSet:
    """The one place where the set of a letter is decided: the person's choice on this letter, else
    the choice remembered for the recipients, else the rule."""
    rules = (await settings.get()).mail_signature.rule_map()
    return pick_set(facts, rules, manual or await choices.remembered(session, to))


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


async def lead_letter_facts(session: AsyncSession, lead: Lead) -> LetterFacts:
    """The facts of an answer to a lead: the same for the preview and for the letter."""
    return LetterFacts(
        is_lead=True,
        lead_has_deal=await lead_has_deal(session, lead),
        inbound_known=await known_counterparty(session, lead.email),
    )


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
    *,
    to: str | None,
) -> tuple[str, str | None]:
    """The letter: body, signature, footer; HTML goes out in the section 8 shell, plain stays plain.

    `facts` choose the set of the signature, `manual` (the choice of the person) overrides the rule;
    `kind` is the footer. `reference` is the document number for the header: a letter to a lead has
    none, a letter with a document keeps the number of the document."""
    staff = await _staff(session, user_id, lang)
    if staff is None:
        return text, html
    sig_set = await choose_set(session, settings, facts, [to], manual)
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
    to: Iterable[str],
) -> Signed:
    """The signature block only (no footer, no shell) of a letter that another system renders
    (a letter with a document from ERP): built from the data of the executor in CRM. No executor
    (or none known here): the company signs, without a name."""
    staff = (
        await _staff(session, executor_id, lang, active_only=True)
        if executor_id is not None
        else None
    )
    sig_set = await choose_set(session, settings, facts, to)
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


@dataclass(frozen=True, slots=True)
class SetPreview:
    signature_set: SigSet
    name: str
    #: the other lines of the block, as the plain part of the letter prints them
    lines: list[str]


@dataclass(frozen=True, slots=True)
class Preview:
    selected: SigSet
    by_rule: SigSet
    options: list[SetPreview]


async def preview(
    session: AsyncSession,
    settings: SettingsService,
    signer_id: int | None,
    facts: LetterFacts,
    lang: str,
    to: Iterable[str | None],
    *,
    active_only: bool = False,
) -> Preview:
    """What the letter will carry: every set built by the builder of the letter itself, the one the
    letter gets (`selected`) and the one the rule alone would give (`by_rule`)."""
    staff = (
        await _staff(session, signer_id, lang, active_only=active_only)
        if signer_id is not None
        else None
    ) or Staff()
    cfg = await settings.get()
    blank = company_letterhead.blank_for(await company_letterhead.current(session), lang)
    options = []
    for sig_set in SETS:
        rows = cfg.mail_signature.rows_of(sig_set)
        block = signature(sig_set, lang, staff, blank, cfg.company.cabinet_url, rows)
        name = staff.name.strip() if "name" in rows else ""
        lines = [line for line in block.text.split("\n") if line and line != "-- "]
        options.append(SetPreview(sig_set, name, lines[1:] if name else lines))
    return Preview(
        selected=await choose_set(session, settings, facts, to),
        by_rule=pick_set(facts, cfg.mail_signature.rule_map()),
        options=options,
    )


async def lead_preview(
    session: AsyncSession, settings: SettingsService, lead_id: int, user_id: int
) -> Preview:
    """The signature of an answer to a lead by the person who writes it."""
    lead = await session.get(Lead, lead_id)
    if lead is None:
        raise NotFoundError("lead not found")
    facts = await lead_letter_facts(session, lead)
    return await preview(session, settings, user_id, facts, lead.language, [lead.email])
