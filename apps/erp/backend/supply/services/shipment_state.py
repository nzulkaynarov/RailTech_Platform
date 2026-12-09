"""SUPPLY-STUCK (F6): «Отгружен партнёром» — состояние заказа, а не новый статус.

Заказ подтверждён, партнёр сообщил об отгрузке, и после этого товар ещё не принят: пока так, кнопка «Отгрузить» у
партнёра и «Партнёр отгрузил» у снабженца не нужны (второе уведомление — лишнее оповещение). Приняли товар (хоть
частично) — состояние снимается, и следующая партия отгружается новой накладной. Та же формула у задачи «Принять
товар» в очереди снабжения (`supply.services.tasks`).
"""

from __future__ import annotations

from supply.models import OrderStatus


def shipped_awaiting_receipt(order) -> bool:
    if order.status != OrderStatus.CONFIRMED:
        return False
    notices = list(order.shipment_notices.all())
    if not notices:
        return False
    reported = max(notice.created_at for notice in notices)
    return all(receipt.received_at < reported for receipt in order.receipts.all())
