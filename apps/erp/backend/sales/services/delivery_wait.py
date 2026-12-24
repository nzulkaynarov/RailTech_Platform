"""WAY-3 (программа WAY-OUT): что должно случиться, прежде чем доставку можно отметить, — одно слово для всех экранов.

Карточка проекта показывает его рядом с «Доставлено» (почему кнопки нет и что сделать), принятый заказ партнёру — рядом с
позициями («пора отгружать»). Кто может — из прежних списков по правам; здесь только факт.
"""

from __future__ import annotations

from typing import Optional

from sales.services import delivery_progress

from crm.constants import FulfillmentStatusCode as F

#: Выставить счёт · принять товар на склад · отгрузить со склада · отметить доставку.
INVOICE, RECEIPT, SHIPMENT, MARK = "invoice", "receipt", "shipment", "mark"
WAITS = (INVOICE, RECEIPT, SHIPMENT, MARK)

_DONE = (F.DELIVERED, F.ACCEPTED, F.DISPUTED)


def delivery_wait(deal) -> Optional[str]:
    """Следующий шаг поставки проекта; `None` — доставка отмечена или проект закрыт."""
    from inventory.services import stock

    if stock.deal_closed_for_stock(deal):
        return None
    fulfillment = getattr(deal, "fulfillment", None)
    if fulfillment is None:
        if not delivery_progress.awaiting_first_mark(deal):
            return INVOICE
    elif fulfillment.status_id and fulfillment.status.code in _DONE:
        return None
    if not stock.catalog_goods_awaiting_shipment(deal):
        return MARK
    held = stock.active_reservations().filter(deal=deal)
    return SHIPMENT if any(row.remaining > 0 for row in held) else RECEIPT
