"""Происхождение карточки для вкладки «Происхождение и история» (ADR-0034 §5, §6; ИМП-2А): начало записи, по каждому
полю — текущее значение с началом и автором и прежние значения (журнал `FieldOrigin` только дополняется)."""

from __future__ import annotations

from core.models import FieldOrigin


def _beginning(record) -> dict:
    return {
        "kind": record.origin_kind,
        "ref": record.origin_ref,
        "author": {"kind": record.author_kind, "ref": record.author_ref or None},
        "created_at": getattr(record, "created_at", None),
    }


def _entry(row: FieldOrigin) -> dict:
    return {
        "value": row.value,
        "previous_value": row.previous_value,
        "how": row.how,
        "origin": {"kind": row.origin_kind, "ref": row.origin_ref},
        "author": {"kind": row.author_kind, "ref": row.author_ref or None},
        "approved_by": row.approved_by or None,
        "approved_at": row.approved_at,
        "at": row.created_at,
    }


def fields_of(record) -> list[dict]:
    """Поля записи: `current` — последнее значение, `history` — всё, что было до него (новые первыми)."""
    rows = FieldOrigin.objects.filter(record_type=record._meta.label_lower, record_id=str(record.pk)).order_by("id")
    by_field: dict[str, list[FieldOrigin]] = {}
    for row in rows:
        by_field.setdefault(row.field, []).append(row)
    return [
        {"field": name, "current": _entry(entries[-1]), "history": [_entry(row) for row in reversed(entries[:-1])]}
        for name, entries in by_field.items()
    ]


def of_product(product, *, with_prices: bool) -> dict:
    view = {
        "record": {"type": "catalog.product", "id": product.pk},
        "beginning": _beginning(product),
        "fields": fields_of(product),
        "prices": None,
    }
    if with_prices:  # цены закупки — только тому, кому они открыты
        view["prices"] = [
            {
                "record": {"type": "catalog.supplieroffer", "id": offer.pk},
                "supplier_id": offer.supplier_id,
                "beginning": _beginning(offer),
                "fields": fields_of(offer),
            }
            for offer in product.offers.all()
        ]
    return view
