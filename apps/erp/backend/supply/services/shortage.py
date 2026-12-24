"""Shortage of a project's goods: the ONE formula behind «Create order · For the request shortage» and the supply task.

For a goods line of a quote (a catalog card, not a service, quantity above zero) the shortage is

    quantity − shipped − what the active reservation still holds − ordered and not yet received (draft, sent, confirmed)

Shipped goods are subtracted: after a shipment the reservation is fulfilled and no longer counts, so without the
`shipped` term the already delivered quantity would be ordered again.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Iterable

from django.db.models import Sum
from inventory.models import ShipmentLine
from inventory.services import stock
from supply.models import OrderStatus, SupplierOrderLine

#: Orders whose not yet received remainder still counts as «ordered».
LIVE_STATUSES = (OrderStatus.DRAFT, OrderStatus.SENT, OrderStatus.CONFIRMED)


def ordered_by_item(item_ids) -> dict[int, Decimal]:
    """Quote lines → quantity already ordered and not yet received in live orders."""
    ids = [i for i in set(item_ids) if i]
    if not ids:
        return {}
    rows = (
        SupplierOrderLine.objects.filter(quote_item_id__in=ids, order__status__in=LIVE_STATUSES)
        .values("quote_item_id")
        .annotate(total=Sum("quantity") - Sum("received_quantity"))
    )
    return {row["quote_item_id"]: max(row["total"] or 0, 0) for row in rows}


def shipped_by_item(item_ids) -> dict[int, Decimal]:
    ids = [i for i in set(item_ids) if i]
    if not ids:
        return {}
    rows = ShipmentLine.objects.filter(quote_item_id__in=ids).values("quote_item_id").annotate(total=Sum("quantity"))
    return {row["quote_item_id"]: row["total"] or 0 for row in rows}


def goods_items(quote_ids: Iterable[int]) -> dict[int, list]:
    """Quote id → its goods lines that stock tracks: payable, with a catalog card, not a service, quantity above zero.
    One query for all quotes."""
    from sales.models import QuoteItem

    from crm.services.calculation import zone_of

    result: dict[int, list] = defaultdict(list)
    items = (
        QuoteItem.objects.filter(quote_id__in=list(quote_ids))
        .billable()
        .select_related("product__domain_type", "calc")
        .order_by("quote_id", "position", "id")
    )
    for item in items:
        if item.product_id and not item.product.is_service and zone_of(item) == "goods" and item.quantity > 0:
            result[item.quote_id].append(item)
    return result


def shortage_by_item(items: list) -> dict[int, Decimal]:
    """Quote line id → missing quantity (only lines with a positive shortage). Three aggregate queries for any number
    of lines."""
    ids = [item.pk for item in items]
    reserved = stock.reserved_by_item(ids)
    shipped = shipped_by_item(ids)
    ordered = ordered_by_item(ids)
    missing = {
        item.pk: item.quantity - shipped.get(item.pk, 0) - reserved.get(item.pk, 0) - ordered.get(item.pk, 0)
        for item in items
    }
    return {pk: qty for pk, qty in missing.items() if qty > 0}


def reservable(items: list, missing: dict[int, Decimal], free: dict[int, int] | None = None) -> dict[int, Decimal]:
    """Quote line id → the part of its shortage that free stock covers (reserve instead of ordering). The ONE rule of the
    card step and the supply task. Lines of one product share its free stock. `free` — product id → free quantity."""
    wanted = [item for item in items if item.pk in missing]
    if free is None:
        free = {pid: state.free for pid, state in stock.availability([item.product_id for item in wanted]).items()}
    left = dict(free)
    result: dict[int, Decimal] = {}
    for item in wanted:
        take = min(missing[item.pk], left.get(item.product_id, 0))
        if take > 0:
            result[item.pk] = take
            left[item.product_id] -= take
    return result


def project_shortage(deal) -> list[dict]:
    """SUPPLY-STUCK: goods of the project's last approved quote that nothing covers (not shipped, not reserved, not
    ordered) — the same formula as the supply task. Such a line keeps the project at «Комплектуется» until somebody
    orders it, reserves it or removes it, so the project card names it."""
    from sales.models import Quote

    from crm.constants import QuoteStatusCode

    quote = Quote.objects.filter(deal=deal, status__code=QuoteStatusCode.APPROVED).order_by("-version").first()
    if quote is None:
        return []
    items = goods_items([quote.pk]).get(quote.pk, [])
    missing = shortage_by_item(items)
    return [
        {
            "item_id": item.pk,
            "title": item.imported_raw_name or item.product.name,
            "quantity": missing[item.pk],
            "unit": item.unit or "",
        }
        for item in items
        if item.pk in missing
    ]
