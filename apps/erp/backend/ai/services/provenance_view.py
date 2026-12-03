"""Происхождение карточки для вкладки «Происхождение и история» (ADR-0034 §5, §6; ИМП-2А): начало записи, по каждому
полю — текущее значение с началом и автором и прежние значения (журнал `FieldOrigin` только дополняется)."""

from __future__ import annotations

from core.models import FieldOrigin
from core.models.lookups import AbstractLookup
from core.person_ref import person_name


def _person(raw: str, people: dict) -> str | None:
    """Имя сотрудника по номеру в `author_ref`; не номер или нет такого сотрудника — пусто (экран тогда пишет вид автора)."""
    if not raw or not raw.isdigit():
        return None
    return _approver(raw, people)


def _author(kind: str, ref: str, people: dict) -> dict:
    """`{kind, ref, name}`: имя — только у сотрудника с известным номером; экран не пишет «Сотрудник», когда человек известен."""
    name = _person(ref or "", people) if kind == "employee" else None
    return {"kind": kind, "ref": ref or None, "name": name}


def _beginning(record, people: dict | None = None) -> dict:
    people = {} if people is None else people
    return {
        "kind": record.origin_kind,
        "ref": record.origin_ref,
        "author": _author(record.author_kind, record.author_ref, people),
        "created_at": getattr(record, "created_at", None),
    }


def _approver(raw: str, people: dict) -> str | None:
    """Кто утвердил: журнал хранит номер сотрудника ERP, экран показывает имя (как в карточках «кто сделал»).
    Номера, по которому нет сотрудника, и пустого значения экран не видит — вместо номера пусто."""
    if not raw:
        return None
    if not raw.isdigit():
        return raw  # прежние записи хранили имя словами
    if raw not in people:
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.filter(pk=int(raw)).first()
        people[raw] = person_name(user) if user is not None else None
    return people[raw]


def _entry(row: FieldOrigin, names: dict | None = None, people: dict | None = None) -> dict:
    names = names or {}
    people = {} if people is None else people
    return {
        "value": _shown(names, row.field, row.value),
        "previous_value": _shown(names, row.field, row.previous_value),
        "how": row.how,
        "origin": {"kind": row.origin_kind, "ref": row.origin_ref},
        "author": _author(row.author_kind, row.author_ref, people),
        # отметки об утверждении нет (импорт, правка руками) — утвердил автор-сотрудник: его имя, а не пусто
        "approved_by": (
            _approver(row.approved_by, people)
            if row.approved_by
            else _author(row.author_kind, row.author_ref, people)["name"]
        ),
        "approved_at": row.approved_at,
        "at": row.created_at,
    }


def _names(record) -> dict[str, dict]:
    """Название вместо номера для полей-ссылок записи (единица, категория, изготовитель…): журнал хранит номер, экран
    показывает слова. Вид справочника: `str()` его записи; удалённая запись остаётся номером."""
    names: dict[str, dict] = {}
    for field in record._meta.concrete_fields:
        if not field.is_relation or field.related_model is None:
            continue
        names[field.name] = {"model": field.related_model, "found": {}}
    return names


def _shown(names: dict, field: str, value):
    spec = names.get(field)
    if spec is None or isinstance(value, bool) or not isinstance(value, int):
        return value
    if value not in spec["found"]:
        found = spec["model"].objects.filter(pk=value).first()
        # справочник показывается названием: «Штука», а не «Штука (PCS)» — код живёт в справочнике, не на экране
        shown = found.name if isinstance(found, AbstractLookup) else str(found)
        spec["found"][value] = shown if found is not None else value
    return spec["found"][value]


def fields_of(record) -> list[dict]:
    """Поля записи: `current` — последнее значение, `history` — всё, что было до него (новые первыми)."""
    names, people = _names(record), {}
    rows = FieldOrigin.objects.filter(record_type=record._meta.label_lower, record_id=str(record.pk)).order_by("id")
    by_field: dict[str, list[FieldOrigin]] = {}
    for row in rows:
        by_field.setdefault(row.field, []).append(row)
    return [
        {
            "field": name,
            "current": _entry(entries[-1], names, people),
            "history": [_entry(row, names, people) for row in reversed(entries[:-1])],
        }
        for name, entries in by_field.items()
    ]


def of_product(product, *, with_prices: bool) -> dict:
    people: dict = {}
    view = {
        "record": {"type": "catalog.product", "id": product.pk},
        "beginning": _beginning(product, people),
        "fields": fields_of(product),
        "prices": None,
    }
    if with_prices:  # цены закупки — только тому, кому они открыты
        view["prices"] = [
            {
                "record": {"type": "catalog.supplieroffer", "id": offer.pk},
                "supplier_id": offer.supplier_id,
                "beginning": _beginning(offer, people),
                "fields": fields_of(offer),
            }
            for offer in product.offers.all()
        ]
    return view
