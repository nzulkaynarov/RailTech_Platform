"""Окно проверки импорта: чтение и правка черновика разбора (ADR-0034 §3, §6; ИМП-2А).

Что делает код, что предлагает модель, что утверждает человек:

* **Отметки строки** — три, и каждая считается кодом: «из документа» / «предложено» (`origin`, сохраняется и после
  принятия: `accepted`), «проверка не сошлась» (`problems`: пустое наименование, цена не число или не больше нуля,
  количество, «количество × цена = сумма»). Непройденная проверка предупреждает, но применение не блокирует.
* **«Уже есть»** — только точная пара «изготовитель + артикул» (как ключ дедупликации импорта каталога); похожесть
  названий — отдельное поле `similar`, никогда не «уже есть».
* **Правка на месте** — значения строки, добавление и удаление строк, принятие предложений; только пока черновик
  «Ждёт проверки». Завершённый и отменённый импорт читается, но не меняется.
* **Применение** — тот же движок, что у прайса (`run_catalog_import_frame`) с началом `import`; одной транзакцией, повтор
  возвращает прежний итог. В базу идёт только принятое: строки из документа, добавленные и правленные человеком и
  принятые предложения модели; непринятые предложения не сохраняются (ADR-0034 §3). **Отмена** удаляет только
  созданное этим импортом и только если ничего из созданного не использовано: любая связь карточки или цены,
  кроме цен этого же импорта (КП, заказ поставщику, склад, чужая цена, опубликованная карточка), закрывает отмену;
  иначе отказ со списком, где использовано.
* **Доступ** — автор импорта и сотрудники по правам (`can_open`); что видно чужому, решает реестр EDS (BFF).

Заявка (`request`): те же строки и отметки; применение — «Создать заявку» (`request_apply`, ИМП-2В): компания и человек
выбираются из записей, единицы сверяются со справочником, строки идут в строки заявки.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import pandas as pd
from django.db import transaction
from django.utils import timezone

from core.units import unit_resolver
from sourcing.price_headers import PRICE_FROM

from ..models import ImportDraft, ImportDraftRow
from . import request_apply
from .import_applied import DICTIONARY_TYPE, PRICE_LIST_TYPE, REQUEST_TYPE, crm_user_id_of, publish_cancelled
from .recognition import ORIGIN_DOCUMENT, ORIGIN_PROPOSED, REASON_TYPE_UNKNOWN

ORIGIN_MANUAL = "manual"  # строку добавил человек в окне проверки
TYPES = (PRICE_LIST_TYPE, REQUEST_TYPE, DICTIONARY_TYPE)
MAX_ROWS = 5000
MAX_VALUE_CHARS = 500
SIMILAR_LIMIT = 3
#: Заголовки строки прайса — те же, что в шаблоне загрузки: строка идёт в `run_catalog_import_frame` как есть.
PRICE_FIELDS = {
    "name": "Наименование",
    "brand": "Бренд",
    "mpn": "Артикул производителя",
    "price": "Цена",
    "currency": "Валюта",
    "quantity": "Количество",
    "total": "Сумма",
}


def _alias_key(values: dict, logical: str) -> str | None:
    """Исходный ключ строки, который каталожный импорт отдаст полю `logical` (бренд, артикул производителя): файл мог
    прийти со своими заголовками («Производитель», «Brand»), а не с заголовками шаблона."""
    from sourcing.catalog_import import _resolve_columns

    originals = {str(key).lower().strip(): key for key in values}
    column = _resolve_columns(list(originals)).get(logical)
    return originals.get(column) if column else None


def maker_of(values: dict) -> tuple[str, str]:
    """Изготовитель и артикул строки прайса: один источник для окна проверки, «Уже есть» и применения. Значение под
    заголовком шаблона (его правит человек в окне) главнее заголовка файла."""
    result = []
    for logical, header in (("brand", PRICE_FIELDS["brand"]), ("mpn", PRICE_FIELDS["mpn"])):
        key = header if header in values else _alias_key(values, logical)
        result.append(_text(values, key) if key else "")
    return result[0], result[1]


def canonical_values(values: dict) -> dict:
    """Значения строки прайса под заголовками шаблона: окно проверки показывает, правит, проверяет и записывает одно и то
    же, с какими бы заголовками ни пришёл файл (`sourcing.price_rows`)."""
    from sourcing.price_rows import template_row

    return template_row(values)


class ReviewError(Exception):
    """Отказ с кодом для окна (`code`) и HTTP-статусом (`status`); `details` — что именно показать."""

    def __init__(self, code: str, status: int = 409, **details: Any) -> None:
        super().__init__(code)
        self.code, self.status, self.details = code, status, details


def effective_type(draft: ImportDraft) -> str | None:
    """Тип импорта: выбранный человеком, иначе предложенный, иначе подсказка точки входа — если чтение её не отвергло."""
    hint = None if draft.reason == REASON_TYPE_UNKNOWN else draft.type_hint
    for code in (draft.type_code, draft.proposed_type_code, hint):
        if code in TYPES:
            return code
    return None


def is_author(user, draft: ImportDraft) -> bool:
    """Автор импорта: сотрудник, чей идентификатор в CRM записан автором (тот же, что у реестра EDS)."""
    if draft.author_kind != "employee" or not getattr(user, "pk", None):
        return False
    from integration.models import CrmUserMapping

    return CrmUserMapping.objects.filter(user=user, crm_user_id=draft.author_ref).exists()


def load(import_id: uuid.UUID) -> ImportDraft:
    draft = ImportDraft.objects.filter(import_id=import_id).first()
    if draft is None:
        raise ReviewError("import_not_found", 404)
    return draft


def _load_locked(import_id: uuid.UUID) -> ImportDraft:
    """Черновик под блокировкой: вызывать только внутри `transaction.atomic()` (правка строк идёт по одному)."""
    draft = ImportDraft.objects.select_for_update().filter(import_id=import_id).first()
    if draft is None:
        raise ReviewError("import_not_found", 404)
    return draft


def _need_open(draft: ImportDraft) -> None:
    if draft.state == ImportDraft.STATE_REVIEW:
        return
    raise ReviewError(
        "import_parsing" if draft.state == ImportDraft.STATE_PARSING else "import_closed", state=draft.state
    )


# ───────────────────────────── значения и проверки ─────────────────────────────


def _text(values: dict, key: str) -> str:
    value = values.get(key)
    return "" if value is None else str(value).strip()


def _number(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return None


def _price(cell) -> tuple[Decimal | None, bool]:
    """Цена ячейки тем же разбором, что пишет прайс: `(число или None, прочиталась ли)`; пустая ячейка прочитана."""
    from sourcing.price_values import parse_price

    try:
        return parse_price(cell)[0], True
    except ValueError:
        return None, False


def problems_of(kind: str | None, values: dict, resolve_unit=None) -> list[str]:
    """Коды непройденных проверок строки; пусто — «проверка сошлась»."""
    found: list[str] = []
    if kind == PRICE_LIST_TYPE:
        values = canonical_values(values)
        if not _text(values, PRICE_FIELDS["name"]):
            found.append("name_missing")
        number, price_read = _price(values.get(PRICE_FIELDS["price"]))
        if not price_read:
            found.append("price_invalid")
        quantity, total = _text(values, PRICE_FIELDS["quantity"]), _text(values, PRICE_FIELDS["total"])
        if number is not None and quantity and total:
            q, t = _number(quantity), _price(values.get(PRICE_FIELDS["total"]))[0]
            if q is None or t is None or abs(q * number - t) > Decimal("0.01"):
                found.append("sum_mismatch")
    elif kind == REQUEST_TYPE:
        if not _text(values, "name"):
            found.append("name_missing")
        quantity = _text(values, "quantity")
        number = _number(quantity) if quantity else None
        if quantity and (number is None or number <= 0):
            found.append("quantity_invalid")
        if resolve_unit is not None and request_apply.unit_problem(values, resolve_unit):
            found.append("unit_unknown")  # у строки нет кода справочника: без него заявка не создаётся
    return found


# ───────────────────────────── сопоставление с каталогом ─────────────────────────────


def match_of(kind: str | None, values: dict) -> dict:
    """`exists` — только точная пара «изготовитель + артикул»; иначе `new`, а похожие по названию — отдельным списком.
    Один вопрос к базе на строку: для одной строки (правка, добавление); таблицу считает `fill_matches` пачкой."""
    if kind != PRICE_LIST_TYPE:
        return {"status": "new", "product": None, "similar": []}
    from catalog.models import Product

    brand, mpn = maker_of(values)
    if brand and mpn:
        exact = (
            Product.objects.filter(brand__name__iexact=brand, manufacturer_part_number__iexact=mpn)
            .exclude(status__code="ARCHIVED")  # архивную карточку не предлагают
            .select_related("brand")
            .first()
        )
        if exact is not None:
            return {"status": "exists", "product": _product_ref(exact), "similar": []}
    return {"status": "new", "product": None, "similar": similar_to(_text(values, PRICE_FIELDS["name"]))}


def _match_key(values: dict) -> tuple[str, str, str]:
    brand, mpn = maker_of(values)
    return brand.lower(), mpn.lower(), _text(values, PRICE_FIELDS["name"]).lower()


#: Подбор сохраняется пачками по столько строк: счётчик «N из M» в окне растёт по мере счёта, а не прыгает в конце.
MATCH_CHUNK = 50


class _Matcher:
    """Сопоставление строк прайса с каталогом: точные пары «изготовитель + артикул» — одним запросом на весь прайс,
    похожие по названию — по одному запросу на разное название (повтор названия в файле не считается дважды)."""

    def __init__(self, rows: list[ImportDraftRow]) -> None:
        from django.db.models.functions import Lower

        from catalog.models import Product

        keyed = [_match_key(canonical_values(row.data.get("values", {}))) for row in rows]
        mpns = {key[1] for key in keyed if key[0] and key[1]}
        self.exact: dict[tuple[str, str], dict] = {}
        if mpns:
            found = (
                Product.objects.annotate(_mpn=Lower("manufacturer_part_number"))
                .filter(_mpn__in=mpns, brand__isnull=False)
                .exclude(status__code="ARCHIVED")
                .select_related("brand")
                .order_by("-pk")
            )
            for product in found:
                self.exact[(product.brand.name.lower(), product.manufacturer_part_number.lower())] = _product_ref(
                    product
                )
        self.similar_by_name: dict[str, list[dict]] = {}

    def of(self, key: tuple[str, str, str]) -> dict:
        brand, mpn, name = key
        product = self.exact.get((brand, mpn)) if brand and mpn else None
        if product is not None:
            return {"status": "exists", "product": product, "similar": []}
        if name not in self.similar_by_name:
            self.similar_by_name[name] = similar_to(name)
        return {"status": "new", "product": None, "similar": self.similar_by_name[name]}


def compute_matches(rows: list[ImportDraftRow], progress=None) -> dict[uuid.UUID, dict]:
    """Сопоставление строк прайса с каталогом пачкой (без сохранения). Идёт в фоне, не в запросе чтения окна."""
    matcher = _Matcher(rows)
    result: dict[uuid.UUID, dict] = {}
    for done, row in enumerate(rows, start=1):
        result[row.pk] = matcher.of(_match_key(canonical_values(row.data.get("values", {}))))
        if progress is not None and done % 25 == 0:
            progress(done, len(rows))
    return result


def fill_matches(import_id: uuid.UUID, *, only_missing: bool = True, progress=None) -> int:
    """Посчитать и сохранить у строк прайса «уже есть» и «Похоже» (в `data["match"]`); `only_missing` — только тем, у
    кого подбора ещё нет. Считается и сохраняется пачками по `MATCH_CHUNK` строк под блокировкой: счётчик подобранных в
    окне растёт по ходу счёта, а правка строки в это время не теряется."""
    draft = ImportDraft.objects.filter(import_id=import_id).first()
    if draft is None or effective_type(draft) != PRICE_LIST_TYPE:
        return 0
    rows = [row for row in draft.rows.all() if not (only_missing and "match" in row.data)]
    matcher = _Matcher(rows)
    saved = 0
    for start in range(0, len(rows), MATCH_CHUNK):
        chunk = rows[start : start + MATCH_CHUNK]
        keys = {row.pk: _match_key(canonical_values(row.data.get("values", {}))) for row in chunk}
        matches = {row.pk: matcher.of(keys[row.pk]) for row in chunk}
        with transaction.atomic():
            locked = list(ImportDraftRow.objects.select_for_update().filter(pk__in=list(keys)))
            locked = [row for row in locked if _match_key(canonical_values(row.data.get("values", {}))) == keys[row.pk]]
            for row in locked:  # строку, которую правили, пока шёл подбор, пересчитала сама правка
                row.data = {**row.data, "match": matches[row.pk]}
            ImportDraftRow.objects.bulk_update(locked, ["data"])
            saved += len(locked)
        if progress is not None:
            progress(min(start + MATCH_CHUNK, len(rows)), len(rows))
    return saved


def _product_ref(product) -> dict:
    return {
        "id": product.pk,
        "name": product.name,
        "brand": product.brand.name if product.brand_id else "",
        "mpn": product.manufacturer_part_number,
    }


def similar_to(name: str, *, exclude: int | None = None) -> list[dict]:
    """Похожие по названию карточки каталога («Похоже на…»): подсказка человеку, не решение кода."""
    if len(name) < 3:
        return []
    from catalog.fuzzy import fuzzy_products
    from catalog.models import Product

    query = Product.objects.exclude(status__code="ARCHIVED").select_related("brand")
    if exclude is not None:
        query = query.exclude(pk=exclude)
    return [_product_ref(product) for product in fuzzy_products(query, name, limit=SIMILAR_LIMIT)]


def compare(draft: ImportDraft, row: ImportDraftRow, product_id: int, user=None) -> dict:
    """«Сравнить»: значения строки и карточки по полям, расходящиеся помечены."""
    from catalog.models import Product
    from catalog.scope import scope_products

    product = scope_products(Product.objects.select_related("brand"), user).filter(pk=product_id).first()
    if product is None:
        raise ReviewError("product_not_found", 404)
    values = row.data.get("values", {})
    card = {
        "name": product.name,
        "brand": product.brand.name if product.brand_id else "",
        "mpn": product.manufacturer_part_number,
        "gost": product.gost_drawing,
        "description": product.description,
        "hs_code": product.hs_code,
    }
    mine = {
        "name": _text(values, PRICE_FIELDS["name"]),
        "brand": maker_of(values)[0],
        "mpn": maker_of(values)[1],
        "gost": _text(values, "ГОСТ / Чертёж"),
        "description": _text(values, "Описание"),
        "hs_code": _text(values, "Код ТН ВЭД"),
    }
    fields = [
        {"field": name, "row": mine[name], "card": card[name], "differs": mine[name].lower() != card[name].lower()}
        for name in card
    ]
    return {"product": _product_ref(product), "fields": fields}


# ───────────────────────────── чтение ─────────────────────────────


def accepted_row(data: dict) -> bool:
    """Строка попадёт в базу: из документа, добавлена или правлена человеком, либо принятое предложение модели."""
    return data.get("origin", ORIGIN_DOCUMENT) != ORIGIN_PROPOSED or bool(data.get("accepted"))


def visible_match(match: dict | None, user) -> dict | None:
    """Подбор «уже есть» и «Похоже», сохранённый у строки, для сотрудника с ограничением каталога (ACCESS-CATALOG-SCOPE):
    карточки вне его области убираются (подбор считается один раз на весь каталог, область применяется при чтении)."""
    from catalog.models import Product
    from catalog.scope import is_own_only, scope_products

    if match is None or not is_own_only(user):
        return match
    ids = [match["product"]["id"]] if match.get("product") else []
    ids += [item["id"] for item in match.get("similar", [])]
    allowed = set(scope_products(Product.objects.filter(pk__in=ids), user).values_list("pk", flat=True))
    product = match.get("product")
    similar = [item for item in match.get("similar", []) if item["id"] in allowed]
    if product is not None and product["id"] not in allowed:
        return {**match, "status": "new", "product": None, "similar": similar}
    return {**match, "similar": similar}


def _row_view(kind: str | None, row: ImportDraftRow, *, with_match: bool, resolve_unit=None, user=None) -> dict:
    data = row.data
    values = data.get("values", {})
    resolve_unit = resolve_unit or (unit_resolver() if kind == REQUEST_TYPE else None)
    view = {
        "id": str(row.id),
        "position": row.position,
        "origin": data.get("origin", ORIGIN_DOCUMENT),
        "accepted": bool(data.get("accepted")),
        "edited": list(data.get("edited", [])),
        "values": canonical_values(values) if kind == PRICE_LIST_TYPE else values,
        "problems": problems_of(kind, values, resolve_unit),
        "unit": request_apply.unit_of(values, resolve_unit) if resolve_unit is not None else None,
    }
    if kind != PRICE_LIST_TYPE or not with_match:
        view["match"] = None
    elif "match" in data:
        view["match"] = visible_match(
            data["match"], user
        )  # посчитан фоном при разборе или проверке, чтение окна его не пересчитывает
    else:
        view["match"] = None
    return view


def _can_apply(draft: ImportDraft, kind: str | None, rows: list[dict]) -> bool:
    """`rows` — отметки всех строк (`origin`, `accepted`, у заявки ещё `unit`): окно читается страницей, а решение — по всем."""
    if kind not in (PRICE_LIST_TYPE, REQUEST_TYPE, DICTIONARY_TYPE):
        return False
    if kind == DICTIONARY_TYPE and not (draft.header or {}).get("dictionary_kind"):
        return False  # вид справочника выбирает человек (или экран-источник), без него записывать некуда
    if not any(accepted_row({"origin": row["origin"], "accepted": row["accepted"]}) for row in rows):
        return False
    if kind == PRICE_LIST_TYPE:
        return True
    if any(row["origin"] == ORIGIN_PROPOSED and not row["accepted"] for row in rows):
        return (
            False  # заявку создают из строк, которые человек принял или внёс сам: предложения модели — сначала принять
        )
    if request_apply.chosen_company(draft)[0] is None:
        return False  # контрагента выбирает человек, даже если кандидат один
    return not any(
        row["unit"] is None for row in rows if accepted_row({"origin": row["origin"], "accepted": row["accepted"]})
    )


def _header_view(header: dict) -> dict:
    """Шапка для окна: к выбранным компаниям добавлены названия (хранятся только идентификаторы): поставщик прайса и
    клиент заявки одной формы, чтобы окно только для просмотра показывало их и после перезагрузки."""
    from parties.models import Company

    view = dict(header)
    for id_key, name_key in (("supplier_company_id", "supplier_name"), ("company_id", "company_name")):
        if header.get(id_key):
            view[name_key] = Company.objects.filter(pk=header[id_key]).values_list("name", flat=True).first()
    return view


#: Сколько строк отдаёт чтение окна, если не просили иначе; предел — столько же, сколько строк в импорте.
PAGE_DEFAULT = 100


def read(draft: ImportDraft, *, offset: int = 0, limit: int = PAGE_DEFAULT, user=None) -> dict:
    """Окно проверки: шапка, **страница** строк с отметками и сопоставлением, итоги по всем строкам, что можно делать.
    Время не зависит от размера каталога: подбор «Похоже» и «уже есть» хранится у строки (`fill_matches`), чтение его не
    считает; строки идут страницей (`offset`, `limit`), итоги — по всем строкам из их же данных, без запросов на строку.
    """
    kind = effective_type(draft)
    resolve_unit = unit_resolver() if kind == REQUEST_TYPE else None
    all_rows = list(draft.rows.all())
    page = all_rows[offset : offset + limit]
    rows = [_row_view(kind, row, with_match=True, resolve_unit=resolve_unit, user=user) for row in page]
    marks = [
        {"origin": row.data.get("origin", ORIGIN_DOCUMENT), "accepted": bool(row.data.get("accepted"))}
        for row in all_rows
    ]
    problems = exists = similar = matched = units_missing = 0
    digest = hashlib.md5(usedforsecurity=False)
    for row, mark in zip(all_rows, marks, strict=True):
        values = row.data.get("values", {})
        if problems_of(kind, values, resolve_unit):
            problems += 1
        match = row.data.get("match")
        if match is not None:
            matched += 1
            exists += match["status"] == "exists"
            similar += bool(match["similar"])
        if kind == REQUEST_TYPE and accepted_row(mark):
            unit = request_apply.unit_of(values, resolve_unit)
            mark["unit"] = unit
            units_missing += unit is None
        digest.update(f"{row.pk}|{mark['accepted']}|{json.dumps(values, sort_keys=True, ensure_ascii=False)}".encode())
    is_open = draft.state == ImportDraft.STATE_REVIEW
    return {
        "import_id": str(draft.import_id),
        "number": draft.number,
        "state": draft.state,
        "reason": draft.reason or None,
        "file_name": draft.file_name,
        "type": {
            "code": kind,
            "proposed": draft.proposed_type_code,
            "confirmed": draft.type_code,
            "options": list(TYPES),
        },
        "header": _header_view(draft.header or {}),
        "recognized_header": draft.recognized_header or {},
        "rows": rows,
        "offset": offset,
        "revision": digest.hexdigest(),
        "counts": {
            "rows": len(all_rows),
            "proposed": sum(1 for mark in marks if mark["origin"] == ORIGIN_PROPOSED and not mark["accepted"]),
            "problems": problems,
            "exists": exists,
            "similar": similar,
            "accepted": sum(1 for mark in marks if accepted_row(mark)),
            "units_missing": units_missing,
            "matched": matched,
        },
        "editable": is_open,
        "can_apply": is_open and _can_apply(draft, kind, marks),
        "request": request_apply.target(draft) if kind == REQUEST_TYPE else None,
        "dictionary": dictionary_view(draft) if kind == DICTIONARY_TYPE else None,
        "applied_at": draft.applied_at,
        "result": draft.result or None,
    }


def dictionary_view(draft: ImportDraft) -> dict:
    """Справочник импорта: вид, его название и столбцы окна — из описания вида (одно на вид), варианты — виды ERP, которые
    можно загрузить файлом. Пока вид не выбран, столбцы — как в файле."""
    from master_data import dictionary_file
    from master_data.dictionaries import _names, specs

    kind = (draft.header or {}).get("dictionary_kind")
    spec = specs().get(kind) if kind else None
    return {
        "kind": spec.kind if spec else None,
        "name": _names(spec.name) if spec else None,
        "columns": dictionary_file.column_names(spec) if spec else [],
        "kinds": [{"kind": s.kind, "name": _names(s.name)} for s in specs().values()],
    }


def set_dictionary_header(import_id: uuid.UUID, kind: str, user=None) -> dict:
    """Вид справочника импорта: из известных видов ERP; смена вида сбрасывает прежнюю проверку только на экране."""
    from master_data.dictionaries import specs

    if kind not in specs():
        raise ReviewError("dictionary_kind_invalid", 422)
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        if effective_type(draft) != DICTIONARY_TYPE:
            raise ReviewError("apply_not_supported", 422)
        draft.header = {**(draft.header or {}), "dictionary_kind": kind}
        draft.save(update_fields=["header", "updated_at"])
    return read(load(import_id), user=user)


# ───────────────────────────── правка ─────────────────────────────


def _clean(values: dict) -> dict:
    if not isinstance(values, dict):
        raise ReviewError("values_invalid", 422)
    cleaned: dict = {}
    for key, value in values.items():
        if not isinstance(key, str) or not key.strip() or len(key) > 80:
            raise ReviewError("values_invalid", 422)
        if value is not None and not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ReviewError("values_invalid", 422)
        cleaned[key] = "" if value is None else value if not isinstance(value, str) else value.strip()[:MAX_VALUE_CHARS]
    return cleaned


def _row(draft: ImportDraft, row_id: uuid.UUID) -> ImportDraftRow:
    row = draft.rows.select_for_update().filter(pk=row_id).first()
    if row is None:
        raise ReviewError("row_not_found", 404)
    return row


def edit_row(import_id: uuid.UUID, row_id: uuid.UUID, values: dict, user=None) -> dict:
    """Правка значений строки на месте: изменённые поля запоминаются (`edited`), строка считается принятой человеком."""
    cleaned = _clean(values)
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        row = _row(draft, row_id)
        current = dict(row.data.get("values", {}))
        before = dict(current)
        changed = [key for key, value in cleaned.items() if current.get(key) != value]
        current.update(cleaned)
        if PRICE_FIELDS["price"] in changed:
            current.pop(PRICE_FROM, None)  # the person has typed the price: nothing left to check
        edited = sorted(set(row.data.get("edited", [])) | set(changed))
        row.data = {
            **row.data,
            "values": current,
            "edited": edited,
            "accepted": row.data.get("accepted") or bool(changed),
        }
        kind = effective_type(draft)
        if kind == PRICE_LIST_TYPE and (
            "match" not in row.data or _match_key(canonical_values(current)) != _match_key(canonical_values(before))
        ):
            row.data["match"] = match_of(kind, canonical_values(current))
        row.save(update_fields=["data"])
        return _row_view(effective_type(draft), row, with_match=True, user=user)


def add_row(import_id: uuid.UUID, values: dict, user=None) -> dict:
    cleaned = _clean(values)
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        last = draft.rows.order_by("-position").values_list("position", flat=True).first() or 0
        if last >= MAX_ROWS:
            raise ReviewError("too_many_rows", 422, limit=MAX_ROWS)
        data = {"origin": ORIGIN_MANUAL, "values": cleaned, "accepted": True}
        if effective_type(draft) == PRICE_LIST_TYPE:
            data["match"] = match_of(PRICE_LIST_TYPE, canonical_values(cleaned))
        row = ImportDraftRow.objects.create(draft=draft, position=last + 1, data=data)
        _recount(draft)
        return _row_view(effective_type(draft), row, with_match=True, user=user)


def delete_row(import_id: uuid.UUID, row_id: uuid.UUID) -> None:
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        _row(draft, row_id).delete()
        _recount(draft)


def accept(import_id: uuid.UUID, row_ids: list[uuid.UUID] | None) -> int:
    """Принять предложения модели: перечисленные строки или все (`None`). Отметка «предложено» остаётся."""
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        rows = draft.rows.select_for_update().filter(data__origin=ORIGIN_PROPOSED)
        if row_ids is not None:
            rows = rows.filter(pk__in=row_ids)
        done = 0
        for row in rows:
            if not row.data.get("accepted"):
                row.data = {**row.data, "accepted": True}
                row.save(update_fields=["data"])
                done += 1
        return done


def _recount(draft: ImportDraft) -> None:
    rows = list(draft.rows.values_list("data", flat=True))
    draft.rows_count = len(rows)
    draft.proposals_count = sum(1 for data in rows if data.get("origin") == ORIGIN_PROPOSED)
    draft.save(update_fields=["rows_count", "proposals_count", "updated_at"])


def confirm_type(import_id: uuid.UUID, type_code: str, user=None) -> dict:
    """Человек выбрал тип. Если строк ещё нет (тип не определился), файл читается заново уже с этим типом."""
    if type_code not in TYPES:
        raise ReviewError("type_invalid", 422)
    reread = False
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        draft.type_code = type_code
        if not draft.rows.exists() and draft.reason in ("", REASON_TYPE_UNKNOWN):
            draft.type_hint, draft.state, reread = type_code, ImportDraft.STATE_PARSING, True
            draft.reason = ""
        draft.save()
        if reread:
            from . import imports

            transaction.on_commit(lambda: imports.enqueue_parse(draft.import_id))
    return read(load(import_id), user=user)


def start_manual(import_id: uuid.UUID, type_code: str, user=None) -> dict:
    """«Ввести строки вручную»: импорт «Не прочитан» (строк не нашлось, тип не определился, модель недоступна) становится
    «Ждёт проверки» с пустой таблицей выбранного типа — человек добавляет строки сам, дальше всё как у прочитанного
    файла. Тупика нет: оригинал остаётся рядом. Повтор по уже открытому окну ничего не меняет; завершённый и
    отменённый импорт не открывается."""
    if type_code not in TYPES:
        raise ReviewError("type_invalid", 422)
    with transaction.atomic():
        draft = _load_locked(import_id)
        if draft.state == ImportDraft.STATE_UNREADABLE:
            from integration.bus import get_bus

            from .imports import PARSED_EVENT

            draft.type_code, draft.state, draft.reason = type_code, ImportDraft.STATE_REVIEW, ""
            draft.save()
            get_bus().publish(
                PARSED_EVENT,
                {
                    "import_id": str(import_id),
                    "part_id": None,
                    "state": ImportDraft.STATE_REVIEW,
                    "proposed_type_code": type_code,
                    "rows_count": draft.rows.count(),
                    "proposals_count": 0,
                    "reason": None,
                },
                subject=str(import_id),
            )
        else:
            _need_open(draft)
    return read(load(import_id), user=user)


def set_header(
    import_id: uuid.UUID,
    supplier_company_id: int | None,
    valid_from: date | None,
    valid_until: date | None,
    user=None,
):
    from catalog.services import offer_validity_error

    error = offer_validity_error(
        valid_from.isoformat() if valid_from else None, valid_until.isoformat() if valid_until else None
    )
    if error:
        raise ReviewError(error, 422)
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        draft.header = {
            "supplier_company_id": supplier_company_id,
            "valid_from": valid_from.isoformat() if valid_from else None,
            "valid_until": valid_until.isoformat() if valid_until else None,
        }
        draft.save(update_fields=["header", "updated_at"])
    return read(load(import_id), user=user)


def set_request_header(import_id: uuid.UUID, changes: dict, user=None) -> dict:
    """Шапка заявки: компания и человек выбираются из записей, срок «Нужно к» принимается человеком. Ключ, которого нет в
    `changes`, остаётся как был. Человек должен быть из этой компании; смена компании сбрасывает выбранного человека."""
    from parties.models import Company

    company_id = changes.get("company_id")
    if company_id is not None and not Company.objects.filter(pk=company_id, archived_at__isnull=True).exists():
        raise ReviewError("company_not_found", 404)
    with transaction.atomic():
        draft = _load_locked(import_id)
        _need_open(draft)
        header = dict(draft.header or {})
        if "company_id" in changes:
            contact_id = changes.get("contact_id")
            if contact_id is not None:
                owned = (
                    company_id is not None
                    and Company.objects.get(pk=company_id)
                    .contacts.filter(pk=contact_id, archived_at__isnull=True)
                    .exists()
                )
                if not owned:
                    raise ReviewError("contact_not_found", 404)
            header["company_id"], header["contact_id"] = company_id, contact_id
        if "needed_by" in changes:
            header["needed_by"] = changes["needed_by"].isoformat() if changes["needed_by"] else None
        draft.header = header
        draft.save(update_fields=["header", "updated_at"])
    return read(load(import_id), user=user)


# ───────────────────────────── применение и отмена ─────────────────────────────


def apply(import_id: uuid.UUID, user, *, resolve_supplier: Callable[[dict], dict] | None = None, progress=None) -> dict:
    """«Создать карточки и цены»: строки черновика → прайс с началом `import`. Повтор отдаёт прежний итог, а не вторые
    карточки. `resolve_supplier(header)` — проверка поставщика вызывающим (`_resolve_supplier` вьюхи); нужна только прайсу,
    заявке поставщик не нужен — у неё свой контрагент."""
    from sourcing.catalog_import import run_catalog_import_frame

    with transaction.atomic():
        draft = _load_locked(import_id)
        if draft.state == ImportDraft.STATE_APPLIED:
            return draft.result
        _need_open(draft)
        if effective_type(draft) == REQUEST_TYPE:
            return _apply_request(draft, user)
        if effective_type(draft) == DICTIONARY_TYPE:
            return _apply_dictionary(draft, user)
        if effective_type(draft) != PRICE_LIST_TYPE or resolve_supplier is None:
            raise ReviewError("apply_not_supported", type=effective_type(draft))
        supplier = resolve_supplier(draft.header or {})
        # В базу — только принятое; непринятые предложения модели не сохраняются (ADR-0034 §3).
        rows = [canonical_values(row.data.get("values", {})) for row in draft.rows.all() if accepted_row(row.data)]
        if not rows:
            raise ReviewError("no_rows", 422)
        header = draft.header or {}
        result = run_catalog_import_frame(
            pd.DataFrame(rows, dtype=object).fillna(""),
            **supplier,
            valid_from=header.get("valid_from"),
            valid_until=header.get("valid_until"),
            actor_id=user.pk,
            import_id=str(draft.import_id),
            progress_callback=progress,
            row_notes=True,
            applied_author_ref=draft.author_ref if draft.author_kind == "employee" else None,
        )
        draft.state, draft.type_code, draft.result = ImportDraft.STATE_APPLIED, PRICE_LIST_TYPE, result
        draft.applied_at = timezone.now()
        draft.save()
        return result


def check(import_id: uuid.UUID, user, *, resolve_supplier: Callable[[dict], dict], progress=None) -> dict:
    """«Проверить» до записи: те же принятые строки через тот же движок в тестовом прогоне (`dry_run`, откат). Итог —
    отчёт движка и причины по строкам окна: `rows[{row_id, errors, warnings}]`; ошибочные строки при применении
    пропускаются, остальные применяются. Ничего не пишет: ни карточек, ни цен, ни состояния черновика."""
    from sourcing.catalog_import import run_catalog_import_frame

    draft = load(import_id)
    _need_open(draft)
    if effective_type(draft) == DICTIONARY_TYPE:
        return _check_dictionary(draft, progress)
    if effective_type(draft) != PRICE_LIST_TYPE:
        raise ReviewError("check_not_supported", type=effective_type(draft))
    supplier = resolve_supplier(draft.header or {})
    # Подбор «Похоже» у строк, где его ещё нет: одна фоновая задача на импорт (та же, что при разборе и чтении окна);
    # у проверки свой счётчик хода — он идёт от нуля до числа принятых строк и не смешивается с подбором.
    from .import_jobs import ensure_matches

    all_rows = list(draft.rows.all())
    if any("match" not in row.data for row in all_rows):
        ensure_matches(import_id)
    accepted = [row for row in all_rows if accepted_row(row.data)]
    if not accepted:
        raise ReviewError("no_rows", 422)
    header = draft.header or {}
    report = run_catalog_import_frame(
        pd.DataFrame([canonical_values(row.data.get("values", {})) for row in accepted], dtype=object).fillna(""),
        **supplier,
        dry_run=True,
        progress_callback=progress,
        row_notes=True,
        valid_from=header.get("valid_from"),
        valid_until=header.get("valid_until"),
        actor_id=user.pk,
    )
    notes: dict[int, dict[str, list[str]]] = {}
    for kind in ("errors", "warnings"):
        for item in report.get(kind) or []:
            index = int(item["row"]) - 2  # номер строки движка: +1 шапка, +1 счёт с единицы
            if 0 <= index < len(accepted):
                notes.setdefault(index, {"errors": [], "warnings": []})[kind].append(
                    _window_row_note(str(item["message"]), accepted)
                )
    rows = [
        {"row_id": str(accepted[index].pk), "errors": found["errors"], "warnings": found["warnings"]}
        for index, found in sorted(notes.items())
    ]
    return {"report": report, "rows": rows}


def _dictionary_plans(draft: ImportDraft):
    """План записи справочника по принятым строкам черновика; вид — из шапки (нет — `dictionary_kind_required`)."""
    from master_data import dictionary_file
    from master_data.dictionaries import specs

    kind = (draft.header or {}).get("dictionary_kind")
    spec = specs().get(kind) if kind else None
    if spec is None:
        raise ReviewError("dictionary_kind_required", 422)
    rows = [
        {"line": row.data.get("line") or row.position + 1, "values": row.data.get("values", {})}
        for row in draft.rows.all()
        if accepted_row(row.data)
    ]
    if not rows:
        raise ReviewError("no_rows", 422)
    try:
        return spec, dictionary_file.plan_for(spec, rows)
    except dictionary_file.FileProblemError as exc:
        raise ReviewError(exc.reason, 422, detail=exc.detail) from exc


def _check_dictionary(draft: ImportDraft, progress=None) -> dict:
    """«Проверить» справочник до записи: добавится, изменится, без изменений, ошибки и «было → стало»; ничего не пишет."""
    from master_data import dictionary_file

    spec, plans = _dictionary_plans(draft)
    if progress is not None:
        progress(len(plans), len(plans))
    return {"report": dictionary_file.report(spec.kind, plans), "rows": []}


@transaction.atomic
def _apply_dictionary(draft: ImportDraft, user) -> dict:
    """Справочник одной транзакцией: ошибка в любой строке — не записано ничего. У записанных полей в журнале происхождения
    номер импорта. Итог события `erp.import.applied` — без списка записей (виды записей события — карточки, цены, строки
    заявки): реестр EDS получает «Завершён»."""
    from master_data import dictionary_file

    spec, plans = _dictionary_plans(draft)
    failed = [p for p in plans if p.action == "error"]
    if failed:
        raise ReviewError("dictionary_errors", 422, failed=len(failed))
    try:
        dictionary_file.write(spec, plans, import_id=draft.import_id, user=user)
    except dictionary_file.ApplyError as exc:
        raise ReviewError("dictionary_rejected", 422, line=exc.line, reason=exc.reason, field=exc.field) from exc
    result = dictionary_file.report(spec.kind, plans)
    draft.state, draft.type_code, draft.result = ImportDraft.STATE_APPLIED, DICTIONARY_TYPE, result
    draft.applied_at = timezone.now()
    draft.save()
    from integration.bus import get_bus

    from .import_applied import APPLIED_EVENT

    get_bus().publish(
        APPLIED_EVENT,
        {
            "import_id": str(draft.import_id),
            "part_id": None,
            "author_ref": draft.author_ref if draft.author_kind == "employee" else None,
            "type_code": DICTIONARY_TYPE,
            "records": [],
            "totals": [],
        },
        subject=str(draft.import_id),
    )
    return result


def _window_row_note(message: str, accepted: list[ImportDraftRow]) -> str:
    """«Повтор строки» называет строку окна (её номер на экране), а не номер строки файла движка."""
    code, _, first = message.partition(":")
    if code == "DUPLICATE_ROW" and first.isdigit() and 0 <= int(first) - 2 < len(accepted):
        return f"{code}:{accepted[int(first) - 2].position}"
    return message


def _apply_request(draft: ImportDraft, user) -> dict:
    if any(not accepted_row(row.data) for row in draft.rows.all()):
        raise ReviewError("proposals_unaccepted", 422)
    rows = [row for row in draft.rows.all() if accepted_row(row.data)]
    if not rows:
        raise ReviewError("no_rows", 422)
    result = request_apply.apply(draft.import_id, user, draft, rows)
    draft.state, draft.type_code, draft.result = ImportDraft.STATE_APPLIED, REQUEST_TYPE, result
    draft.applied_at = timezone.now()
    draft.save()
    return result


def created_by(import_id) -> tuple[list, list]:
    """Цены и карточки, началом которых служит этот импорт (обновлённые чужие записи сюда не входят)."""
    from catalog.models import Product, SupplierOffer

    origin = {"origin_kind": "import", "origin_ref__import_id": str(import_id)}
    return list(SupplierOffer.objects.filter(**origin)), list(Product.objects.filter(**origin))


#: Вид использования для связей, у которых он уже есть в контракте; остальные — `card_link` с таблицей связи.
_USAGE_KINDS = {"sales.quoteitem": "quote_line", "supply.supplierorderline": "supplier_order_line"}


def _links_of(product, own_offer_ids: list[int]) -> list[tuple[str, int]]:
    """Все записи, ссылающиеся на карточку (прямые и обратные связи модели), кроме цен самого импорта: `(модель, число)`.
    Перечень берётся из реестра моделей, а не из списка «известных мест»: новая связь закрывает отмену сама."""
    from catalog.models import SupplierOffer

    found: list[tuple[str, int]] = []
    for relation in product._meta.get_fields(include_hidden=True):
        if not (relation.auto_created and not relation.concrete and relation.is_relation):
            continue
        if not (relation.one_to_many or relation.one_to_one or relation.many_to_many):
            continue
        model = relation.related_model
        if any(field.name == "pgh_id" for field in model._meta.concrete_fields):
            continue  # журнал изменений (pghistory) не использование: он удаляется вместе с записью
        query = model._base_manager.filter(**{relation.field.name: product})
        if model is SupplierOffer:
            query = query.exclude(pk__in=own_offer_ids)
        count = query.count()
        if count:
            found.append((model._meta.label_lower, count))
    return found


def usages(import_id) -> list[dict]:
    """Где использовано созданное импортом: строки КП и заказов поставщику по ценам, опубликованные карточки и любые
    другие связи карточки (чужие цены, склад, заявки, расчёт, отзывы, файлы); цены самого импорта не в счёт."""
    offers, products = created_by(import_id)
    own = [offer.pk for offer in offers]
    found: list[dict] = []
    for offer in offers:
        for kind, count in (
            ("quote_line", offer.quote_items.count()),
            ("supplier_order_line", offer.order_lines.count()),
        ):
            if count:
                found.append({"kind": kind, "price_id": offer.pk, "product_id": offer.product_id, "count": count})
    for product in products:
        if product.status_id and product.status.code != "DRAFT":
            found.append({"kind": "published_card", "product_id": product.pk, "count": 1})
        for label, count in _links_of(product, own):
            kind = _USAGE_KINDS.get(label, "card_link")
            if kind != "card_link" and any(f["kind"] == kind and f["product_id"] == product.pk for f in found):
                continue  # строки КП и заказов уже названы по цене
            found.append({"kind": kind, "product_id": product.pk, "count": count, "model": label})
    return found


def cancel(import_id: uuid.UUID, user=None, *, may_cancel_applied: bool) -> dict:
    """Отмена: пока созданное не использовано, цены и черновики карточек импорта удаляются, запись об импорте остаётся
    (журнал происхождения не стирается — он только дополняется). Использовано — отказ со списком мест. `user` — кто
    отменил: событие сообщает его реестру EDS, там это запись журнала «кто и когда». `may_cancel_applied` — право на
    отмену применённого прайса; состояние и тип перечитываются под блокировкой, а не берутся из проверки до неё."""
    with transaction.atomic():
        draft = _load_locked(import_id)
        if draft.state == ImportDraft.STATE_CANCELLED:
            return read(draft, user=user)
        if (
            draft.state == ImportDraft.STATE_APPLIED
            and effective_type(draft) == PRICE_LIST_TYPE
            and not may_cancel_applied
        ):
            raise ReviewError("ROLE_NOT_PERMITTED", 403)
        if draft.state == ImportDraft.STATE_PARSING:
            raise ReviewError("import_parsing", state=draft.state)
        if draft.state == ImportDraft.STATE_APPLIED and draft.type_code == REQUEST_TYPE:
            # созданная заявка уже живёт своей жизнью (расчёт, письма): её не удаляют отменой импорта
            raise ReviewError("cancel_not_supported", type=REQUEST_TYPE)
        if draft.state == ImportDraft.STATE_APPLIED and draft.type_code == DICTIONARY_TYPE:
            # записанные значения справочника отменой импорта не убрать: меняют их в самом справочнике
            raise ReviewError("cancel_not_supported", type=DICTIONARY_TYPE)
        used = usages(import_id)
        if used:
            raise ReviewError("import_in_use", used=used)
        offers, products = created_by(import_id)
        removed = [("supplier_price", str(offer.pk)) for offer in offers]
        removed += [("catalog_item", str(product.pk)) for product in products]
        for offer in offers:
            offer.delete()
        for product in products:
            product.delete()
        draft.state = ImportDraft.STATE_CANCELLED
        draft.save(update_fields=["state", "updated_at"])
        # Реестр EDS узнаёт об отмене по событию: «Отменён» и без ссылок «Создано» на удалённые записи (ADR-0034 §2).
        publish_cancelled(
            import_id,
            author_ref=draft.author_ref if draft.author_kind == "employee" else None,
            cancelled_by=crm_user_id_of(user) if user is not None else None,
            removed=removed,
        )
    return read(draft, user=user)
