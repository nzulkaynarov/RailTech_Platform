"""Где карточка каталога используется в документах (CATALOG-ARCHIVE-1).

Карточку, на которую ссылается документ или склад, не удаляют: ссылка потерялась бы (у строки КП и заказа поставщику она
`SET_NULL`, у счёта и склада — `PROTECT`). Список «где используется» показывает карточка и называет ответ отказа.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q

REFS_SHOWN = 5

QUOTE = "quote"
INVOICE = "invoice"
SUPPLIER_ORDER = "supplier_order"
PRICE_REQUEST = "price_request"
WAREHOUSE = "warehouse"


def _documents(kind: str, rows, id_field: str, number_field: str) -> dict[str, Any] | None:
    """Строки с отдельными документами: число и первые номера; один документ с несколькими строками — один раз."""
    seen: dict[int, str] = {}
    for doc_id, number in rows.values_list(id_field, number_field).order_by(id_field):
        seen.setdefault(doc_id, number)
    if not seen:
        return None
    refs = [{"id": doc_id, "number": number} for doc_id, number in list(seen.items())[:REFS_SHOWN]]
    return {"kind": kind, "count": len(seen), "refs": refs}


def product_usage(product) -> list[dict[str, Any]]:
    """`[{kind, count, refs: [{id, number}]}]`: пусто — карточку можно удалить. Запросы цен и склад — без номеров (`refs` пуст)."""
    from finance.models import InvoiceItem
    from inventory.models import Reservation, ShipmentLine, StockBalance, StockMovement, TraceUnit
    from sales.models import QuoteItem
    from supply.models import PriceRequestLine, SupplierOrderLine

    # Цена поставщика (`offer`) может остаться от прежней карточки строки: она уходит вместе с карточкой (CASCADE), поэтому
    # строка КП или заказа, чья цена взята у этой карточки, — тоже использование.
    found = [
        _documents(
            QUOTE,
            QuoteItem.objects.filter(Q(product=product) | Q(offer__product=product)),
            "quote_id",
            "quote__number",
        ),
        _documents(INVOICE, InvoiceItem.objects.filter(product=product), "invoice_id", "invoice__number"),
        _documents(
            SUPPLIER_ORDER,
            SupplierOrderLine.objects.filter(Q(product=product) | Q(supplier_offer__product=product)),
            "order_id",
            "order__number",
        ),
    ]
    requests = PriceRequestLine.objects.filter(product=product).values("request_id").distinct().count()
    if requests:
        found.append({"kind": PRICE_REQUEST, "count": requests, "refs": []})
    warehouse = sum(
        model.objects.filter(product=product).count()
        for model in (StockBalance, StockMovement, Reservation, ShipmentLine, TraceUnit)
    )
    if warehouse:
        found.append({"kind": WAREHOUSE, "count": warehouse, "refs": []})
    return [item for item in found if item]
