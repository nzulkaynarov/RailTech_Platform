"""Отметки доставки клиенту из Платформы (L0-1 волны L0): «Отправлено клиенту / В пути» и «Доставлено».

До L0-1 статусы «В пути» и «Доставлено» ставил только старый фронт ERP (`POST crm/fulfillments/update-status/`), а клиент
принимает поставку в кабинете только из «Доставлено» (`delivery_lines.accept_delivery_line`). Здесь — проверка отметки и
допустимого перехода, дата, № накладной перевозчика и файл подтверждения; сама смена статуса, накладная, события шины и
уведомления — тот же сервис `crm.services.fulfillment.update_fulfillment_status`, что и раньше (логика не дублируется).
Отметка — на весь проект (исполнение сделки одно), строки поставки получают статус через `sync_delivery_lines`.

Эталоны: Odoo «Validate» доставки и Proof of Delivery (подпись/вложение), Business Central «Posted Sales Shipment» с
номером отправления перевозчика (Package Tracking No.), SAP S/4HANA «Proof of Delivery» — дата и подтверждение получателя.

Коды ошибок (`{"detail": CODE}`): `ROLE_NOT_PERMITTED` (403), `NOT_FOUND` (404), `FULFILLMENT_NOT_READY`,
`DELIVERY_TRANSITION_NOT_ALLOWED` и `GOODS_NOT_SHIPPED` (409), 400: `DELIVERY_ACTION_INVALID`, `DELIVERY_DATE_INVALID`,
`DELIVERY_DATE_IN_FUTURE`, `DELIVERY_DATE_BEFORE_SHIPPED`, `WAYBILL_TOO_LONG`, `PROOF_INVALID`, `CHANNEL_INVALID`.

Исполнение заводится при отметке, если его ещё нет (DELIVERY-STEP): договор, подписанный сотрудником на Платформе, и счёт,
выставленный вручную, не ведут сделку через `CLOSED_WON`, а сотрудник вправе провести всю сделку сам — отсутствие
отгрузки не должно быть тупиком. Условие — то же, что у любой отгрузки (`shipping_blocker`): договор сделки подписан и
счёт выставлен (черновик не считается).

Отметка не переписывает накладную перевозчика: № из окна записывается, только пока у исполнения его нет (SHIP-NEXT-2).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from crm.constants import FulfillmentStatusCode as F
from crm.constants import InvoiceStatusCode
from crm.services.quotes.on_behalf import CHANNEL_WORDS, CHANNELS

IN_TRANSIT = "in_transit"
DELIVERED = "delivered"
ACTIONS = (IN_TRANSIT, DELIVERED)
WAYBILL_MAX = 128

#: Товар уже ушёл к клиенту — факт исполнения главнее складского расчёта (SHIP-NEXT-1): проект, отгруженный или
#: доставленный до появления складского учёта, не зовут снова заказывать, резервировать и отгружать.
GONE_STATUSES = (F.SHIPPED, F.IN_TRANSIT, F.DELIVERED, F.ACCEPTED, F.DISPUTED)

#: Отметка → целевой статус исполнения и статусы, из которых она допустима. Решения клиента (`ACCEPTED`, `DISPUTED`)
#: и уже доставленное назад не переводятся: доставленное принимает или оспаривает клиент.
TRANSITIONS = {
    IN_TRANSIT: (F.IN_TRANSIT, (F.PENDING, F.SHIPPED)),
    DELIVERED: (F.DELIVERED, (F.PENDING, F.SHIPPED, F.IN_TRANSIT)),
}

HTTP_STATUS = {
    "ROLE_NOT_PERMITTED": 403,
    "NOT_FOUND": 404,
    "FULFILLMENT_NOT_READY": 409,
    "CONTRACT_NOT_SIGNED": 409,
    "INVOICE_NOT_ISSUED": 409,
    "DELIVERY_TRANSITION_NOT_ALLOWED": 409,
    "GOODS_NOT_SHIPPED": 409,
}


@dataclass(frozen=True)
class DeliveryMark:
    action: str
    on_date: str
    waybill: str = ""
    proof: Any = None
    #: Как стало известно об отправке или доставке (письмо, звонок, документ…): `OnBehalfChannel`; по желанию.
    channel: str = ""


class _Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def may_mark(user) -> bool:
    """Право отмечать доставку: `fulfillment.manage` в своей компании (администратор платформы — всегда)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    from accounts.services.permissions import member_has_permission
    from core.tenant import own_company_id

    company_id = own_company_id()
    return bool(company_id and member_has_permission(user, company_id, "fulfillment.manage"))


def _status_code(fulfillment) -> Optional[str]:
    return fulfillment.status.code if fulfillment.status_id else None


def goods_gone(fulfillment) -> bool:
    """Исполнение говорит, что товар уже ушёл к клиенту."""
    return fulfillment is not None and _status_code(fulfillment) in GONE_STATUSES


def shippers(deal_ids) -> dict:
    """Проект → учётная запись того, кто отгрузил его со склада последним (действующая); проекта без такой записи нет."""
    from inventory.models import Shipment

    rows = (
        Shipment.objects.filter(deal_id__in=list(deal_ids), shipped_by__is_active=True)
        .select_related("shipped_by")
        .order_by("deal_id", "-shipped_at", "-id")
        .distinct("deal_id")
    )
    return {row.deal_id: row.shipped_by for row in rows}


def goods_not_shipped(fulfillment) -> bool:
    """СЦ-9: товар с карточкой каталога ещё на складе — ручные отметки «В пути» и «Доставлено» не предлагаются и не
    принимаются (иначе акт выпускается по поставке, которой не было). Товар без карточки каталога ручной путь сохраняет.
    Исполнение, уже отмеченное «Отгружено» или дальше, складским расчётом не перепроверяется (`goods_gone`).
    """
    if goods_gone(fulfillment):
        return False
    from inventory.services.stock import catalog_goods_awaiting_shipment

    return catalog_goods_awaiting_shipment(fulfillment.deal)


#: Счёт выставлен: черновик и отменённый не считаются.
ISSUED_INVOICE_STATUSES = (InvoiceStatusCode.ISSUED, InvoiceStatusCode.PARTIAL, InvoiceStatusCode.PAID)


def invoiced(deal) -> bool:
    return any(invoice.status_code in ISSUED_INVOICE_STATUSES for invoice in deal.invoices.all())


def signed_contract(deal):
    from crm.constants import ContractStatusCode

    return deal.contracts.filter(status__code=ContractStatusCode.SIGNED).order_by("-created_at").first()


#: Почему товар ещё не может уйти со склада по проекту, и код отказа на каждую причину.
NO_CONTRACT, NO_INVOICE = "contract", "invoice"
BLOCKED_CODES = {NO_CONTRACT: "CONTRACT_NOT_SIGNED", NO_INVOICE: "INVOICE_NOT_ISSUED"}


def shipping_blocker(deal) -> Optional[str]:
    """Одно правило для всех входов (SHIP-NEXT-1): товар уходит клиенту, только когда договор сделки подписан (и не
    отменён) И счёт выставлен (не черновик). Решается в момент действия, есть ли исполнение — не важно. Факты о товаре,
    который уже ушёл («в пути», «доставлено», приёмка, претензия), этим правилом не держатся."""
    if signed_contract(deal) is None:
        return NO_CONTRACT
    if not invoiced(deal):
        return NO_INVOICE
    return None


def needs_contract(deal) -> bool:
    return shipping_blocker(deal) == NO_CONTRACT


def shipping_refusal(deal) -> Optional[dict]:
    """WAY-OUT: выход из отказа — причина (`reason`), кто снимает её (`who_can`) и проект, где это делают (заявка, ещё не
    ставшая проектом, ссылки не имеет); отгружать можно — `None`."""
    reason = shipping_blocker(deal)
    if reason is None:
        return None
    from crm.services.projects import PROJECT_STAGES, contract_signers, invoice_issuers

    people = contract_signers() if reason == NO_CONTRACT else invoice_issuers()
    project = deal.number if deal.stage_id and deal.stage.code in PROJECT_STAGES else None
    return {"reason": reason, "who_can": people, "project": project or None}


def awaiting_first_mark(deal) -> bool:
    """Исполнения у сделки ещё нет, а отгружать уже можно: первая отметка или отгрузка заведёт его (PENDING)."""
    return getattr(deal, "fulfillment", None) is None and shipping_blocker(deal) is None


def start_fulfillment(deal) -> None:
    """Завести исполнение (DELIVERY-STEP): первая отметка доставки или отгрузка со склада, после `awaiting_first_mark`."""
    from crm.services.fulfillment import ensure_fulfillment

    ensure_fulfillment(deal, contract=signed_contract(deal))


def virtual_card(deal, user) -> Optional[dict]:
    """Карточка исполнения до первой отметки: «Ожидает отгрузки» и доступные отметки; `None` — предлагать нечего."""
    from inventory.services.stock import catalog_goods_awaiting_shipment

    from crm.models import FulfillmentStatus

    if not awaiting_first_mark(deal) or not may_mark(user):
        return None
    waiting = catalog_goods_awaiting_shipment(deal)
    pending = FulfillmentStatus.objects.filter(code=F.PENDING).first()
    return {
        "status": F.PENDING,
        "status_name": pending.name if pending else None,
        "expected_delivery_date": None,
        "shipped_at": None,
        "delivered_at": None,
        "accepted_at": None,
        "tracking_number": "",
        "carrier": "",
        "actions": [] if waiting else list(ACTIONS),
        "goods_not_shipped": waiting,
        "proof_attachment_id": None,
        "proof_name": None,
    }


def available_actions(fulfillment, user) -> list[str]:
    """Отметки, доступные сотруднику сейчас: по статусу исполнения и праву (страница не угадывает)."""
    if fulfillment is None or not may_mark(user) or goods_not_shipped(fulfillment):
        return []
    if not goods_gone(fulfillment) and shipping_blocker(fulfillment.deal):
        return []
    code = _status_code(fulfillment)
    return [action for action in ACTIONS if code in TRANSITIONS[action][1]]


def _on_date(raw: str) -> datetime.date:
    try:
        value = datetime.date.fromisoformat((raw or "").strip())
    except ValueError:
        raise _Refused("DELIVERY_DATE_INVALID") from None
    if value > timezone.localdate():
        raise _Refused("DELIVERY_DATE_IN_FUTURE")
    return value


def _moment(day: datetime.date) -> datetime.datetime:
    """Дата отметки → момент: сегодня — сейчас, прошедший день — полдень по местному времени (дата не «уплывает»)."""
    if day == timezone.localdate():
        return timezone.now()
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(12, 0)))


def _proof(file_obj) -> None:
    if file_obj is None:
        return
    from core.validators import validate_document_upload

    if not getattr(file_obj, "size", 0):
        raise _Refused("PROOF_INVALID")
    try:
        validate_document_upload(file_obj)
    except ValidationError:
        raise _Refused("PROOF_INVALID") from None


def _validated(mark: DeliveryMark) -> Tuple[datetime.date, str]:
    if mark.action not in ACTIONS:
        raise _Refused("DELIVERY_ACTION_INVALID")
    day = _on_date(mark.on_date)
    waybill = (mark.waybill or "").strip()
    if len(waybill) > WAYBILL_MAX:
        raise _Refused("WAYBILL_TOO_LONG")
    if mark.channel and mark.channel not in CHANNELS:
        raise _Refused("CHANNEL_INVALID")
    _proof(mark.proof)
    return day, waybill


def _locked_fulfillment(deal_id: int):
    from sales.models import Deal, Fulfillment

    fulfillment = Fulfillment.objects.select_for_update(of=("self",)).select_related("status").filter(deal_id=deal_id)
    found = fulfillment.first()
    if found is not None:
        return found
    deal = Deal.objects.filter(pk=deal_id).first()
    if deal is None:
        raise _Refused("NOT_FOUND")
    # правило отгрузки спрашивает `_mark`; отказ там откатывает и это заведение
    start_fulfillment(deal)
    return fulfillment.get()


def _store_proof(fulfillment, actor, file_obj):
    from sourcing.models import Attachment

    return Attachment.objects.create(
        file=file_obj,
        original_filename=(getattr(file_obj, "name", "") or "delivery-proof")[:255],
        deal_id=fulfillment.deal_id,
        uploaded_by=actor,
    )


def _journal(fulfillment, actor, mark: DeliveryMark, day: datetime.date, waybill: str, proof) -> None:
    """Запись в журнал проекта (`project.delivery_*` — видна в истории карточки проекта)."""
    from sales.models import ActivityLog

    deal = fulfillment.deal
    words = {IN_TRANSIT: "Отправлено клиенту, в пути", DELIVERED: "Доставлено клиенту"}
    detail = f"{words[mark.action]}: {day.strftime('%d.%m.%Y')}"
    if waybill:
        detail += f", накладная перевозчика {waybill}"
    if mark.channel:
        detail += f", источник: {CHANNEL_WORDS[mark.channel]}"
    ActivityLog.objects.create(
        action=words[mark.action],
        detail=detail,
        user=actor if getattr(actor, "pk", None) else None,
        level="INFO",
        entity_type="deal",
        entity_id=deal.pk,
        deal=deal,
        company_id=deal.company_id,
        event_code=f"project.delivery_{mark.action}",
        event_params={
            "deal_id": deal.pk,
            "on_date": day.isoformat(),
            "waybill": waybill,
            "channel": mark.channel,
            "proof_attachment_id": proof.pk if proof else None,
            "proof_name": proof.original_filename if proof else "",
        },
    )


@transaction.atomic
def _mark(deal_id: int, actor, mark: DeliveryMark):
    from sales.services.delivery_lines import sync_delivery_lines

    from crm.services.fulfillment import update_fulfillment_status

    day, waybill = _validated(mark)
    fulfillment = _locked_fulfillment(deal_id)
    # Уже записанную накладную (свою или отгрузки со склада) отметка не переписывает
    if fulfillment.tracking_number:
        waybill = ""
    target, allowed_from = TRANSITIONS[mark.action]
    if _status_code(fulfillment) not in allowed_from:
        raise _Refused("DELIVERY_TRANSITION_NOT_ALLOWED")
    if not goods_gone(fulfillment) and (reason := shipping_blocker(fulfillment.deal)):
        raise _Refused(BLOCKED_CODES[reason])
    if goods_not_shipped(fulfillment):
        raise _Refused("GOODS_NOT_SHIPPED")
    shipped = fulfillment.shipped_at
    if mark.action == DELIVERED and shipped and day < timezone.localtime(shipped).date():
        raise _Refused("DELIVERY_DATE_BEFORE_SHIPPED")
    extra: dict[str, Any] = {"shipped_at": _moment(day)}
    if mark.action == DELIVERED:
        extra["delivered_at"] = _moment(day)
    if waybill:
        extra["tracking_number"] = waybill
    updated, error = update_fulfillment_status(deal_id, actor, target, **extra)
    if error:
        raise _Refused(error)
    proof = _store_proof(updated, actor, mark.proof) if mark.proof is not None else None
    if proof is not None:
        updated.delivery_proof = proof
        updated.save(update_fields=["delivery_proof", "updated_at"])
    _journal(updated, actor, mark, day, waybill, proof)
    sync_delivery_lines([updated])
    return updated


def mark_delivery(deal_id: int, actor, mark: DeliveryMark) -> Tuple[Optional[Any], Optional[str]]:
    """Отметить «В пути» или «Доставлено» по проекту; `(исполнение, None)` или `(None, код)`. Отказ — всё откатывается."""
    if not may_mark(actor):
        return None, "ROLE_NOT_PERMITTED"
    try:
        return _mark(deal_id, actor, mark), None
    except _Refused as refused:
        return None, refused.code
