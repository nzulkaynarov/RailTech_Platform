"""КОЛОКОЛ-3: сделанное уходит из «Требуют действия» у всех ролей (ui-standard §17.5).

Уведомление ERP ждёт действия, пока причина есть. Когда причина снята (счёт выставлен, расчёт готов, заказ принят,
претензия закрыта), строка прочитана. Правила — таблица `_GONE`: код события → «причина снята?» по самой строке.
Нет документа или параметра — причину не снимаем. Так же, как `mail_failure.reconcile`, сверка идёт при чтении списка
и трогает только непрочитанное; прочитанное человеком не возвращается.
"""

from typing import Callable

from notifications.models import Notification


def _invoice_issued(row: Notification) -> bool:
    from finance.models import Invoice

    from crm.constants import InvoiceStatusCode

    invoice = Invoice.objects.filter(number=str(_param(row, "number"))).select_related("status").first()
    return invoice is not None and getattr(invoice.status, "code", "") != InvoiceStatusCode.DRAFT


def _calc_done(row: Notification) -> bool:
    from crm.constants import DealStageCode

    deal = row.deal
    return deal is not None and deal.stage_id is not None and deal.stage.code != DealStageCode.CALCULATING


def _order_received(row: Notification) -> bool:
    from supply.models import OrderStatus, SupplierOrder

    order = SupplierOrder.objects.filter(number=str(_param(row, "number"))).first()
    return order is not None and order.status in (OrderStatus.RECEIVED, OrderStatus.CANCELLED)


def _dispute_settled(row: Notification) -> bool:
    from sales.models import DeliveryLine, DeliveryLineStatus

    line = DeliveryLine.objects.filter(deal_id=row.deal_id, line_no=_param(row, "line_no")).first()
    return line is not None and line.status != DeliveryLineStatus.DISPUTED


def _shipment_no_longer_disputed(row: Notification) -> bool:
    from sales.models import Fulfillment

    from crm.constants import FulfillmentStatusCode

    if _param(row, "status_code") != FulfillmentStatusCode.DISPUTED:
        return False  # «отгружен», «принят»: сообщение, действия не ждёт и в «Требуют» не числится
    fulfillment = Fulfillment.objects.filter(deal_id=row.deal_id).select_related("status").first()
    return fulfillment is not None and getattr(fulfillment.status, "code", "") != FulfillmentStatusCode.DISPUTED


def _param(row: Notification, key: str):
    params = row.event_params if isinstance(row.event_params, dict) else {}
    return params.get(key)


_GONE: dict[str, Callable[[Notification], bool]] = {
    "invoice.draft_created": _invoice_issued,
    "deal.calc_assigned": _calc_done,
    "supplier_order.partner_shipped": _order_received,
    "delivery.line_disputed": _dispute_settled,
    "fulfillment.status_changed": _shipment_no_longer_disputed,
}


def reconcile(user) -> int:
    """Снимает непрочитанные строки пользователя, у которых причина снята; возвращает, сколько снято."""
    rows = Notification.objects.filter(user=user, is_read=False, event_code__in=list(_GONE)).select_related(
        "deal", "deal__stage"
    )
    done = [row.pk for row in rows if _GONE[row.event_code](row)]
    return Notification.objects.filter(pk__in=done).update(is_read=True) if done else 0
