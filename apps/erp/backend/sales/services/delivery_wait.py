"""WAY-3 (программа WAY-OUT): что должно случиться, прежде чем доставку можно отметить, — одно слово для всех экранов.

Карточка проекта показывает его рядом с «Доставлено» (почему кнопки нет и что сделать), принятый заказ партнёру — рядом с
позициями («пора отгружать»). Кто может — из прежних списков по правам; здесь только факт.
"""

from __future__ import annotations

from typing import Optional

from sales.services import delivery_progress

from crm.constants import FulfillmentStatusCode as F

#: Выставить счёт · зарезервировать · заказать недостающее · отправить черновик · дождаться подтверждения поставщика ·
#: принять товар · отгрузить со склада · отметить доставку.
INVOICE, RESERVE, ORDER, SEND_ORDER = "invoice", "reserve", "order", "send_order"
CONFIRM, RECEIPT, SHIPMENT, MARK = "confirm", "receipt", "shipment", "mark"
WAITS = (INVOICE, RESERVE, ORDER, SEND_ORDER, CONFIRM, RECEIPT, SHIPMENT, MARK)

_DONE = (F.DELIVERED, F.ACCEPTED, F.DISPUTED)


def delivery_wait(deal) -> tuple[Optional[str], Optional[str]]:
    """(следующий шаг поставки проекта, номер заказа партнёру этого шага); `(None, None)` — доставка отмечена или проект
    закрыт."""
    from inventory.services import stock

    if stock.deal_closed_for_stock(deal):
        return None, None
    fulfillment = getattr(deal, "fulfillment", None)
    if fulfillment is None:
        if not delivery_progress.invoiced(deal):
            return INVOICE, None
    elif fulfillment.status_id and fulfillment.status.code in _DONE:
        return None, None
    elif delivery_progress.goods_gone(fulfillment):
        return MARK, None
    step, order_number = _before_shipment(deal)
    # договор подписан, а счёт ещё не выставлен: отгрузки и отметки ждут счёта
    if step in (SHIPMENT, MARK) and delivery_progress.shipping_blocker(deal) == delivery_progress.NO_INVOICE:
        return INVOICE, None
    return step, order_number


def _before_shipment(deal) -> tuple[str, Optional[str]]:
    """Что осталось до отметки, пока товар не ушёл."""
    from inventory.services import stock

    if not stock.catalog_goods_awaiting_shipment(deal):
        return MARK, None
    if any(row.remaining > 0 for row in stock.active_reservations().filter(deal=deal)):
        return SHIPMENT, None
    return _goods_step(deal)


def next_mark(deal) -> Optional[str]:
    """Какую отметку ждёт уже отгруженный проект (SHIP-NEXT-1): «в пути», после неё — «доставлено»; `None` — товар ещё
    не ушёл, уже доставлен или проект закрыт."""
    from inventory.services import stock

    fulfillment = getattr(deal, "fulfillment", None)
    if fulfillment is None or not fulfillment.status_id or stock.deal_closed_for_stock(deal):
        return None
    return {
        F.SHIPPED: delivery_progress.IN_TRANSIT,
        F.IN_TRANSIT: delivery_progress.DELIVERED,
    }.get(fulfillment.status.code)


def _goods_step(deal) -> tuple[str, Optional[str]]:
    """Ничего не в резерве: сначала то, что можно сделать сейчас (непокрытое, что есть на складе, — зарезервировать;
    остальное непокрытое — заказать; черновик — отправить), потом приёмка подтверждённого заказа и ожидание ответа поставщика.
    """
    from django.db.models import F
    from sales.models import Quote
    from supply.models import OrderStatus, SupplierOrderLine
    from supply.services import shortage

    from crm.constants import QuoteStatusCode

    quote = Quote.objects.filter(deal=deal, status__code=QuoteStatusCode.APPROVED).order_by("-version").first()
    items = shortage.goods_items([quote.pk]).get(quote.pk, []) if quote else []
    shipped = shortage.shipped_by_item([item.pk for item in items])
    awaiting = [item for item in items if shipped.get(item.pk, 0) < item.quantity]
    missing = shortage.shortage_by_item(awaiting)
    if shortage.reservable(awaiting, missing):
        return RESERVE, None
    if missing:
        return ORDER, None
    lines = SupplierOrderLine.objects.filter(
        quote_item__in=awaiting, order__status__in=shortage.LIVE_STATUSES, quantity__gt=F("received_quantity")
    ).order_by("order__created_at", "order_id")
    for status, step in (
        (OrderStatus.DRAFT, SEND_ORDER),
        (OrderStatus.CONFIRMED, RECEIPT),
        (OrderStatus.SENT, CONFIRM),
    ):
        number = lines.filter(order__status=status).values_list("order__number", flat=True).first()
        if number is not None:
            return step, number
    return ORDER, None
