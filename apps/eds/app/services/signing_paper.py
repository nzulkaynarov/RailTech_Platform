"""Подписант бумажного оригинала (OBL-1): из кого выбирать и вправе ли выбранный.

Уполномоченные с учётной записью и без неё берутся из того же подбора, что и шаг «Подписать»
(`signing_resolve.resolve`);
выбор делает человек, не алгоритм. Без учётной записи человек подписывает вне системы, кликом — не может.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.signing import (
    OffSystemSigner,
    PaperSigner,
    PaperSignerCheck,
    PaperSignerOptions,
    SignerCandidate,
    SigningResolution,
)
from app.services import signing_resolve
from app.services.signing_resolve import resolve


def _account_signer(item: SignerCandidate) -> PaperSigner:
    return PaperSigner(
        crm_user_id=item.signer.crm_user_id,
        erp_person_id=None,
        full_name=item.signer.full_name,
        position=item.position,
        signs_off_system=False,
        authority=item.authority,
        basis_text=item.basis_text,
    )


def _off_system_signer(item: OffSystemSigner) -> PaperSigner:
    return PaperSigner(
        crm_user_id=None,
        erp_person_id=item.erp_person_id,
        full_name=item.full_name,
        position=item.position,
        signs_off_system=True,
        authority=item.authority,
        basis_text=item.basis_text,
    )


def paper_signers_of(result: SigningResolution) -> list[PaperSigner]:
    """Из кого выбирают подписанта бумажного оригинала: уполномоченные с учётной записью (по своему полномочию) и без
    неё; порядок — как в подборе, выбор делает человек, не алгоритм (OBL-1)."""
    own = [_account_signer(c) for c in result.candidates]
    return [*own, *(_off_system_signer(o) for o in result.off_system)]


async def paper_signers(
    session: AsyncSession,
    *,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    kind_label: str | None = None,
) -> PaperSignerOptions:
    result = await resolve(session, kind=kind, amount=amount, currency=currency, on_date=on_date, kind_label=kind_label)
    # nobody is stopped by a replacement any more (SIGN-DEPUTY-3): `blocked` of the contract stays empty
    return PaperSignerOptions(kind=kind, on_date=on_date, signers=paper_signers_of(result))


def paper_signer_check(
    result: SigningResolution, *, crm_user_id: int | None, erp_person_id: int | None
) -> PaperSignerCheck:
    """Вправе ли именно этот человек подписать оригинал: он среди `paper_signers_of`, иначе — причина отказа."""
    for item in paper_signers_of(result):
        if (crm_user_id is not None and item.crm_user_id == crm_user_id) or (
            erp_person_id is not None and item.erp_person_id == erp_person_id
        ):
            return PaperSignerCheck(allowed=True, signer=item, reason=None, message="Вправе подписать.")
    if crm_user_id is not None:
        check = signing_resolve.signer_check(result, crm_user_id)
        if check.candidate is not None:  # an absent holder signed on paper himself: the right is still his
            return PaperSignerCheck(
                allowed=True, signer=_account_signer(check.candidate), reason=None, message="Вправе подписать."
            )
        return PaperSignerCheck(allowed=False, signer=None, reason=check.reason, message=check.message)
    for refusal in result.off_system_rejected:
        if refusal.erp_person_id == erp_person_id:
            return PaperSignerCheck(allowed=False, signer=None, reason=refusal.reason, message=refusal.message)
    return PaperSignerCheck(
        allowed=False,
        signer=None,
        reason="no_authority",
        message="У человека нет полномочия на этот вид документа. Полномочия ведутся в Настройках → «Права подписи».",
    )


async def check_paper_signer(
    session: AsyncSession,
    *,
    crm_user_id: int | None,
    erp_person_id: int | None,
    kind: str,
    amount: Decimal | None,
    currency: str | None,
    on_date: date,
    kind_label: str | None = None,
) -> PaperSignerCheck:
    result = await resolve(session, kind=kind, amount=amount, currency=currency, on_date=on_date, kind_label=kind_label)
    return paper_signer_check(result, crm_user_id=crm_user_id, erp_person_id=erp_person_id)
