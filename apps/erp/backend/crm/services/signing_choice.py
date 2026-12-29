"""OBL-1b: кто подписывает документ, отправленный «На подпись» — называет отправитель, а не порядок в списке.

Держателей полномочия на вид документа и сумму знает реестр EDS. Здесь, до события `signing.requested`, ERP по его же
списку (`eds_signing.paper_signers`) решает, что делать:

* держателей несколько (считая тех, у кого нет учётной записи), подписант не назван — `SIGNER_CHOICE_REQUIRED` со списком (экран предлагает выбрать);
* держатель один — берётся сам, подписант в событие не пишется;
* держатель с учётной записью один нет, а вне системы есть — `SIGNING_OFF_SYSTEM`: кликом подписать некому, путь —
  «подписано вне системы + скан» (`record-original` у договора);
* подписать некому, потому что держатель замещён, а у заместителя нет права подписи — `SIGNER_ABSENT` с причиной,
  тем, кто это исправит, и что сделать (SIGN-DEPUTY-2): иначе отправка молча вернулась бы отказом EDS;
* назван подписант — он обязан быть в списке держателей с учётной записью, иначе `SIGNER_NOT_AUTHORIZED` с причиной.

Реестр недоступен — запрос уходит как раньше, решает EDS: тупика «реестр не ответил» нет.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Optional

from django.utils import timezone
from integration.models import CrmUserMapping
from integration.services import eds_signing

from accounts.models import CustomUser

from .signing_outbound import SigningRequestError, _amount, _currency

SIGNER_CHOICE_REQUIRED = "SIGNER_CHOICE_REQUIRED"
SIGNING_OFF_SYSTEM = "SIGNING_OFF_SYSTEM"
SIGNER_NOT_AUTHORIZED = "SIGNER_NOT_AUTHORIZED"
SIGNER_ABSENT = "SIGNER_ABSENT"
OFF_SYSTEM_WORDS = (
    "Подписать вправе только человек без учётной записи: подпись ставится вне системы. "
    "Внесите подписанный оригинал со сканом."
)


def _holders(kind: str, doc: Any, on_date: dt.date) -> Optional[list[dict]]:
    amount = _amount(doc)
    try:
        return eds_signing.paper_signers(
            kind, amount if amount else None, _currency(kind, doc) if amount else None, on_date
        )
    except eds_signing.EdsSigningUnavailable as error:
        eds_signing.log_unavailable(f"holders:{kind}", error)  # поведение прежнее: решает EDS; но причина не теряется
        return None


def _user_of(crm_user_id: int) -> Optional[CustomUser]:
    mapping = CrmUserMapping.objects.select_related("user").filter(crm_user_id=crm_user_id).first()
    return mapping.user if mapping else None


def choose_signer(kind: str, doc: Any, signer_crm_user_id: Optional[int]) -> Optional[CustomUser]:
    """Подписант для события или `None` (EDS возьмёт единственного держателя); отказ — `SigningRequestError`."""
    holders = _holders(kind, doc, timezone.localdate())
    if holders is None:
        return _named_without_registry(signer_crm_user_id)
    with_account = [h for h in holders if not h.get("signs_off_system")]
    if signer_crm_user_id is not None:
        if signer_crm_user_id not in {h["crm_user_id"] for h in with_account}:
            raise SigningRequestError(
                SIGNER_NOT_AUTHORIZED,
                "Этот человек не вправе подписать документ: выберите из списка уполномоченных.",
                extra={"signers": with_account},
            )
        user = _user_of(signer_crm_user_id)
        if user is None:
            raise SigningRequestError(SIGNER_NOT_AUTHORIZED, "У подписанта нет учётной записи в системе.")
        return user
    if len(holders) > 1:  # считаются и держатели вне системы: подписант может быть именно тем человеком
        raise SigningRequestError(
            SIGNER_CHOICE_REQUIRED,
            "Подписать вправе несколько человек: выберите подписанта.",
            extra={"signers": holders},
        )
    if not with_account and holders:
        raise SigningRequestError(SIGNING_OFF_SYSTEM, OFF_SYSTEM_WORDS, extra={"signers": holders})
    if not holders:
        _refuse_absent(kind, doc)
    return None


def _refuse_absent(kind: str, doc: Any) -> None:
    amount = _amount(doc)
    try:
        blocked = eds_signing.signing_blocks(
            kind, amount if amount else None, _currency(kind, doc) if amount else None, timezone.localdate()
        )
    except eds_signing.EdsSigningUnavailable as error:
        eds_signing.log_unavailable(f"blocks:{kind}", error)  # the request goes on, EDS decides
        return
    if blocked:
        raise SigningRequestError(SIGNER_ABSENT, blocked[0]["message"], extra={"block": blocked[0]})


def _named_without_registry(signer_crm_user_id: Optional[int]) -> Optional[CustomUser]:
    """Реестр не ответил: названного подписанта передаём как есть — EDS проверит сам. Без учётной записи — отказ."""
    if signer_crm_user_id is None:
        return None
    user = _user_of(signer_crm_user_id)
    if user is None:
        raise SigningRequestError(SIGNER_NOT_AUTHORIZED, "У подписанта нет учётной записи в системе.")
    return user
