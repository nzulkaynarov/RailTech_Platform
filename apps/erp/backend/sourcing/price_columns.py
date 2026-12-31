"""Price list header → logical field, for the three template languages and usual English supplier layouts.

The rule of the module: **a column the plain substring parser (`COLUMN_ALIASES`) chose is never taken from its field**
— a file that loaded before loads the same way. Everything newer only fills fields that parser left empty. Two
exceptions, where its choice was never usable: a price header taken as the unit of measure ("Unit Price"), and a brand
or supplier header taken as the name while the file has a goods-description column.

A file in which the plain parser finds no name column was rejected before, so there the newer rules decide alone:
exact template headers, English word patterns, exclusions, then `_NAME_FALLBACKS`.
"""

import re

from .price_values import price_per_quantity

LANGUAGES = ("ru", "uz", "en")

#: Template columns, in file order. Headers of every language are recognised whoever uploads the file.
FIELDS = (
    "name",
    "brand",
    "mpn",
    "gost",
    "supplier_sku",
    "description",
    "category",
    "hs_code",
    "domain_type",
    "uom",
    "price",
    "currency",
    "stock",
    "lead",
    "moq",
    "valid_from",
    "valid_until",
)

TEMPLATE_HEADERS = {
    "ru": (
        "Наименование",
        "Бренд",
        "Артикул производителя",
        "ГОСТ / Чертёж",
        "Артикул поставщика",
        "Описание",
        "Категория",
        "Код ТН ВЭД",
        "Направление",
        "Ед. изм.",
        "Цена",
        "Валюта",
        "Наличие",
        "Срок поставки",
        "Мин. заказ",
        "Действует с",
        "Действует до",
    ),
    "uz": (
        "Nomi",
        "Brend",
        "Işlab çiqaruvçi artikuli",
        "GOST / Çizma",
        "Yetkazib beruvçi artikuli",
        "Tavsif",
        "Turkum",
        "TN VED kodi",
        "Yönaliş",
        "Ölçov birligi",
        "Narx",
        "Valyuta",
        "Mavjudligi",
        "Yetkazib beriş muddati",
        "Minimal buyurtma",
        "Amal qiladi (dan)",
        "Amal qiladi (gaça)",
    ),
    "en": (
        "Name",
        "Brand",
        "Manufacturer part number",
        "GOST / Drawing",
        "Supplier SKU",
        "Description",
        "Category",
        "HS code",
        "Direction",
        "Unit",
        "Price",
        "Currency",
        "Availability",
        "Delivery time",
        "Minimum order",
        "Valid from",
        "Valid until",
    ),
}

# Logical field -> substring aliases (matched against lower-cased headers).
# Order matters: more specific fields claim their column before generic ones
# (e.g. "артикул производителя" is taken by `mpn`, leaving bare "артикул" for
# `supplier_sku`).
# NOTE: resolution order matters — the more specific identifier columns (mpn,
# gost, supplier_sku) claim their column BEFORE `brand`, because the brand alias
# "производитель" is a substring of "артикул производителя" (MPN) and would
# otherwise steal it.
COLUMN_ALIASES = {
    # `category` стоит ПЕРВЫМ намеренно. Алиас «категор» не встречается ни в одном заголовке
    # остальных полей, так что ничего у них он не отнимает; зато заголовок «Категория товара»
    # иначе достался бы полю `name` (у него алиас «товар»), и карточки назвались бы категориями.
    "category": ["категор", "category"],
    "name": ["name", "наименование", "товар", "название", "изделие"],
    "mpn": ["артикул производителя", "mpn", "part number", "part_no", "заводской", "номер детали"],
    "gost": ["гост", "gost", "чертеж", "drawing"],
    "supplier_sku": ["артикул поставщика", "supplier sku", "ваш артикул", "артикул продавца", "артикул"],
    "brand": ["бренд", "brand", "производитель", "manufacturer", "марка"],
    "description": ["описание", "desc", "примечание"],
    "uom": ["ед", "изм", "uom", "unit"],
    "price": ["цена", "price", "стоимость"],
    "currency": ["валюта", "currency"],
    "stock": ["наличие", "склад", "stock"],
    "lead": ["срок", "lead", "поставк"],
    "moq": ["мин", "moq", "минимальн"],
    # Остальные новинки — в САМОМ КОНЦЕ: так они могут занять только колонку, которую не
    # забрал никто до них, и разбор существующих файлов не меняется. Алиасы узкие осознанно:
    # общее «код» отобрало бы у артикула «Код поставщика», а «направление» безопасно только
    # целиком — с «наименованием» оно не пересекается ни одной подстрокой.
    "hs_code": ["тн вэд", "тнвэд", "тн-вэд", "hs code", "hs_code", "hs-code", "hscode"],
    "domain_type": ["направление", "домен", "domain"],
    # CAT-1: срок действия цены построчно (по желанию; на весь файл — поле формы).
    "valid_from": ["действует с", "valid from"],
    "valid_until": ["действует до", "valid until", "valid to"],
}

_PART_NO = r"part\s*(?:no\b|no\.|number\b|num\b|#)"

# No bare "pn": next to "DN" it is the nominal pressure of a valve, not a part number.
_PATTERNS = {
    "mpn": rf"\b{_PART_NO}|\bp\s*/\s*n\b",
    "supplier_sku": rf"\b(?:supplier|vendor|seller)(?:'s)?\s*(?:{_PART_NO}|sku\b|code\b|item\s*(?:no\b|code\b))|\bsku\b",
    "brand": r"\bmake\b",
    "stock": r"\bavailability\b",
    "lead": r"\bdelivery\b",
    "moq": r"\bmin(?:imum|\.)?\s*(?:order|qty|quantity)",
    "hs_code": r"\bhsn?\b",
}

#: Headers a field never takes through the newer rules.
_EXCLUDE = {
    "name": r"\b(?:brand|make|maker|manufacturer|supplier|vendor|category|currency)\b",
    "mpn": r"\b(?:supplier|vendor|seller|our|your)\b",
    # "Unit Price" is a price, "Unit Weight" is not a unit of measure
    "uom": r"\b(?:price|rate|cost|value|amount|weight)\b",
    # A total is not a unit price
    "price": r"\b(?:total|amount|extended)\b",
    "stock": r"\bstock\s*(?:no\b|no\.|number\b|code\b)",
    "lead": r"\b(?:terms?|basis|address|place|charges?|cost|price)\b",
}

#: A price column that only mentions these ("Price (incl. delivery)") is taken when there is no other price column.
_LAST_CHOICE_PRICE = r"\b(?:currency|delivery|freight|shipping)\b"

#: A unit price wins over any other price column.
_UNIT_PRICE = r"\bunit\s*(?:price|rate|cost)\b|\b(?:price|rate)\s*(?:per|/)\s*(?:unit|pc|piece|each)\b"

#: A total of the line, never the price of one while a unit-price column exists.
_TOTAL = r"\b(?:total|amount|extended|summa|jami)\b|сумм|итог|всего"

#: "Rate" is a price only as a header of these words: a GST, VAT, flow, discount or exchange rate is not.
_RATE_WORDS = frozenset("rate unit cost per piece pc pcs each nos net basic in usd eur rub uzs cny gbp inr".split())

#: Whole headers (parentheses dropped) that describe the goods.
_DESCRIPTIVE_NAMES = (
    "item description",
    "description of goods",
    "description of item",
    "goods description",
    "product description",
    "material description",
)
#: Headers that name a company or a brand, never the goods.
_NOT_GOODS_NAMES = ("brand name", "manufacturer name", "maker name", "make name", "supplier name", "vendor name")
#: Names of the goods when there is no name column, best first.
_NAME_FALLBACKS = (*_DESCRIPTIVE_NAMES, "product", "item", "description")


def _words(column: str) -> str:
    return re.sub(r"[\s_]+", " ", column).strip()


def _bare(column: str) -> str:
    return _words(re.sub(r"\([^)]*\)", " ", column)).strip(" .:*")


def _is_rate(column: str) -> bool:
    words = set(re.findall(r"[^\W\d_]+", _words(column)))
    return words <= _RATE_WORDS and ("rate" in words or {"unit", "cost"} <= words)


def _is_price_header(column: str) -> bool:
    return bool(re.search(r"\bprice\b", _words(column))) or _is_rate(column)


def _matches(logical: str, column: str, columns) -> bool:
    text = _words(column)
    excluded = _EXCLUDE.get(logical)
    if excluded and re.search(excluded, text):
        return False
    if any(alias in column for alias in COLUMN_ALIASES[logical]):
        return True
    if logical == "price":
        return _is_rate(column) and not any(re.search(r"price|цена|стоимость|narx", other) for other in columns)
    pattern = _PATTERNS.get(logical)
    return bool(pattern and re.search(pattern, text))


def may_name_the_goods(column: str) -> bool:
    """A header whose cells decide whether it names the goods (a counter of numbers does not)."""
    return _bare(column) in _NAME_FALLBACKS


def numbers_only(values) -> bool:
    filled = [str(value).strip() for value in values if str(value).strip().lower() not in ("", "nan", "none")]
    return bool(filled) and all(re.fullmatch(r"\d+(?:\.0*)?\.?", value) for value in filled)


def _plain(columns) -> dict:
    """The parser as it was: substrings, in `COLUMN_ALIASES` order, each column claimed once."""
    resolved, claimed = {}, set()
    for logical, aliases in COLUMN_ALIASES.items():
        found = next((c for c in columns if c not in claimed and any(alias in c for alias in aliases)), None)
        resolved[logical] = found
        if found is not None:
            claimed.add(found)
    return resolved


def _exact_template(columns, resolved: dict) -> None:
    by_header = {
        header.lower(): logical
        for language in ("en", "uz")
        for logical, header in zip(FIELDS, TEMPLATE_HEADERS[language])
    }
    for column in columns:
        logical = by_header.get(_words(column))
        if logical and resolved.get(logical) is None and column not in resolved.values():
            resolved[logical] = column


def _goods_name(columns, resolved: dict, wanted_headers, values_of):
    """The first column of `wanted_headers` that is free or only taken as a description, and holds more than numbers."""
    claimed = {column for logical, column in resolved.items() if column and logical != "description"}
    for wanted in wanted_headers:
        for column in columns:
            if column in claimed or _bare(column) != wanted:
                continue
            if values_of is None or not numbers_only(values_of(column)):
                return column
    return None


def _take_name(resolved: dict, column: str) -> None:
    if resolved.get("description") == column:
        resolved["description"] = None
    resolved["name"] = column


def _price_order(column: str) -> tuple:
    """Sort key: a unit price first, a "delivery price" last."""
    return bool(re.search(_LAST_CHOICE_PRICE, _words(column))), not re.search(_UNIT_PRICE, _words(column))


def _is_total(column: str) -> bool:
    text = _words(column)
    return bool(re.search(_TOTAL, text)) and not re.search(_UNIT_PRICE, text)


def _not_a_unit_price(column: str) -> bool:
    return _is_total(column) or price_per_quantity(column) is not None


def _prefer_unit_price(columns, resolved: dict) -> None:
    """A total, or a price of many pieces, gives way to a unit-price column: written as the price of one it is silently
    wrong. With no other price column it stays."""
    chosen = resolved["price"]
    if not chosen or not _not_a_unit_price(chosen):
        return
    better = sorted(
        (
            c
            for c in columns
            if c not in resolved.values()
            and (re.search(r"price|цена|стоимость|narx", c) or re.search(_UNIT_PRICE, _words(c)) or _is_rate(c))
            and not _not_a_unit_price(c)
            and not re.search(_LAST_CHOICE_PRICE, _words(c))
        ),
        key=_price_order,
    )
    if better:
        resolved["price"] = better[0]


def _fill(columns, resolved: dict, logical: str) -> None:
    free = [column for column in columns if column not in resolved.values()]
    if logical == "price":
        free.sort(key=_price_order)  # stable
    resolved[logical] = next((column for column in free if _matches(logical, column, columns)), None)


def resolve_columns(columns, values_of=None) -> dict:
    """Map each logical field to an actual column (lower-cased headers), claiming each column once.

    `values_of(column)` gives the column's cells; without it a name fallback trusts the header.
    """
    resolved = _plain(columns)
    if resolved["name"] is None:
        resolved = dict.fromkeys(COLUMN_ALIASES)
        _exact_template(columns, resolved)
    else:
        # A price header read as the unit of measure ("unit price" holds "unit") is the supplier's price.
        unit = resolved["uom"]
        if unit and _is_price_header(unit):
            resolved["uom"] = None
            price = resolved["price"]
            if price is None or _is_total(price):
                resolved["price"] = unit
        name = resolved["name"]
        if re.search(_EXCLUDE["name"], _words(name)):
            wanted = _NAME_FALLBACKS if _bare(name) in _NOT_GOODS_NAMES else _DESCRIPTIVE_NAMES
            goods = _goods_name(columns, resolved, wanted, values_of)
            if goods:
                _take_name(resolved, goods)
        _exact_template(columns, resolved)
    for logical in COLUMN_ALIASES:
        if resolved.get(logical) is None:
            _fill(columns, resolved, logical)
            if logical == "name" and resolved[logical] is None:
                goods = _goods_name(columns, resolved, _NAME_FALLBACKS, values_of)
                if goods:
                    _take_name(resolved, goods)
    _prefer_unit_price(columns, resolved)
    return resolved
