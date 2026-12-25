"""Чтение склада для экрана «Склад» (D2-2): остатки с резервами и ожидаемым приходом, карточка товара, резервы, отгрузки.

Только чтение; правила и операции — `inventory.services.stock`, заказы поставщикам — `supply.services.orders`. Приход по
заказам считается по строкам отправленных и подтверждённых заказов (`quantity − received_quantity`), черновик приход не
обещает.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from django.db.models import F, Q
from inventory.access import can_manage_fulfillment, can_manage_supply, person_name, require_staff
from inventory.models import Reservation, Shipment, StockBalance, StockMovement
from inventory.services import stock, trace
from parties import test_companies

from catalog.item_ref import item_ref, main_photos
from catalog.models import Product
from catalog.scope import scope_products
from core.person_ref import person_ref

MAX_ROWS = 300
MAX_MOVEMENTS = 30


def rights(user) -> dict:
    return {"manage": can_manage_supply(user), "ship": can_manage_fulfillment(user)}


def _deal_ref(deal) -> Optional[dict]:
    if deal is None:
        return None
    return {
        "id": deal.pk,
        "number": deal.number or None,
        "client_name": deal.company.name if deal.company_id else None,
        "stage_code": deal.stage.code if deal.stage_id else None,
    }


def _incoming(product_ids: Iterable[int]) -> dict[int, dict]:
    """Ожидаемый приход по товарам: сколько ещё не принято по отправленным и подтверждённым заказам и ближайшая дата."""
    from supply.models import OrderStatus, SupplierOrderLine

    ids = [pid for pid in set(product_ids) if pid]
    found: dict[int, dict] = {}
    if not ids:
        return found
    lines = SupplierOrderLine.objects.filter(
        product_id__in=ids, order__status__in=(OrderStatus.SENT, OrderStatus.CONFIRMED)
    ).select_related("order")
    for line in lines:
        left = line.quantity - line.received_quantity
        if left <= 0:
            continue
        info = found.setdefault(line.product_id, {"quantity": 0, "next_expected": None})
        info["quantity"] += left
        date = line.order.expected_date
        if date is not None and (info["next_expected"] is None or date < info["next_expected"]):
            info["next_expected"] = date
    return found


def _unit(product: Product) -> str:
    return product.uom.name if product.uom_id else ""


def _row(
    product: Product, state: stock.Availability, incoming: Optional[dict], photos: Optional[dict[int, int]] = None
) -> dict:
    return {
        "product_id": product.pk,
        "item": item_ref(product, photos),
        "name": product.name,
        "article": product.manufacturer_part_number or product.sku or "",
        "unit": _unit(product),
        "on_hand": state.on_hand,
        "reserved": state.reserved,
        "free": state.free,
        "incoming": incoming["quantity"] if incoming else 0,
        "next_expected": incoming["next_expected"].isoformat() if incoming and incoming["next_expected"] else None,
        "cells": [{"cell": cell or None, "on_hand": quantity} for cell, quantity in state.cells if quantity > 0],
    }


def balances(user, *, q: str = "", only: str = "") -> dict:
    """Остатки и резервы по номенклатуре. Попадают товары с остатком, резервом или ожидаемым приходом (и найденные по
    запросу). `only=reserved` — только с резервом; `only=incoming` — только с ожидаемым приходом."""
    require_staff(user)
    from supply.models import OrderStatus, SupplierOrderLine

    live = set(stock.active_reservations().values_list("product_id", flat=True))
    stocked = set(StockBalance.objects.filter(on_hand__gt=0).values_list("product_id", flat=True))
    coming = set(
        SupplierOrderLine.objects.filter(order__status__in=(OrderStatus.SENT, OrderStatus.CONFIRMED))
        .filter(received_quantity__lt=F("quantity"))
        .values_list("product_id", flat=True)
    )
    coming.discard(None)
    if only == "reserved":
        ids = live
    elif only == "incoming":
        ids = coming
    else:
        ids = live | stocked | coming
    products = scope_products(
        Product.objects.select_related("uom", "domain_type").exclude(domain_type__code="SERVICES"), user
    )
    if q:
        # Поиск идёт по всей номенклатуре: товар без остатка находится, чтобы его можно было оприходовать.
        for word in [w for w in q.split() if w][:6]:
            products = products.filter(
                Q(name__icontains=word)
                | Q(sku__icontains=word)
                | Q(previous_sku__icontains=word)
                | Q(manufacturer_part_number__icontains=word)
            )
        if only:
            products = products.filter(pk__in=ids)
    else:
        products = products.filter(pk__in=ids)
    products = list(products.order_by("name")[:MAX_ROWS])
    pids = [p.pk for p in products]
    states = stock.availability(pids)
    coming_info = _incoming(pids)
    photos = main_photos(pids)
    return {
        "results": [_row(p, states[p.pk], coming_info.get(p.pk), photos) for p in products],
        "rights": rights(user),
    }


def present_reservation(r: Reservation, units: Optional[list] = None, photos: Optional[dict[int, int]] = None) -> dict:
    """Резерв; `units` — свободные серийные или партии товара (для выбора при отгрузке S/L, ADR-0021)."""
    return {
        "id": r.pk,
        "product_id": r.product_id,
        "product_name": r.product.name,
        "item": item_ref(r.product, photos),
        "deal": _deal_ref(r.deal),
        "quote_item_id": r.quote_item_id,
        "quantity": r.quantity,
        "shipped_quantity": r.shipped_quantity,
        "remaining": r.remaining,
        "status": r.status,
        "created_at": r.created_at.isoformat(),
        "created_by_name": person_name(r.created_by) if r.created_by_id else None,
        "created_by": person_ref(r.created_by) if r.created_by_id else None,
        "tracking": trace.tracking_of(r.product),
        "units": [trace.present_unit_short(u) for u in units or []],
    }


def reservations(
    user, *, deal_id: Optional[int] = None, product_id: Optional[int] = None, status: str = "active"
) -> list[dict]:
    require_staff(user)
    qs = Reservation.objects.select_related("product", "deal__company", "deal__stage", "created_by__crm_user_mapping")
    if status == "active":
        qs = stock.active_reservations().select_related(
            "product", "deal__company", "deal__stage", "created_by__crm_user_mapping"
        )
    elif status:
        qs = qs.filter(status=status)
    if deal_id:
        qs = qs.filter(deal_id=deal_id)
    else:
        qs = test_companies.hide(qs, "deal__company")  # ТЕСТ-1: общий список без резервов тестовых компаний
    if product_id:
        qs = qs.filter(product_id=product_id)
    rows = list(qs.select_related("product__category").order_by("deal_id", "id")[:MAX_ROWS])
    free = trace.free_units({r.product_id for r in rows if trace.tracking_of(r.product) != "none"})
    photos = main_photos(r.product_id for r in rows)
    return [present_reservation(r, free.get(r.product_id), photos) for r in rows]


def ship_receives(deal_id: int) -> Optional[dict]:
    """«Клиенту уйдёт …» над «Отгрузить» (OUT-C2): сообщение уходит, когда отгрузкой уйдёт весь товар и исполнение станет
    «Отгружено». Иначе — `None`: исполнения нет, товар уже ушёл или в расчёте нет товаров."""
    from portal.services import auto_messages
    from sales.models import Fulfillment

    from crm.constants import FulfillmentStatusCode

    fulfillment = Fulfillment.objects.select_related("status", "deal__company", "deal__contact").filter(deal_id=deal_id)
    found = fulfillment.first()
    status = found.status.code if found is not None and found.status_id else None
    if status != FulfillmentStatusCode.PENDING or not stock.has_goods_lines(found.deal):
        return None
    return auto_messages.describe_ship_from_stock(found.deal)


def ship_blocked(deal_id: int) -> Optional[dict]:
    """Отгружать рано — договор не подписан или счёт не выставлен: причина, кто это делает и проект; иначе `None`."""
    from sales.models import Deal
    from sales.services import delivery_progress

    deal = Deal.objects.select_related("stage").filter(pk=deal_id).first()
    return delivery_progress.shipping_refusal(deal) if deal is not None else None


def product_detail(user, product_id: int) -> dict:
    from supply.models import OrderStatus, SupplierOrderLine

    require_staff(user)
    product = scope_products(Product.objects.select_related("uom"), user).filter(pk=product_id).first()
    if product is None:
        raise stock.StockError("PRODUCT_NOT_FOUND", 404)
    state = stock.availability([product.pk])[product.pk]
    incoming = _incoming([product.pk]).get(product.pk)
    lines = (
        SupplierOrderLine.objects.filter(product=product, order__status__in=(OrderStatus.SENT, OrderStatus.CONFIRMED))
        .filter(received_quantity__lt=F("quantity"))
        .select_related("order__supplier")
        .order_by("order__expected_date", "id")
    )
    movements = StockMovement.objects.filter(product=product).select_related("created_by__crm_user_mapping")[
        :MAX_MOVEMENTS
    ]
    return {
        **_row(product, state, incoming),
        "reservations": reservations(user, product_id=product.pk),
        "incoming_orders": [
            {
                "order_id": line.order_id,
                "number": line.order.number,
                "status": line.order.status,
                "supplier_name": line.order.supplier.name,
                "expected_date": line.order.expected_date.isoformat() if line.order.expected_date else None,
                "quantity_left": line.quantity - line.received_quantity,
            }
            for line in lines
        ],
        "movements": [
            {
                "kind": m.kind,
                "quantity": m.quantity,
                "cell": m.cell or None,
                "at": m.created_at.isoformat(),
                "by_name": person_name(m.created_by) if m.created_by_id else None,
                "by": person_ref(m.created_by) if m.created_by_id else None,
                "note": m.note or None,
            }
            for m in movements
        ],
        "rights": rights(user),
    }


def present_shipment(shipment: Shipment, photos: Optional[dict[int, int]] = None) -> dict:
    if photos is None:
        photos = main_photos(line.product_id for line in shipment.lines.all())
    return {
        "id": shipment.pk,
        "number": shipment.number,
        "deal": _deal_ref(shipment.deal),
        "tracking": shipment.tracking or None,
        "carrier": shipment.carrier or None,
        "note": shipment.note or None,
        "shipped_at": shipment.shipped_at.isoformat(),
        "shipped_by_name": person_name(shipment.shipped_by) if shipment.shipped_by_id else None,
        "shipped_by": person_ref(shipment.shipped_by) if shipment.shipped_by_id else None,
        "lines": [
            {
                "product_id": line.product_id,
                "item": item_ref(line.product, photos),
                "name": line.product.name,
                "quantity": line.quantity,
                "cell": line.cell or None,
                "units": [{"number": a.unit.number, "quantity": a.quantity} for a in line.trace_allocations.all()],
            }
            for line in shipment.lines.all()
        ],
    }


def shipments(user, *, deal_id: Optional[int] = None) -> dict:
    require_staff(user)
    qs = Shipment.objects.select_related(
        "deal__company", "deal__stage", "shipped_by__crm_user_mapping"
    ).prefetch_related("lines__product", "lines__trace_allocations__unit")
    if deal_id:
        qs = qs.filter(deal_id=deal_id)
    else:
        qs = test_companies.hide(qs, "deal__company")
    rows = list(qs[:MAX_ROWS])
    photos = main_photos(line.product_id for s in rows for line in s.lines.all())
    return {"results": [present_shipment(s, photos) for s in rows], "rights": rights(user)}


def present_receipt_line(rl, photos: Optional[dict[int, int]] = None) -> dict:
    """Строка приёмки: количество, ячейка, принятые серийные или партия и документ соответствия (ADR-0021)."""
    product = rl.order_line.product
    return {
        "name": rl.order_line.name,
        "item": item_ref(product, photos) if product is not None else None,
        "quantity": rl.quantity,
        "unit": rl.order_line.unit,
        "cell": rl.cell or None,
        "units": [u.number for u in rl.trace_units.all()],
        "expiry_date": next((u.expiry_date for u in rl.trace_units.all() if u.expiry_date), None),
        "doc_number": rl.conformity_doc_number or None,
        "doc_valid_until": rl.conformity_doc_valid_until,
    }


def pending_receipts(user) -> dict:
    """«Приёмка»: строки подтверждённых заказов, которые ещё ждут товара, и последние приёмки."""
    from supply.models import GoodsReceipt, OrderStatus, SupplierOrderLine
    from supply.services.orders import is_overdue

    require_staff(user)
    pending_lines = SupplierOrderLine.objects.filter(
        order__status=OrderStatus.CONFIRMED, received_quantity__lt=F("quantity")
    )
    lines = (
        test_companies.hide(test_companies.hide(pending_lines, "order__supplier"), "deal__company")
        .select_related("order__supplier", "deal__company", "deal__stage", "product__category")
        .order_by("order__expected_date", "order_id", "position")[:MAX_ROWS]
    )
    receipts = test_companies.hide(GoodsReceipt.objects.all(), "order__supplier")
    receipts = receipts.select_related("order__supplier", "received_by").prefetch_related(
        "lines__order_line__product", "lines__trace_units"
    )[:50]
    lines = list(lines)
    receipts = list(receipts)
    photos = main_photos(
        [line.product_id for line in lines]
        + [rl.order_line.product_id for receipt in receipts for rl in receipt.lines.all()]
    )
    return {
        "pending": [
            {
                "order_id": line.order_id,
                "order_number": line.order.number,
                "supplier_name": line.order.supplier.name,
                "expected_date": line.order.expected_date.isoformat() if line.order.expected_date else None,
                "overdue": is_overdue(line.order),
                "order_line_id": line.pk,
                "name": line.name,
                "item": item_ref(line.product, photos) if line.product_id else None,
                "article": line.article,
                "unit": line.unit,
                "quantity": line.quantity,
                "received_quantity": line.received_quantity,
                "deal": _deal_ref(line.deal),
                # Что спросить на приёмке (ADR-0021): поля появляются, только если категория их требует.
                "tracking": trace.tracking_of(line.product),
                "requires_doc": trace.requires_doc(line.product),
            }
            for line in lines
        ],
        "done": [
            {
                "id": receipt.pk,
                "order_id": receipt.order_id,
                "order_number": receipt.order.number,
                "supplier_name": receipt.order.supplier.name,
                "received_at": receipt.received_at.isoformat(),
                "received_by_name": person_name(receipt.received_by) if receipt.received_by_id else None,
                "received_by": person_ref(receipt.received_by) if receipt.received_by_id else None,
                "supplier_doc": receipt.supplier_doc or None,
                "quantity": sum(rl.quantity for rl in receipt.lines.all()),
                "lines": [present_receipt_line(rl, photos) for rl in receipt.lines.all()],
            }
            for receipt in receipts
        ],
        "rights": rights(user),
    }


def suppliers(user, q: str = "") -> list[dict]:
    """Внешние поставщики для выбора в запросе цены и заказе (D2-3 ведёт справочник; здесь — только выбор)."""
    from parties.models import Company
    from supply.services.orders import supplier_email

    from core.tenant import own_company_id

    require_staff(user)
    qs = Company.objects.sellers().exclude(pk=own_company_id() or 0)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(inn__icontains=q))
    rows: list[dict[str, Any]] = []
    for company in qs.order_by("name")[:50]:
        email = supplier_email(company)
        rows.append({"id": company.pk, "name": company.name, "inn": company.inn or None, "email": email or None})
    return rows


__all__ = [
    "balances",
    "pending_receipts",
    "present_shipment",
    "product_detail",
    "reservations",
    "shipments",
    "suppliers",
]
