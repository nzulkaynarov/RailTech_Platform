"""OBL-1: «Внести подписанный оригинал» — договор подписан на бумаге обеими сторонами, а человек, подписавший от нас, может
не иметь учётной записи на Платформе (обязанность принадлежит человеку по уставу и должности, компания в переходе).

Что делает действие: скан с обеими подписями + подписант от нашей стороны, выбранный ИЗ РЕЕСТРА ПОЛНОМОЧИЙ EDS (на вид
«договор», сумму договора и дату подписания; человек с учётной записью или без неё) + дата подписания. Результат — «наша
подпись поставлена» (`manager_signed_at`, единый факт `contract_flow.signed_by_us`), договор «Подписан», дальше как всегда:
сделка → выиграна → счёт. Подписанта не подставляет ни алгоритм, ни тот, кто нажал: нажавший — «кто внёс» в журнале.

Визы не блокируют: если маршрут виз договора не собран, оригинал вносится, а карточка и журнал говорят «визы не собирались —
оригинал внесён» (предупреждение, не запрет). Путь отдельный от переходов `contract_flow.TRANSITIONS`, чтобы его можно было
выключить настройкой строгого режима (OBL-3, «только через Платформу»), не трогая остальные.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Optional, Tuple

from django.db import transaction
from django.utils import timezone

from accounts.models import CustomUser

from ..constants import ContractStatusCode as S
from ..models import ActivityLog, Contract
from . import contract_flow
from .documents.contract_sheet import save_issue
from .signing_outbound import remark_open

EVENT_CODE = "contract.original_recorded"
TITLE = "Внесён подписанный оригинал договора"
#: Откуда можно внести оригинал: проект, у клиента, согласован, выставлен — договор могли подписать на бумаге в любой момент.
SOURCES = frozenset({S.DRAFT, S.PENDING_CLIENT, S.PENDING_MANAGER, S.ISSUED_EXTERNAL})
PERMISSION = "contract.sign"
UNAVAILABLE_WORDS = "Реестр полномочий подписи сейчас недоступен. Повторите через минуту."
NOT_CONFIGURED_WORDS = "Реестр полномочий не подключён. Повтор не поможет — нужна настройка системы."


class Refusal(str):
    """Код отказа с причиной словами (`.reason`): сравнивается и сериализуется как обычная строка кода."""

    reason: str

    def __new__(cls, code: str, reason: str = "") -> "Refusal":
        item = super().__new__(cls, code)
        item.reason = reason
        return item


def _amount_currency(contract) -> tuple:
    from .signing_outbound import _amount, _currency

    amount = _amount(contract)
    return (amount if amount else None), (_currency("contract", contract) if amount else None)


def _signer_ids(signer: Optional[dict]) -> tuple:
    signer = signer or {}
    return signer.get("crm_user_id") or None, signer.get("erp_person_id") or None


def _registry_refusal(operation: str, error) -> Refusal:
    """Реестр не ответил: не настроен (повтор не поможет) или временно недоступен; причина — в журнале."""
    from integration.services import eds_signing

    eds_signing.log_unavailable(operation, error)
    if isinstance(error, eds_signing.EdsSigningNotConfigured):
        return Refusal("SIGNING_REGISTRY_NOT_CONFIGURED", NOT_CONFIGURED_WORDS)
    return Refusal("SIGNING_REGISTRY_UNAVAILABLE", UNAVAILABLE_WORDS)


def _edition_ref(contract) -> dict:
    """The contract and its current edition: EDS answers whether this person may sign exactly it (SIGN-DEPUTY-3)."""
    from .signing_outbound import edition_of, fingerprint

    return {"object_id": contract.pk, "version": edition_of("contract", contract, fingerprint("contract", contract))}


def registry_signer(contract, signer: Optional[dict], on_date: dt.date) -> Tuple[Optional[dict], Optional[Refusal]]:
    """Подписант из реестра EDS: `(человек из ответа EDS, None)` или `(None, отказ)`.

    Коды: `SIGNER_REQUIRED` (не выбран), `SIGNER_NOT_AUTHORIZED` (вне реестра, отозвано, истекло, сумма выше лимита, другая
    валюта — причина словами EDS в `.reason`), `SIGNING_REGISTRY_UNAVAILABLE` (EDS не ответил: это не «нет полномочия»), `SIGNING_REGISTRY_NOT_CONFIGURED` (токен
    ERP → EDS не задан).
    """
    from integration.services import eds_signing

    crm_user_id, erp_person_id = _signer_ids(signer)
    if (crm_user_id is None) == (erp_person_id is None):
        return None, Refusal(
            "SIGNER_REQUIRED",
            "Выберите, кто подписал от нашей стороны, — из реестра полномочий.",
        )
    amount, currency = _amount_currency(contract)
    try:
        verdict = eds_signing.check_paper_signer(
            "contract",
            amount,
            currency,
            on_date,
            crm_user_id=crm_user_id,
            erp_person_id=erp_person_id,
            document=_edition_ref(contract),
        )
    except eds_signing.EdsSigningUnavailable as error:
        return None, _registry_refusal("check", error)
    if verdict.get("reason") == "own_deputy_visa":
        return None, Refusal("SIGNER_OWN_DEPUTY_VISA", verdict.get("message") or "")
    if not verdict.get("allowed") or not verdict.get("signer"):
        return None, Refusal(
            "SIGNER_NOT_AUTHORIZED",
            verdict.get("message") or "У этого человека нет полномочия подписать.",
        )
    return verdict["signer"], None


def list_signers(contract, on_date: Optional[dt.date] = None) -> Tuple[Optional[list], Optional[Refusal]]:
    """Из кого выбирать подписанта этого договора на сумму договора: уполномоченные с учётной записью и без неё."""
    from integration.services import eds_signing

    amount, currency = _amount_currency(contract)
    try:
        return (
            eds_signing.paper_signers(
                "contract", amount, currency, on_date or timezone.localdate(), document=_edition_ref(contract)
            ),
            None,
        )
    except eds_signing.EdsSigningUnavailable as error:
        return None, _registry_refusal("list", error)


def stamp_signatory(contract, signer: dict) -> list:
    """Имя, должность и основание подписанта — как записаны в реестре и справочнике людей; пустое остаётся пустым
    (должность по умолчанию не подставляется). Возвращает имена обновлённых полей."""
    authority = signer.get("authority") or {}
    basis = authority.get("basis") or ""
    text = signer.get("basis_text") or ("на основании Устава" if basis == "charter" else "")
    contract.signatory_name = signer["full_name"]
    contract.signatory_position = signer.get("position") or ""
    contract.signatory_basis = basis
    contract.signatory_basis_text = text
    return [
        "signatory_name",
        "signatory_position",
        "signatory_basis",
        "signatory_basis_text",
    ]


def account_user(signer: dict) -> Optional[CustomUser]:
    """Пользователь ERP подписанта с учётной записью (`CrmUserMapping`); у человека без неё — `None`."""
    from integration.models import CrmUserMapping

    if not signer.get("crm_user_id"):
        return None
    mapping = CrmUserMapping.objects.select_related("user").filter(crm_user_id=signer["crm_user_id"]).first()
    return mapping.user if mapping else None


def visas_skipped(contract) -> bool:
    """Визы по маршруту договора не собраны (для договора по шаблону — только если шаблон их требует)."""
    from . import contract_templates as templates
    from .contract_visas import send_blocker

    if contract.template_id is not None and not templates.visas_required(contract):
        return False
    return send_blocker(contract) is not None


def actions_for(contract, user) -> list:
    """Что предлагает карточка: «Внести подписанный оригинал» — держателю права `contract.sign`, пока договор не подписан."""
    from . import contract_templates as templates

    if (
        contract.status_code in SOURCES
        and not remark_open(contract)
        and not templates.terms_pending(contract)
        and contract_flow.is_staff(user)
        and contract_flow.may(user, PERMISSION)
        and user is not None
    ):
        return ["record_original"]
    return []


def card(contract) -> Optional[dict]:
    """Что внесено на бумаге: подписант, дата, кто внёс и «визы не собирались»; `None` — оригинал не вносили."""
    if contract.status_code != S.SIGNED:
        return None
    log = (
        ActivityLog.objects.filter(entity_type="contract", entity_id=contract.id, event_code=EVENT_CODE)
        .select_related("user")
        .order_by("-id")
        .first()
    )
    if log is None:
        return None
    params = log.event_params or {}
    return {
        "signer_name": params.get("signer_name", ""),
        "signer_position": params.get("signer_position", ""),
        "signer_without_account": bool(params.get("signer_without_account")),
        "signed_on": params.get("signed_on"),
        "recorded_by": params.get("recorded_by", ""),
        "recorded_at": log.timestamp,
        "visas_skipped": bool(params.get("visas_skipped")),
    }


def _close_open_request(contract) -> None:
    """Подписанный на бумаге оригинал закрывает открытый запрос подписи: поздняя подпись в EDS уже ничего не применит."""
    from .signing_outbound import withdraw_open_requests

    withdraw_open_requests(
        contract,
        comment="Внесён подписанный на бумаге оригинал: подпись в системе не нужна.",
        reason="paper_original",
    )


def _local_noon(day: dt.date) -> dt.datetime:
    return timezone.make_aware(dt.datetime.combine(day, dt.time(12, 0)))


def check_date(signed_on: Any) -> Optional[str]:
    if not isinstance(signed_on, dt.date) or isinstance(signed_on, dt.datetime):
        return "SIGNED_ON_INVALID"
    if signed_on > timezone.localdate():
        return "SIGNED_ON_IN_FUTURE"
    return None


@transaction.atomic
def record_original(
    contract_id: int,
    actor: Optional[CustomUser],
    *,
    scan,
    signer: Optional[dict],
    signed_on: Any,
) -> Tuple[Optional[Contract], Optional[str]]:
    """Внести подписанный оригинал; `(договор, None)` или `(None, код)`.

    Коды: `CONTRACT_NOT_FOUND`, `MEMBER_REQUIRED_FOR_ACTION` (нет права `contract.sign`), `CONTRACT_TRANSITION_NOT_ALLOWED`
    (уже подписан, отклонён, отменён), `SCAN_REQUIRED`, `SCAN_INVALID`, `SIGNED_ON_INVALID`, `SIGNED_ON_IN_FUTURE`,
    `SIGNER_REQUIRED`, `SIGNER_NOT_AUTHORIZED` (с причиной), `SIGNER_OWN_DEPUTY_VISA` (ставил визу за замещаемого), `SIGNING_REGISTRY_UNAVAILABLE`.

    Наша подпись уже стоит (`signed_by_us`) — режим «скан клиента»: подписант и реестр не нужны, `manager_*` и
    `signatory_*` не трогаются.
    """
    contract = (
        Contract.objects.select_for_update(of=("self",))
        .select_related("deal__company", "status", "currency", "quote")
        .filter(pk=contract_id)
        .first()
    )
    if contract is None:
        return None, "CONTRACT_NOT_FOUND"
    from . import contract_templates as templates

    if not (contract_flow.is_staff(actor) and contract_flow.may(actor, PERMISSION)):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    before = contract_flow._status_code(contract) or ""
    if before not in SOURCES:
        return None, "CONTRACT_TRANSITION_NOT_ALLOWED"
    if remark_open(contract):
        return None, "CONTRACT_REMARK_OPEN"
    if templates.terms_pending(contract):
        return None, "CONTRACT_DEVIATION_PENDING"
    error = contract_flow._check_scan(scan)
    if error:
        return None, error
    error = check_date(signed_on)
    if error:
        return None, error
    # Наша подпись уже стоит (подписали в EDS, ждали клиента): вносится только скан клиента и дата — без выбора подписанта
    # и без обращения к реестру; наша подпись и подписант остаются как были (`manager_*`, `signatory_*`).
    client_scan = contract_flow.signed_by_us(contract)
    if client_scan:
        person = {
            "full_name": contract.signatory_name or "",
            "position": contract.signatory_position or "",
            # Our signer is an ERP user, not a CRM one: the journal keeps no CRM id for this mode.
            "crm_user_id": None,
        }
    else:
        person, refusal = registry_signer(contract, signer, signed_on)
        if refusal:
            return None, refusal

    from integration.services import document_events, events

    skipped = visas_skipped(contract)
    moment = _local_noon(signed_on)
    fields = ["status", "updated_at", "signed_file", "signed_at"]
    with document_events.watch_document_issue("contract", contract):
        contract.status = contract_flow._status_row(S.SIGNED)
        contract.signed_file = scan
        contract.signed_at = moment
        if not client_scan:
            contract.manager_signed_at = moment
            contract.manager_signer = account_user(person)
            fields += ["manager_signed_at", "manager_signer"]
            fields += stamp_signatory(contract, person)
        if contract.client_signed_at is None:
            contract.client_signed_at = moment
            fields.append("client_signed_at")
        save_issue(contract, fields)
    _close_open_request(contract)
    ActivityLog.objects.create(
        action=TITLE,
        detail=f"Договор {contract.number} / сделка #{contract.deal_id}",
        event_code=EVENT_CODE,
        event_params={
            "number": contract.number,
            "deal_id": contract.deal_id,
            "from": before,
            "to": S.SIGNED,
            "signer_name": person["full_name"],
            "signer_position": person.get("position") or "",
            "signer_without_account": not person.get("crm_user_id") and not client_scan,
            "signer_crm_user_id": person.get("crm_user_id"),
            "signer_person_id": person.get("erp_person_id"),
            "client_scan_only": client_scan,
            "signed_on": signed_on.isoformat(),
            "recorded_by": (actor.get_full_name() or actor.email) if actor else "",
            "visas_skipped": skipped,
        },
        user=actor,
        level="WARNING" if skipped else "INFO",
        entity_type="contract",
        entity_id=contract.id,
        deal=contract.deal,
        company_id=contract.deal.company_id,
    )
    contract_flow._publish(contract, actor)
    from .contract_term import apply_at_signing

    apply_at_signing(contract, signed_on=signed_on)
    events.publish_contract_signed(contract, by="both", actor=events.build_actor(actor) if actor else None)
    contract_flow._after_signed(contract)
    return contract, None
