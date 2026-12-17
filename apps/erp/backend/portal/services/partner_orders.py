"""Операции партнёра с заказами на поставку и запросами цен (K2-orders, ADR-0022; правила — FX-7).

Партнёр видит только свои заказы поставщику (`SupplierOrder`) и запросы цен (`PriceRequest`), без черновиков и внутренних
заметок. Все операции доступны сессии с модулем `my_products`.

* Подтвердить можно только заказ `sent` (как `TRANSITIONS`), дата обязательна.
* Срок `expected_date` у заказа, где он уже есть, партнёр не меняет: другая дата — запрос на перенос; решает сотрудник.
* Уведомление об отгрузке — только по `confirmed`, одна накладная на заказ — один раз.
* Ответ на запрос цен — один раз; цены ответа обновляют цену поставщика (`rfq_reply`), но не строку расчёта.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Optional

import pghistory
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from portal.exceptions import PortalConflict, PortalValidationError
from supply.models import (
    SOURCE_WORDS,
    GoodsReceipt,
    GoodsReceiptLine,
    OrderLogKind,
    OrderStatus,
    PriceRequest,
    PriceRequestLine,
    PriceRequestStatus,
    SupplierOrder,
    SupplierOrderLine,
    SupplierOrderLog,
    SupplierOrderShipmentNotice,
)
from supply.services.shipment_state import shipped_awaiting_receipt

from core import provenance

logger = logging.getLogger(__name__)

ORDER_STATUSES = set(OrderStatus.values)
PRICE_REQUEST_STATUSES = {"sent", "answered", "failed"}

#: События журнала, которые партнёр видит; остальное (создание, правки, просрочка) — внутренняя работа снабжения.
PARTNER_LOG_KINDS = (
    OrderLogKind.SENT,
    OrderLogKind.CONFIRMED,
    OrderLogKind.RECEIPT,
    OrderLogKind.RECEIVED,
    OrderLogKind.CANCELLED,
)

EVENT_CONFIRMED = "supplier_order.partner_confirmed"
EVENT_DATE_CHANGE = "supplier_order.partner_date_change"
EVENT_SHIPPED = "supplier_order.partner_shipped"
EVENT_RFQ_ANSWERED = "rfq.partner_answered"


def _visible_orders(company):
    """Заказы партнёра: черновик — наша внутренняя работа, поставщику он не отправлен."""
    return SupplierOrder.objects.filter(supplier=company).exclude(status=OrderStatus.DRAFT)


def _answered_by_staff(req) -> bool:
    """«Ответ получен» отметил сотрудник: его пометка — внутренняя, партнёру не показывается как его ответ (СЦ-10).

    Ответ из кабинета пишется без автора-пользователя (контакт партнёра — не `CustomUser`, `_custom_user_or_none`), автор
    есть только у отметки сотрудника (`supply.services.price_requests.mark_answered`) — в том числе у администратора без
    членства в своей компании."""
    return req.answered_by_id is not None


def _custom_user_or_none(user):
    User = get_user_model()
    return user if isinstance(user, User) else None


def _format_money(value: Any) -> str:
    if value is None:
        return "0.00"
    return f"{Decimal(str(value)):.2f}"


def _actor_part(user) -> str:
    actor_name = getattr(user, "name", str(user)) if user else ""
    return f" ({actor_name})" if actor_name else ""


def _supply_recipients(company, author) -> list:
    """Кому сообщить: автор заказа или запроса и ответственный по отношению; никого — все с правом `supply.manage`."""
    from parties.models import CompanyRelationship, RelationshipRole

    from accounts.constants import Permission
    from accounts.models import CustomUser
    from core.tenant import own_company_id

    relationship = (
        CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER)
        .select_related("responsible")
        .first()
    )
    people = {
        user.pk: user for user in (author, relationship.responsible if relationship else None) if user is not None
    }
    active = [user for user in people.values() if user.is_active and not user.is_service]
    if active:
        return active
    return list(
        CustomUser.objects.filter(
            is_active=True,
            is_service=False,
            memberships__company_id=own_company_id(),
            memberships__is_active=True,
            memberships__company_roles__permissions__contains=[Permission.SUPPLY_MANAGE.value],
        ).distinct()
    )


def _notify_supply(
    company,
    author,
    *,
    title: str,
    message: str,
    event_code: str,
    params: dict,
    deal=None,
) -> None:
    """Уведомление снабжению после фиксации действия: его сбой не отменяет действие партнёра."""
    from notifications.services import notify_platform_admins, notify_user

    try:
        recipients = _supply_recipients(company, author)
        if not recipients:
            notify_platform_admins(
                title=title,
                message=message,
                type_code="INFO",
                event_code=event_code,
                event_params=params,
            )
            return
        for user in recipients:
            notify_user(
                user=user,
                title=title,
                message=message,
                deal=deal,
                type_code="INFO",
                event_code=event_code,
                event_params=params,
            )
    except Exception:
        logger.exception("Не удалось уведомить снабжение о событии %s", event_code)


def _notify_date_change(order: SupplierOrder) -> None:
    current = order.expected_date.strftime("%d.%m.%Y") if order.expected_date else "не задан"
    wanted = order.partner_requested_date.strftime("%d.%m.%Y")
    _notify_supply(
        order.supplier,
        order.created_by,
        title=f"Партнёр просит перенести срок заказа {order.number}",
        message=f"«{order.supplier.name}»: срок {current}, просит {wanted}. Срок не изменён, решает снабжение.",
        event_code=EVENT_DATE_CHANGE,
        params={
            "number": order.number,
            "supplier": order.supplier.name,
            "requested_date": wanted,
        },
    )


def _record_date_change(order: SupplierOrder, user, requested_date: date, reason: str = "") -> None:
    order.partner_requested_date = requested_date
    order.partner_requested_at = timezone.now()
    order.partner_requested_reason = reason.strip()[:500]
    order.save(
        update_fields=[
            "partner_requested_date",
            "partner_requested_at",
            "partner_requested_reason",
            "updated_at",
        ]
    )
    SupplierOrderLog.objects.create(
        order=order,
        kind=OrderLogKind.EDITED,
        user=_custom_user_or_none(user),
        detail=(
            f"Запрос переноса срока{_actor_part(user)}: {requested_date:%d.%m.%Y}"
            + (f"; {order.partner_requested_reason}" if order.partner_requested_reason else "")
        )[:500],
    )


def _check_date_not_past(value: date) -> None:
    if value < timezone.localdate():
        raise PortalValidationError("VALIDATION_ERROR")


def list_partner_orders(
    company,
    status: Optional[str] = None,
    q: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    base_qs = _visible_orders(company)
    counts = {
        "all": base_qs.count(),
        "sent": base_qs.filter(status=OrderStatus.SENT).count(),
        "confirmed": base_qs.filter(status=OrderStatus.CONFIRMED).count(),
        "received": base_qs.filter(status=OrderStatus.RECEIVED).count(),
        "cancelled": base_qs.filter(status=OrderStatus.CANCELLED).count(),
    }

    qs = base_qs
    if status:
        qs = qs.filter(status=status)
    if q.strip():
        term = q.strip()
        qs = qs.filter(
            Q(number__icontains=term) | Q(lines__name__icontains=term) | Q(lines__article__icontains=term)
        ).distinct()

    qs = qs.order_by("-created_at", "-id")
    total = qs.count()
    start = (page - 1) * page_size
    orders = list(
        qs.select_related("currency").prefetch_related("lines", "shipment_notices", "receipts")[
            start : start + page_size
        ]
    )

    items = []
    for order in orders:
        lines = list(order.lines.all())
        total_amount = sum((line.unit_price or Decimal("0.00")) * line.quantity for line in lines)
        items.append(
            {
                "id": order.id,
                "number": order.number,
                "status": order.status,
                "shipped": shipped_awaiting_receipt(order),
                "expected_date": order.expected_date,
                "created_at": order.created_at,
                "sent_at": order.sent_at,
                "confirmed_at": order.confirmed_at,
                "received_at": order.received_at,
                "cancelled_at": order.cancelled_at,
                "lines_count": len(lines),
                "total_amount": _format_money(total_amount),
                "currency": order.currency.code if order.currency else None,
            }
        )

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "counts": counts,
    }


def _partner_receipts() -> Prefetch:
    return Prefetch(
        "receipts",
        queryset=GoodsReceipt.objects.order_by("-received_at", "-id").prefetch_related(
            Prefetch(
                "lines",
                queryset=GoodsReceiptLine.objects.order_by("id").select_related("order_line", "warehouse"),
            )
        ),
    )


def get_partner_order(company, order_id: int) -> Optional[dict]:
    order = (
        _visible_orders(company)
        .filter(pk=order_id)
        .select_related("currency")
        .prefetch_related(
            Prefetch("lines", queryset=SupplierOrderLine.objects.order_by("position", "id")),
            Prefetch(
                "log",
                queryset=SupplierOrderLog.objects.filter(kind__in=PARTNER_LOG_KINDS).order_by("created_at", "id"),
            ),
            Prefetch(
                "shipment_notices",
                queryset=SupplierOrderShipmentNotice.objects.order_by("created_at", "id"),
            ),
            _partner_receipts(),
        )
        .first()
    )
    if order is None:
        return None

    lines = []
    total_amount = Decimal("0.00")
    for line in order.lines.all():
        unit_p = line.unit_price or Decimal("0.00")
        tot_p = unit_p * line.quantity
        total_amount += tot_p
        lines.append(
            {
                "id": line.id,
                "position": line.position,
                "product_id": line.product_id,
                "name": line.name,
                "article": line.article or "",
                "unit": line.unit or "",
                "quantity": line.quantity,
                "received_quantity": line.received_quantity,
                "unit_price": _format_money(unit_p),
                "total_price": _format_money(tot_p),
            }
        )

    # Подробности журнала — внутренние (причина отмены, правки): партнёру только факт и время события.
    logs = [{"id": log.id, "kind": log.kind, "created_at": log.created_at} for log in order.log.all()]

    receipts = []
    for receipt in order.receipts.all():
        rlines = []
        for rline in receipt.lines.all():
            rlines.append(
                {
                    "id": rline.id,
                    "order_line_id": rline.order_line_id,
                    "name": rline.order_line.name if rline.order_line else "",
                    "article": (rline.order_line.article if rline.order_line else "") or "",
                    "quantity": rline.quantity,
                    "unit": (rline.order_line.unit if rline.order_line else "") or "",
                    "warehouse_name": rline.warehouse.name if rline.warehouse else "",
                    "conformity_doc_number": rline.conformity_doc_number or "",
                    "conformity_doc_valid_until": rline.conformity_doc_valid_until,
                }
            )
        receipts.append(
            {
                "id": receipt.id,
                "supplier_doc": receipt.supplier_doc or "",
                "received_at": receipt.received_at,
                "lines": rlines,
            }
        )

    date_change = None
    if order.partner_requested_date is not None:
        date_change = {
            "requested_date": order.partner_requested_date,
            "reason": order.partner_requested_reason or "",
            "requested_at": order.partner_requested_at,
        }

    return {
        "id": order.id,
        "number": order.number,
        "status": order.status,
        "shipped": shipped_awaiting_receipt(order),
        "expected_date": order.expected_date,
        "created_at": order.created_at,
        "sent_at": order.sent_at,
        "confirmed_at": order.confirmed_at,
        "received_at": order.received_at,
        "cancelled_at": order.cancelled_at,
        "note": order.partner_note,  # the comment for the partner; the internal order note stays with staff (СЦ-10)
        "total_amount": _format_money(total_amount),
        "currency": order.currency.code if order.currency else None,
        "date_change": date_change,
        "lines": lines,
        "logs": logs,
        "receipts": receipts,
        "shipment_notices": [
            {
                "id": notice.id,
                "supplier_doc": notice.supplier_doc,
                "carrier": notice.carrier,
                "tracking_number": notice.tracking_number,
                "note": notice.note,
                "created_at": notice.created_at,
            }
            for notice in order.shipment_notices.all()
        ],
    }


def _locked_order(company, order_id: int) -> Optional[SupplierOrder]:
    return (
        _visible_orders(company)
        .select_for_update(of=("self",))
        .select_related("supplier", "created_by")
        .filter(pk=order_id)
        .first()
    )


def confirm_partner_order(company, user, order_id: int, expected_date: date) -> Optional[dict]:
    """Подтвердить заказ `sent` с датой партнёра. Срок уже есть и дата другая — срок не меняется, это запрос на перенос."""
    _check_date_not_past(expected_date)
    with transaction.atomic():
        order = _locked_order(company, order_id)
        if order is None:
            return None
        if order.status == OrderStatus.CONFIRMED and order.expected_date == expected_date:
            return get_partner_order(company, order.pk)  # уже подтвердил сотрудник за партнёра (ПАРТНЁР-ЗА-2)
        if order.status != OrderStatus.SENT:
            raise PortalConflict("TRANSITION_NOT_ALLOWED")

        date_differs = order.expected_date is not None and order.expected_date != expected_date
        if order.expected_date is None:
            order.expected_date = expected_date
        order.status = OrderStatus.CONFIRMED
        order.confirmed_at = timezone.now()
        order.confirmed_by = _custom_user_or_none(user)
        order.confirm_source = "cabinet"
        order.save(
            update_fields=[
                "status",
                "confirmed_at",
                "confirmed_by",
                "confirm_source",
                "expected_date",
                "updated_at",
            ]
        )
        SupplierOrderLog.objects.create(
            order=order,
            kind=OrderLogKind.CONFIRMED,
            user=_custom_user_or_none(user),
            detail=f"Подтверждён поставщиком{_actor_part(user)}, дата поставщика: {expected_date:%d.%m.%Y}",
        )
        if date_differs:
            _record_date_change(order, user, expected_date)

    if date_differs:
        _notify_date_change(order)
    else:
        _notify_supply(
            company,
            order.created_by,
            title=f"Партнёр подтвердил заказ {order.number}",
            message=f"«{company.name}»: срок поставки {order.expected_date:%d.%m.%Y}.",
            event_code=EVENT_CONFIRMED,
            params={"number": order.number, "supplier": company.name},
        )
    return get_partner_order(company, order.pk)


def request_partner_date_change(company, user, order_id: int, requested_date: date, reason: str = "") -> Optional[dict]:
    """Запрос на перенос срока подтверждённого заказа. Срок и OTIF не меняются; решение — у снабжения (`update_order`)."""
    with transaction.atomic():
        order = _locked_order(company, order_id)
        if order is None:
            return None
        if order.status != OrderStatus.CONFIRMED:
            raise PortalConflict("ORDER_NOT_CONFIRMED")
        _check_date_not_past(requested_date)
        if requested_date == order.expected_date:
            raise PortalValidationError("VALIDATION_ERROR")
        already_requested = order.partner_requested_date == requested_date
        if not already_requested:
            _record_date_change(order, user, requested_date, reason)

    if not already_requested:
        _notify_date_change(order)
    return get_partner_order(company, order.pk)


def ship_partner_order(
    company,
    user,
    order_id: int,
    supplier_doc: str,
    carrier: str = "",
    tracking_number: str = "",
    note: str = "",
    *,
    source: str = "cabinet",
    source_person: str = "",
    occurred_on: Optional[date] = None,
    comment: str = "",
    shipped_on: Optional[date] = None,
) -> Optional[dict]:
    """Уведомление об отгрузке по подтверждённому заказу; партии — разными накладными, одна накладная — один раз.
    `source` не «cabinet» — отгрузку записал сотрудник за партнёра (ПАРТНЁР-ЗА-2): он автор записи, источник и автор
    остаются внутренними."""
    by_staff = source != "cabinet"
    supplier_doc = supplier_doc.strip()
    with transaction.atomic():
        order = _locked_order(company, order_id)
        if order is None:
            return None
        if order.status != OrderStatus.CONFIRMED:
            raise PortalConflict("ORDER_NOT_CONFIRMED")
        if order.shipment_notices.filter(supplier_doc__iexact=supplier_doc).exists():
            raise PortalConflict("SHIPMENT_NOTICE_DUPLICATE")

        SupplierOrderShipmentNotice.objects.create(
            order=order,
            supplier_doc=supplier_doc,
            carrier=carrier,
            tracking_number=tracking_number,
            note=note,
            contact=None if by_staff else (user if getattr(user, "company_id", None) else None),
            source=source,
            source_person=source_person,
            occurred_on=occurred_on,
            comment=comment,
            recorded_by=_custom_user_or_none(user) if by_staff else None,
            shipped_on=shipped_on,
        )
        detail_parts = [f"Накладная: {supplier_doc}"]
        if shipped_on:
            detail_parts.append(f"Отгружено: {shipped_on:%d.%m.%Y}")
        if by_staff:
            detail_parts.append(f"записал сотрудник, источник: {SOURCE_WORDS.get(source, source)}")
            # человек у партнёра, дата события и комментарий — внутренние: журнал заказа партнёру не отдаётся
            detail_parts.append(
                f"сообщил {source_person}, {occurred_on:%d.%m.%Y}" + (f": {comment}" if comment else "")
            )
        if carrier:
            detail_parts.append(f"Перевозчик: {carrier}")
        if tracking_number:
            detail_parts.append(f"Трек: {tracking_number}")
        if note:
            detail_parts.append(note)
        SupplierOrderLog.objects.create(
            order=order,
            kind=OrderLogKind.EDITED,
            user=_custom_user_or_none(user),
            detail=f"Уведомление об отгрузке{_actor_part(user)}: " + "; ".join(detail_parts),
        )
        order.save(update_fields=["updated_at"])

    _notify_supply(
        company,
        order.created_by,
        title=f"Партнёр отгрузил заказ {order.number}",
        message=f"«{company.name}»: накладная {supplier_doc}."
        + (f" Трек: {tracking_number}." if tracking_number else ""),
        event_code=EVENT_SHIPPED,
        params={
            "number": order.number,
            "supplier": company.name,
            "supplier_doc": supplier_doc,
        },
    )
    return get_partner_order(company, order.pk)


def list_partner_price_requests(
    company,
    status: Optional[str] = None,
    q: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    base_qs = PriceRequest.objects.filter(supplier=company)
    counts = {
        "all": base_qs.count(),
        "sent": base_qs.filter(answered_at__isnull=True, status=PriceRequestStatus.SENT).count(),
        "answered": base_qs.filter(answered_at__isnull=False).count(),
    }

    qs = base_qs
    if status == "answered":
        qs = qs.filter(answered_at__isnull=False)
    elif status == "sent":
        qs = qs.filter(answered_at__isnull=True, status=PriceRequestStatus.SENT)
    elif status == "failed":
        qs = qs.filter(answered_at__isnull=True, status=PriceRequestStatus.FAILED)

    if q.strip():
        term = q.strip()
        qs = qs.filter(Q(subject__icontains=term) | Q(note__icontains=term) | Q(lines__name__icontains=term)).distinct()

    qs = qs.order_by("-requested_at", "-id")
    total = qs.count()
    start = (page - 1) * page_size
    requests = list(qs.prefetch_related("lines")[start : start + page_size])

    items = [
        {
            "id": req.id,
            "requested_at": req.requested_at,
            "subject": req.subject,
            "status": "answered" if req.answered_at else req.status,
            "lines_count": len(req.lines.all()),
            "answered_at": req.answered_at,
        }
        for req in requests
    ]

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "counts": counts,
    }


def get_partner_price_request(company, request_id: int) -> Optional[dict]:
    req = (
        PriceRequest.objects.filter(supplier=company, pk=request_id)
        .select_related("answer_currency")
        .prefetch_related(Prefetch("lines", queryset=PriceRequestLine.objects.order_by("id")))
        .first()
    )
    if req is None:
        return None

    lines = [
        {
            "id": line.id,
            "name": line.name,
            "article": line.article or "",
            "quantity": line.quantity,
            "unit": line.unit or "",
            "answer_price": _format_money(line.answer_price) if line.answer_price is not None else None,
        }
        for line in req.lines.all()
    ]

    return {
        "id": req.id,
        "requested_at": req.requested_at,
        "subject": req.subject,
        "note": req.note or "",
        "status": "answered" if req.answered_at else req.status,
        "answered_at": req.answered_at,
        "answer_note": "" if _answered_by_staff(req) else (req.answer_note or ""),
        "answer_currency": req.answer_currency.code if req.answer_currency else None,
        "lines": lines,
    }


def _resolve_currency(code: Optional[str], prices: list[dict]):
    """Валюта цен ответа: без цен не нужна, с ценами обязательна и должна быть в справочнике."""
    from master_data.models import Currency

    if not any(row.get("unit_price") is not None and not row.get("no_offer") for row in prices):
        return None
    currency = Currency.objects.filter(code=code).first() if code else None
    if currency is None:
        raise PortalValidationError("VALIDATION_ERROR")
    return currency


def _update_supplier_price(
    company,
    user,
    product_id: int,
    price: Decimal,
    currency,
    valid_until,
    *,
    staff=None,
    source: Optional[dict] = None,
    answered_at=None,
    lead_days: Optional[int] = None,
    line=None,
) -> None:
    """Цена партнёра на товар строки (spec K2) — как при загрузке его прайса: истёкшая цена не подтверждается.

    `answered_at` — когда пришёл ответ, если цена цепляется позже (подпись «от <дня>» — день ответа, не сопоставления).
    `lead_days` — срок из ответа: ложится в срок «под заказ» предложения (его берёт строка расчёта и КП) так же, как цена и
    срок действия; ответ без срока прежний срок предложения не трогает.
    Ответ внёс сотрудник за партнёра (`staff`): контакт-автор подтверждения остаётся пустым, а в истории цены — кто и откуда.
    """
    from catalog.models import SupplierOffer

    today = timezone.localdate()
    defaults: dict[str, Any] = {
        "base_price": price,
        "currency": currency,
        "is_active": True,
        "source": SupplierOffer.Source.RFQ_REPLY,
    }
    if lead_days:
        defaults["order_lead_time_days"] = lead_days
    until = valid_until
    if until is not None:
        defaults["valid_until"] = until
    else:
        until = (
            SupplierOffer.objects.filter(product_id=product_id, supplier=company)
            .values_list("valid_until", flat=True)
            .first()
        )
    if until is None or until >= today:
        defaults["confirmed_at"] = answered_at or timezone.now()
        defaults["confirmed_by_contact"] = None if staff is not None else user
    context: dict[str, Any] = {
        "contact": getattr(user, "pk", None),
        "source": "rfq_reply",
    }
    if staff is not None and source:
        context = {
            "user": staff.pk,  # в истории цены «кто» — сотрудник, а не контакт партнёра
            "source": "rfq_reply",
            "on_behalf": True,
            "channel": source["channel"],
            "from": source["from_name"],
            "date": source["occurred_on"].isoformat(),
        }
    # ИМП-1в: начало цены — строка запроса, на которую пришёл ответ; сотрудник, внёсший ответ за партнёра, — автор.
    line_ref = {"type": "supply.pricerequestline"}
    if staff is not None:
        origin = provenance.Origin.manual(via="partner_answer_on_behalf", line_id=getattr(line, "pk", None))
        author = provenance.Author.employee(staff)
    else:
        origin = provenance.Origin.cabinet(getattr(line, "pk", None) or "unmatched", **line_ref)
        author = (
            provenance.Author.cabinet_user(user)
            if user is not None
            else provenance.Author.system("price_request.attach")
        )
    with pghistory.context(**context):
        provenance.upsert(
            SupplierOffer,
            lookup={"product_id": product_id, "supplier": company},
            defaults=defaults,
            origin=origin,
            author=author,
        )


_LINE_ANSWER_FIELDS = [
    "answer_price",
    "answer_lead_days",
    "answer_availability",
    "answer_analogue",
    "answer_no_offer",
]


def _apply_prices(
    company,
    user,
    req: PriceRequest,
    prices: list[dict],
    currency,
    valid_until,
    *,
    staff=None,
    source=None,
) -> int:
    """Записать ответ по строкам: строка должна быть строкой этого запроса; вернуть число позиций с ценой.

    Цена обновляет предложение поставщика и черновик заказа, только если это цена на запрошенный товар: цена на аналог
    остаётся в строке ответа (чужой товар не получает цену), «нет предложения» цены не оставляет."""
    if not prices:
        return 0
    ids = [row["id"] for row in prices]
    if len(ids) != len(set(ids)):
        raise PortalValidationError("VALIDATION_ERROR")
    lines = {line.pk: line for line in req.lines.select_related("quote_item", "order_line").filter(pk__in=ids)}
    if len(lines) != len(ids):
        raise PortalValidationError("VALIDATION_ERROR")
    priced_lines, priced_rows = [], []
    for row in prices:
        line = lines[row["id"]]
        no_offer = bool(row.get("no_offer"))
        price = row.get("unit_price")
        if no_offer and price is not None:
            raise PortalValidationError("VALIDATION_ERROR")
        analogue = (row.get("analogue") or "").strip()[:300]
        line.answer_price = price
        line.answer_lead_days = row.get("lead_days")  # ДК-5: срок по строке — из ответа по личной ссылке
        line.answer_availability = row.get("availability") or ""
        line.answer_analogue = analogue
        line.answer_no_offer = no_offer
        line.save(update_fields=_LINE_ANSWER_FIELDS)
        if price is None or analogue:
            continue
        product_id = line.product_id or (line.quote_item.product_id if line.quote_item_id else None)
        if product_id:
            _update_supplier_price(
                company,
                user,
                product_id,
                price,
                currency,
                valid_until,
                staff=staff,
                source=source,
                lead_days=row.get("lead_days"),
                line=line,
            )
            if not line.product_id:
                line.product_id = product_id  # цена уже учтена: позднее сопоставление её второй раз не берёт
                line.save(update_fields=["product"])
        priced_lines.append(line)
        priced_rows.append(row)
    _price_draft(req, priced_lines, priced_rows, currency)
    # ЦЕНА-ОТВЕТ: строка расчёта, на которую пришла цена, берёт её закупкой (если закупку не выбирал человек)
    item_ids = [line.quote_item_id for line in priced_lines if line.quote_item_id]
    if item_ids:
        from crm.services.calculation import apply_partner_answers

        apply_partner_answers(item_ids)
    return len(priced_lines)


def _price_draft(req: PriceRequest, lines, prices: list[dict], currency) -> int:
    """СЦ-10: ответ партнёра на запрос из черновика заказа вписывает цены в строки этого черновика. Заказ уже ушёл
    или отменён, или он в другой валюте — ответ остаётся только в запросе."""
    from supply.models import OrderLogKind, OrderStatus, SupplierOrder
    from supply.services import orders

    if not req.supplier_order_id:
        return 0
    order = SupplierOrder.objects.select_for_update().filter(pk=req.supplier_order_id, status=OrderStatus.DRAFT).first()
    if order is None or (order.currency_id and currency is not None and order.currency_id != currency.pk):
        return 0
    priced = 0
    for line, row in zip(lines, prices):
        target = line.order_line if line.order_line_id else None
        if target is None or target.order_id != order.pk:
            continue
        target.unit_price = row["unit_price"]
        target.save(update_fields=["unit_price"])
        priced += 1
    if priced:
        if order.currency_id is None and currency is not None:
            order.currency = currency
            order.save(update_fields=["currency", "updated_at"])
        orders._log(order, OrderLogKind.EDITED, None, f"Цены из ответа партнёра: {priced} поз.")
    return priced


@transaction.atomic
def record_price_answer(
    req: PriceRequest,
    company,
    user,
    answer_note: str,
    prices: list[dict],
    currency_code: Optional[str],
    valid_until: Optional[date],
    *,
    staff=None,
    source: Optional[dict] = None,
) -> int:
    """Единый ответ на запрос цен — и партнёра из кабинета, и сотрудника за партнёра. `req` уже заблокирован.

    Последствия одни: цены и сроки в строках, предложение поставщика (источник «ответ на запрос»), цены черновика заказа,
    отметка «отвечено». Сотрудник за партнёра (`staff` и `source`) отличается только записью, кто внёс и откуда пришёл ответ.
    """
    # Партнёр из кабинета отвечает только на доставленный запрос; сотрудник вносит ответ и при неотправленном письме
    # (партнёр мог ответить по телефону), статус письма при этом не меняется.
    if req.status != PriceRequestStatus.SENT and not (staff is not None and req.status == PriceRequestStatus.FAILED):
        raise PortalConflict("REQUEST_NOT_SENT")
    if req.answered_at is not None:
        raise PortalConflict("ALREADY_ANSWERED")
    if valid_until is not None and valid_until < timezone.localdate():
        raise PortalValidationError("VALIDATION_ERROR")
    currency = _resolve_currency(currency_code, prices)
    priced = _apply_prices(company, user, req, prices, currency, valid_until, staff=staff, source=source)
    req.answered_at = timezone.now()
    req.answered_by = None if staff is not None else _custom_user_or_none(user)
    req.answer_note = answer_note.strip()[:1000]
    req.answer_currency = currency
    req.answer_valid_until = valid_until
    fields = [
        "answered_at",
        "answered_by",
        "answer_note",
        "answer_currency",
        "answer_valid_until",
    ]
    if staff is not None:
        req.answered_on_behalf_by = staff
        req.answer_source = (source or {}).get("channel", "")
        req.answer_source_from = (source or {}).get("from_name", "")
        req.answer_source_date = (source or {}).get("occurred_on")
        fields += [
            "answered_on_behalf_by",
            "answer_source",
            "answer_source_from",
            "answer_source_date",
        ]
    req.save(update_fields=fields)
    return priced


def respond_partner_price_request(
    company,
    user,
    request_id: int,
    answer_note: str,
    prices: Optional[list[dict]] = None,
    currency_code: Optional[str] = None,
    valid_until: Optional[date] = None,
) -> Optional[dict]:
    """Ответ партнёра на запрос цен: один раз и только на доставленный запрос."""
    prices = prices or []
    with transaction.atomic():
        req = (
            PriceRequest.objects.select_for_update(of=("self",))
            .select_related("requested_by", "deal")
            .filter(supplier=company, pk=request_id)
            .first()
        )
        if req is None:
            return None
        priced = record_price_answer(req, company, user, answer_note, prices, currency_code, valid_until)

    _notify_supply(
        company,
        req.requested_by,
        title=f"Партнёр ответил на запрос цен: {req.subject}"[:255],
        message=f"«{company.name}»: {req.answer_note}"
        + (f" Цены по позициям: {priced}, цена поставщика обновлена." if priced else ""),
        event_code=EVENT_RFQ_ANSWERED,
        params={"supplier": company.name, "request_id": req.pk, "priced": priced},
        deal=req.deal,
    )
    return get_partner_price_request(company, req.pk)


def _rate(part: int, whole: int) -> Optional[float]:
    """Процент с одним знаком; нечего измерять — `None`: экран пишет «нет данных», а не 100 %."""
    return round(part / whole * 100, 1) if whole else None


def _delivered_in_full_on_time(order: SupplierOrder) -> bool:
    """Все строки приняты целиком приёмками не позже срока (день — по Ташкенту)."""
    delivered: dict[int, int] = {}
    for receipt in order.receipts.all():
        if timezone.localtime(receipt.received_at).date() > order.expected_date:
            continue
        for row in receipt.lines.all():
            delivered[row.order_line_id] = delivered.get(row.order_line_id, 0) + row.quantity
    lines = list(order.lines.all())
    return bool(lines) and all(delivered.get(line.id, 0) >= line.quantity for line in lines)


def _otif(orders: list[SupplierOrder]) -> tuple[Optional[float], int]:
    """OTIF (`docs/systems/erp/partner-scorecard.md`): принятые со сроком + подтверждённые с прошедшим сроком."""
    today = timezone.localdate()
    measured = [
        order
        for order in orders
        if order.expected_date is not None
        and (
            order.status == OrderStatus.RECEIVED
            or (order.status == OrderStatus.CONFIRMED and order.expected_date < today)
        )
    ]
    return _rate(sum(_delivered_in_full_on_time(order) for order in measured), len(measured)), len(measured)


def _rfq_scorecard(company) -> dict:
    """Ответы на запросы цен: недоставленный нами запрос (`failed`) партнёру не засчитывается."""
    delivered = list(
        PriceRequest.objects.filter(supplier=company)
        .exclude(status=PriceRequestStatus.FAILED, answered_at__isnull=True)
        .values_list("requested_at", "answered_at")
    )
    hours = [(answered - requested).total_seconds() / 3600 for requested, answered in delivered if answered]
    return {
        "rfq_response_rate": _rate(len(hours), len(delivered)),
        "rfq_avg_response_hours": round(sum(hours) / len(hours), 1) if hours else None,
        "total_rfqs_count": len(delivered),
    }


def _price_freshness(company) -> tuple[Optional[float], int]:
    from portal.services.partner_products import offers_attention

    from catalog.models import SupplierOffer

    active = SupplierOffer.objects.filter(supplier=company, is_active=True).count()
    if not active:
        return None, 0
    totals = offers_attention(company)
    return (
        _rate(
            max(0, active - (totals.get("expired") or 0) - (totals.get("stale") or 0)),
            active,
        ),
        active,
    )


def _settlement_line(order: SupplierOrder, currency: Optional[str]) -> dict:
    lines = list(order.lines.all())
    ordered = sum(
        ((line.unit_price or Decimal("0.00")) * line.quantity for line in lines),
        Decimal("0.00"),
    )
    received = sum(
        ((line.unit_price or Decimal("0.00")) * line.received_quantity for line in lines),
        Decimal("0.00"),
    )
    # «В пути» — только то, о чём партнёр сообщил как об отгруженном; просто неполученное в пути не считается.
    shipped = order.status == OrderStatus.CONFIRMED and bool(order.shipment_notices.all())
    in_transit = (
        sum(
            ((line.unit_price or Decimal("0.00")) * max(0, line.quantity - line.received_quantity) for line in lines),
            Decimal("0.00"),
        )
        if shipped
        else Decimal("0.00")
    )
    return {
        "order_id": order.id,
        "order_number": order.number,
        "order_date": order.created_at,
        "status": order.status,
        "currency": currency,
        "ordered_amount": ordered,
        "received_amount": received,
        "in_transit_amount": in_transit,
        "receipts_count": len(order.receipts.all()),
    }


def get_partner_finance_summary(company, page: int = 1, page_size: int = 20) -> dict:
    """Оборот по заказам и оценка партнёра. Счетов и оплат здесь нет, поэтому это не «баланс» и не взаиморасчёты."""
    all_orders = list(
        _visible_orders(company)
        .select_related("currency")
        .prefetch_related("lines", "receipts__lines", "shipment_notices")
        .order_by("-created_at", "-id")
    )

    settlements = []
    totals: dict[Optional[str], dict] = {}
    for order in all_orders:
        currency = order.currency.code if order.currency else None
        row = _settlement_line(order, currency)
        settlements.append(row)
        if order.status == OrderStatus.CANCELLED:
            continue
        entry = totals.setdefault(
            currency,
            {
                "currency": currency,
                "ordered_total": Decimal("0.00"),
                "received_total": Decimal("0.00"),
                "in_transit_total": Decimal("0.00"),
                "orders_count": 0,
            },
        )
        entry["ordered_total"] += row["ordered_amount"]
        entry["received_total"] += row["received_amount"]
        entry["in_transit_total"] += row["in_transit_amount"]
        entry["orders_count"] += 1

    balances = [
        {
            **entry,
            "ordered_total": _format_money(entry["ordered_total"]),
            "received_total": _format_money(entry["received_total"]),
            "in_transit_total": _format_money(entry["in_transit_total"]),
        }
        for entry in sorted(totals.values(), key=lambda item: item["currency"] or "")
    ]

    otif_rate, otif_orders_count = _otif(all_orders)
    price_freshness_rate, active_offers_count = _price_freshness(company)

    start = (page - 1) * page_size
    return {
        "balances": balances,
        "scorecard": {
            "otif_rate": otif_rate,
            "otif_orders_count": otif_orders_count,
            **_rfq_scorecard(company),
            "price_freshness_rate": price_freshness_rate,
            "active_offers_count": active_offers_count,
        },
        "settlements": [
            {
                **row,
                "ordered_amount": _format_money(row["ordered_amount"]),
                "received_amount": _format_money(row["received_amount"]),
                "in_transit_amount": _format_money(row["in_transit_amount"]),
            }
            for row in settlements[start : start + page_size]
        ],
        "settlements_total": len(settlements),
        "page": page,
        "page_size": page_size,
    }
