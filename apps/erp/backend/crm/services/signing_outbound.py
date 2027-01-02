"""Запрос подписи официального коммерческого документа в EDS (SIGN-4, FX-10, ADR-0024 п. 7).

ERP не подписывает документ сам. Из рабочего экрана уходит `erp.signing.requested`, EDS ставит шаг «Подписать» уполномоченному.
`CommercialSigningRequest` хранит отпечаток редакции: подпись изменённого документа ERP не применит (`eds_inbound`).
"""

from __future__ import annotations

import hashlib
import json
import logging
from decimal import Decimal
from typing import Any, Iterable, Literal, Optional

from django.db import transaction
from django.db.models import OuterRef, QuerySet, Subquery
from django.utils import timezone
from integration.bus import get_bus
from integration.models import CommercialSigningRequest, CrmUserMapping
from integration.services.event_builders import build_actor

from accounts.models import CustomUser
from core.currency import BASE_CURRENCY

from ..models import ActivityLog
from .documents.contract_sheet import freeze_sheet, frozen_facts

logger = logging.getLogger(__name__)

SIGNING_REQUESTED = "uz.railtech.erp.signing.requested.v1"
SIGNING_WITHDRAWN = "uz.railtech.erp.signing.withdrawn.v1"
Kind = Literal["quote", "contract", "invoice", "act"]


class SigningRequestError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, extra: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra or {}


def _amount(doc: Any) -> Decimal:
    raw = getattr(doc, "total_incl_vat", None)
    if raw is None:
        raw = getattr(doc, "total_amount", None)
    return Decimal(str(raw or 0))


def _currency(kind: str, doc: Any) -> str:
    if kind == "act":
        invoice = getattr(doc, "invoice", None) or doc.deal.invoices.exclude(currency=None).order_by("-id").first()
        return invoice.currency.code if invoice is not None and invoice.currency_id else BASE_CURRENCY
    if kind == "quote":
        return doc.quote_currency.code if doc.quote_currency_id else BASE_CURRENCY
    return doc.currency.code if doc.currency_id else BASE_CURRENCY


def closed_editions(requests: Iterable[CommercialSigningRequest]) -> set[str]:
    """Editions whose request is closed here and has no live one. EDS may hold a signature on such an edition, even one
    that arrives after the return to work, and then refuses it forever."""
    Status = CommercialSigningRequest.Status
    by_status: dict[str, set[str]] = {}
    for request in requests:
        by_status.setdefault(request.status, set()).add(request.fingerprint)
    live = by_status.get(Status.PENDING, set()) | by_status.get(Status.SIGNED, set())
    return by_status.get(Status.STALE, set()) - live


def fingerprint(kind: str, doc: Any, *, closed: Optional[set[str]] = None) -> str:
    """Отпечаток редакции: любое изменение документа после запроса меняет `updated_at`.

    У договора — по содержанию, не по `updated_at` (Х-1, ADR-0025): отправка клиенту, отклонение и «Доработать» меняют
    статус, но не редакцию; иначе визы и подпись, собранные до отправки, пропадали бы от самого маршрута.

    SIGN-AGAIN-1: a contract returned to work goes to EDS as a new edition even with the same text: EDS keeps its signed
    route and refuses that version forever. A changed text is a new edition by itself and its fingerprint stays plain.
    `closed` — `closed_editions`, when the caller has already read the requests.
    """
    if kind == "contract":
        body = json.dumps(
            [
                doc.frozen_template_body,
                doc.wording_selections,
                str(doc.valid_from or ""),
                str(doc.valid_until or ""),
                doc.notes,
                # a contract issued before the sheet was frozen has no snapshot and keeps its fingerprint
                *([doc.sheet_snapshot] if frozen_facts(doc.sheet_snapshot) else []),
            ],
            sort_keys=True,
            default=str,
        )
        content = hashlib.sha256(body.encode()).hexdigest()
        raw = f"{kind}|{doc.pk}|{doc.number}|{_amount(doc)}|{_currency(kind, doc)}|{content}"
        if closed is None:
            closed = closed_editions(CommercialSigningRequest.objects.filter(kind=kind, object_id=doc.pk))
        print_, times = hashlib.sha256(raw.encode()).hexdigest(), 0
        while print_ in closed:
            times += 1
            print_ = hashlib.sha256(f"{raw}|{times}".encode()).hexdigest()
        return print_
    raw = f"{kind}|{doc.pk}|{doc.number}|{_amount(doc)}|{_currency(kind, doc)}|{doc.updated_at.isoformat()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def edition_of(kind: str, doc: Any, print_: str) -> int:
    """Версия для EDS: у КП — своя, у остальных — от отпечатка (та же редакция — та же версия, другая — новая).

    The answer of a signing route carries it back: it tells which request the answer was asked for."""
    if kind == "quote" and getattr(doc, "version", None) is not None:
        return int(doc.version)
    return int(print_[:7], 16)


def _person(user: CustomUser, fallback_position: str) -> dict[str, Any]:
    mapping = CrmUserMapping.objects.filter(user=user).first()
    if mapping is None:
        raise SigningRequestError("NO_CRM_USER", "Сотрудник не сопоставлен с учётной записью CRM.")
    return {
        "crm_user_id": int(mapping.crm_user_id),
        "name": user.get_full_name() or user.email,
        "position": getattr(user, "position", "") or fallback_position,
    }


def _recorded_signer(kind: str, doc: Any) -> dict[str, Any]:
    """SIGN-DEPUTY-3: our signature is already recorded, so EDS must know by whom: that person puts no visa for another.
    A signer without an account is not sent: they put no visas at all."""
    if kind != "contract" or doc.manager_signed_at is None:
        return {}
    mapping = CrmUserMapping.objects.filter(user_id=doc.manager_signer_id).first() if doc.manager_signer_id else None
    if mapping is not None:
        person = doc.manager_signer
        name, crm_user_id = person.get_full_name() or person.email, mapping.crm_user_id
    else:  # SIGN-DEPUTY-4: ERP has no user for that account — the journal of the signature kept the registry's id
        entry = (
            ActivityLog.objects.filter(entity_type="contract", entity_id=doc.pk, event_code="contract.signed_by_us")
            .order_by("-id")
            .first()
        )
        params = (entry.event_params or {}) if entry else {}
        name, crm_user_id = doc.signatory_name, params.get("signer_crm_user_id")
        if not crm_user_id or params.get("signer_name") != name:
            return {}
    return {"recorded_signer": {"crm_user_id": int(crm_user_id), "name": name}}


#: Plan 0.7 (FR-30): statuses after which nobody signs the document — the signer would wait for nothing.
_CLOSED_STATUSES = {
    "contract": {"SIGNED", "CANCELLED", "REJECTED"},
    "act": {"SIGNED", "CANCELLED"},
    "invoice": {"CANCELLED"},
}


def _open_requests(kind: str, doc: Any) -> QuerySet[CommercialSigningRequest]:
    return CommercialSigningRequest.objects.filter(
        kind=kind, object_id=doc.pk, status=CommercialSigningRequest.Status.PENDING
    )


#: Journal events after which an earlier signing request asks about an edition that is closed.
_EDITION_CLOSED_EVENTS = ("contract.revised", "contract.remark_accepted")


def _returns(contract_id: Any) -> QuerySet:
    return ActivityLog.objects.filter(
        entity_type="contract", entity_id=contract_id, event_code__in=_EDITION_CLOSED_EVENTS
    )


def remark_open(contract: Any) -> bool:
    """The client's remark on the edition is not decided yet: the edition may change, so nothing is signed under it."""
    # `.all()`: lists prefetch the remarks, so the rule costs them no query per row
    return contract.status_code == "PENDING_CLIENT" and any(r.resolution == "" for r in contract.remarks.all())


def agreed_outside_the_text(contract: Any) -> bool:
    """The client's remark was accepted and no new edition was made since. Accepting it does not change the contract's
    text here, so our own file is not what was agreed."""
    if contract.status_code not in ("PENDING_MANAGER", "ISSUED_EXTERNAL"):
        return False
    accepted = max((r.resolved_at for r in contract.remarks.all() if r.resolution == "accepted"), default=None)
    if accepted is None:
        return False
    if hasattr(contract, "revised_at"):
        return contract.revised_at is None or contract.revised_at <= accepted
    revised = ActivityLog.objects.filter(
        entity_type="contract", entity_id=contract.pk, event_code="contract.revised", timestamp__gt=accepted
    )
    return not revised.exists()


def our_turn(contract: Any) -> Optional[str]:
    """The client has had their say and the next step is ours: `answer_remarks`, `new_edition` or `None`. The one rule
    for the list, the header of the project and «Tasks»."""
    if remark_open(contract):
        return "answer_remarks"
    return "new_edition" if agreed_outside_the_text(contract) else None


def with_returns(contracts: QuerySet) -> QuerySet:
    """For lists: each contract carries `returned_at`, `revised_at` and its remarks, so `returned_to_work` and
    `our_turn` ask nothing per contract."""
    latest = _returns(OuterRef("pk")).order_by("-timestamp").values("timestamp")[:1]
    revised = _returns(OuterRef("pk")).filter(event_code="contract.revised").order_by("-timestamp")
    return contracts.annotate(
        returned_at=Subquery(latest), revised_at=Subquery(revised.values("timestamp")[:1])
    ).prefetch_related("remarks")


def returned_to_work(request: CommercialSigningRequest, contract: Any = None) -> bool:
    """The contract went back to work, or took the client's edition, after this request: the edition it asks about is
    closed, so the request is not open any more.

    Both paths close the request themselves; contracts that did it before that rule may still hold it `pending`."""
    if request.kind != "contract":
        return False
    if hasattr(contract, "returned_at"):
        return contract.returned_at is not None and contract.returned_at > request.created_at
    return _returns(request.object_id).filter(timestamp__gt=request.created_at).exists()


def _lock_document(doc: Any) -> None:
    """Lock order of signing: the document first, then its requests. Every path that takes both follows it."""
    type(doc).objects.select_for_update().filter(pk=doc.pk).values_list("pk", flat=True).first()
    doc.refresh_from_db()  # the row may have changed while we waited for the lock


def _check_can_be_signed(
    kind: str, doc: Any, open_requests: QuerySet[CommercialSigningRequest]
) -> Optional[CommercialSigningRequest]:
    """The one rule of «На подпись», for the request and for the button. Returns the open request of an older edition of
    the document (the caller marks it stale), if there is one. The rule itself takes no lock: reading a card must not;
    the request passes a locking queryset from inside its transaction."""
    # У КП код проверки выдаётся при отправке (IQ-1) и подписью не является — признак подписи: подписант.
    if doc.signatory_name if kind == "quote" else doc.verification_code:
        raise SigningRequestError("ALREADY_SIGNED", "Документ уже подписан. Исправление — новый документ.")
    status = getattr(doc, "status_code", None)
    if status in _CLOSED_STATUSES.get(kind, set()):
        if status == "CANCELLED":
            raise SigningRequestError("DOCUMENT_CLOSED", "Документ отменён — подписывать нечего.")
        raise SigningRequestError("ALREADY_SIGNED", "Документ уже подписан. Исправление — новый документ.")
    if kind in ("invoice", "act") and doc.status_code == "DRAFT":
        raise SigningRequestError("NOT_ISSUED", "Документ ещё не выставлен: на подпись уходит только выставленный.")
    if not doc.number:
        raise SigningRequestError("NO_NUMBER", "У документа нет номера.")
    if kind == "contract" and remark_open(doc):
        raise SigningRequestError("CONTRACT_REMARK_OPEN", "Клиент прислал замечания: сначала решите по ним.")
    from .contract_templates import pending_words, terms_pending

    if kind == "contract" and terms_pending(doc):
        raise SigningRequestError("CONTRACT_DEVIATION_PENDING", pending_words(doc))
    if kind == "contract" and agreed_outside_the_text(doc):
        raise SigningRequestError(
            "AGREED_EDITION_OUTSIDE",
            "Принята редакция клиента, а в тексте договора её нет: внесите подписанный оригинал или сделайте новую редакцию.",
        )
    pending = open_requests.first()
    if pending is not None and pending.fingerprint == fingerprint(kind, doc) and not returned_to_work(pending):
        raise SigningRequestError("ALREADY_REQUESTED", "Документ уже на подписи.")
    if kind == "contract" and _signed_by_us_and_sent(doc):
        raise SigningRequestError("SIGNED_BY_US", "Наша подпись уже стоит: ждём подпись клиента.")
    return pending


def _signed_by_us_and_sent(contract: Any) -> bool:
    """CONTRACT-TURN-2: our signature stands and the contract has left the draft — the move is the client's, there is no
    second round to start. A draft signed by the company may still go: EDS learns who signed (`recorded_signer`)."""
    from .contract_flow import contract_sent_to_client, signed_by_us

    return signed_by_us(contract) and contract_sent_to_client(contract)


@transaction.atomic
def withdraw_open_requests(contract: Any, *, comment: str, reason: str) -> None:
    """THE way ERP takes back a signing request of its own accord: the request is closed and EDS is told to close the
    route of exactly this edition. Runs in the caller's transaction; no open request — no event."""
    open_now = list(_open_requests("contract", contract).select_for_update())
    for request in open_now:
        request.status, request.comment = CommercialSigningRequest.Status.STALE, comment
        request.save(update_fields=["status", "comment"])
        data = {
            "object": {
                "kind": request.kind,
                "object_id": int(request.object_id),
                "number": request.number,
                "version": edition_of(request.kind, contract, request.fingerprint),
            },
            "requested_at": request.created_at.isoformat(),
            "withdrawn_at": timezone.now().isoformat(),
            "reason": reason,
        }
        get_bus().publish(SIGNING_WITHDRAWN, data, subject=request.number)


def signing_refusal(kind: str, doc: Any) -> str:
    """Why «На подпись» would be refused now (the code of the 409), or an empty string — so no screen offers a button
    that answers with a refusal."""
    try:
        _check_can_be_signed(kind, doc, _open_requests(kind, doc))
    except SigningRequestError as error:
        return error.code
    return ""


@transaction.atomic
def request_commercial_signing(
    *, kind: Kind, doc: Any, user: CustomUser, requested_signer: Optional[CustomUser] = None
) -> CommercialSigningRequest:
    """Запрос подписи из рабочего экрана: строка запроса и событие в одной транзакции."""
    _lock_document(doc)
    pending = _check_can_be_signed(kind, doc, _open_requests(kind, doc).select_for_update())
    if kind == "contract" and doc.status_code == "DRAFT" and doc.manager_signed_at is None:
        freeze_sheet(doc)  # the signer is shown these facts, and the signed file prints them
    if pending is not None:
        pending.status = CommercialSigningRequest.Status.STALE
        pending.comment = "Документ изменён, отправлен на подпись заново."
        pending.save(update_fields=["status", "comment"])
    print_ = fingerprint(kind, doc)  # after the old request is closed: an unchanged contract goes out as a new edition

    requested_by = _person(user, "Сотрудник")
    data = {
        "object": {
            "kind": kind,
            "object_id": int(doc.pk),
            "number": str(doc.number),
            "version": edition_of(kind, doc, print_),
            "amount_tiyins": int(_amount(doc) * 100),
            "currency": _currency(kind, doc),
            "title": f"{kind.upper()} {doc.number}",
            "deal_id": int(doc.deal_id) if getattr(doc, "deal_id", None) else None,
            "erp_company_id": None,
        },
        "requested_by": requested_by,
        "requested_signer": _person(requested_signer, "Уполномоченное лицо") if requested_signer else None,
        **_recorded_signer(kind, doc),
        "actor": build_actor(user),
    }
    request = CommercialSigningRequest.objects.create(
        kind=kind, object_id=doc.pk, number=str(doc.number), fingerprint=print_, requested_by=user
    )
    get_bus().publish(SIGNING_REQUESTED, data, subject=str(doc.number))
    logger.info("Запрос подписи %s #%s", kind, doc.number)
    return request
