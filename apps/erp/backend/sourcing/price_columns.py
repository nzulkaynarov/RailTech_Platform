"""Price list header → logical field, for the three template languages and usual English supplier layouts.

Resolution, in this order:
1. exact template headers in English and Uzbek (`TEMPLATE_HEADERS`);
2. per field, in `COLUMN_ALIASES` order: Russian / legacy substrings, then English word patterns; a field skips the
   headers listed in `_EXCLUDE` (Latin words only, so Russian files resolve as they always did);
3. `name` alone has a last fallback (`_NAME_FALLBACKS`) used when no header is recognised as a name.
"""

import re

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

_PATTERNS = {
    "mpn": rf"\b{_PART_NO}|\bp\s*/\s*n\b|\bpn\b",
    "supplier_sku": rf"\b(?:supplier|vendor|seller)(?:'s)?\s*(?:{_PART_NO}|sku\b|code\b|item\s*(?:no\b|code\b))|\bsku\b",
    "brand": r"\bmake\b",
    "price": r"\brate\b|\bunit\s*cost\b",
    "stock": r"\bavailability\b",
    "lead": r"\bdelivery\b",
    "moq": r"\bmin(?:imum|\.)?\s*(?:order|qty|quantity)",
    "hs_code": r"\bhsn?\b",
}

_EXCLUDE = {
    "name": r"\b(?:brand|make|maker|manufacturer|supplier|vendor|category|currency)\b",
    "mpn": r"\b(?:supplier|vendor|seller|our|your)\b",
    # "Unit Price" is a price, "Unit Weight" is not a unit of measure
    "uom": r"\b(?:price|rate|cost|value|amount|weight)\b",
    # A total is not a unit price
    "price": r"\b(?:total|amount|extended|currency|delivery|freight|shipping)\b",
    "stock": r"\bstock\s*(?:no\b|no\.|number\b|code\b)",
    "lead": r"\b(?:terms?|basis|address|place|charges?|cost|price)\b",
}

#: A unit price wins over any other price column.
_UNIT_PRICE = r"\bunit\s*(?:price|rate|cost)\b|\b(?:price|rate)\s*(?:per|/)\s*(?:unit|pc|piece|each)\b"

#: Whole headers (parentheses dropped) that name the goods when there is no name column, best first.
_NAME_FALLBACKS = (
    "item description",
    "description of goods",
    "description of item",
    "goods description",
    "product description",
    "material description",
    "product",
    "item",
)


def _words(column: str) -> str:
    return re.sub(r"[\s_]+", " ", column).strip()


def _bare(column: str) -> str:
    return _words(re.sub(r"\([^)]*\)", " ", column)).strip(" .:*")


def _matches(logical: str, column: str) -> bool:
    text = _words(column)
    excluded = _EXCLUDE.get(logical)
    if excluded and re.search(excluded, text):
        return False
    if any(alias in column for alias in COLUMN_ALIASES[logical]):
        return True
    pattern = _PATTERNS.get(logical)
    return bool(pattern and re.search(pattern, text))


def _numbers_only(values) -> bool:
    filled = [str(value).strip() for value in values if str(value).strip().lower() not in ("", "nan", "none")]
    return bool(filled) and all(re.fullmatch(r"\d+(?:\.0*)?\.?", value) for value in filled)


def _name_fallback(columns, claimed: set, values_of):
    """ "Item Description" and the like; an "Item" column of bare numbers is a row counter, then "Description" is it."""
    rejected = False
    for wanted in _NAME_FALLBACKS:
        for column in columns:
            if column in claimed or _bare(column) != wanted:
                continue
            if values_of is not None and _numbers_only(values_of(column)):
                rejected = True
                continue
            return column
    if rejected:
        return next((column for column in columns if _bare(column) == "description"), None)
    return None


def _exact_template(columns) -> dict:
    by_header = {
        header.lower(): logical
        for language in ("en", "uz")
        for logical, header in zip(FIELDS, TEMPLATE_HEADERS[language])
    }
    found: dict = {}
    for column in columns:
        logical = by_header.get(_words(column))
        if logical and logical not in found:
            found[logical] = column
    return found


def resolve_columns(columns, values_of=None) -> dict:
    """Map each logical field to an actual column (lower-cased headers), claiming each column once.

    `values_of(column)` gives the column's cells; without it the name fallback trusts the header.
    """
    resolved = _exact_template(columns)
    if any(re.search(_UNIT_PRICE, _words(column)) for column in columns):
        resolved.pop("price", None)  # "Price" next to "Unit Price": the unit price is the price
    claimed = set(resolved.values())
    for logical in COLUMN_ALIASES:
        if logical in resolved:
            continue
        free = [column for column in columns if column not in claimed]
        if logical == "price":
            free.sort(key=lambda column: not re.search(_UNIT_PRICE, _words(column)))  # stable: unit price first
        found = next((column for column in free if _matches(logical, column)), None)
        if found is None and logical == "name":
            found = _name_fallback(columns, claimed, values_of)
        resolved[logical] = found
        if logical == "name" and found is not None and resolved.get("description") == found:
            del resolved["description"]  # the exact "Description" header turned out to be the name
        if found is not None:
            claimed.add(found)
    return resolved
