"""Which column of a price list is the price of ONE unit.

A price is written only when that is clear: a silent wrong price is worse than a refusal. Every money-like header
gets one class:

- UNIT — an exact template header, or a price word with neutral qualifiers only (per unit, currency, VAT, a date);
- NOT_UNIT — a total, a delivery or freight price, an old price, a column of price units or price currency;
- QUANTITY — a price of several units ("per 100", "за тыс. шт", "за упаковку");
- OTHER — a price word with words the module does not know ("Цена дилерская", "FOB price", "Стоимость").
"""

import re

from .price_values import header_currencies, price_per_quantity, strip_dates

UNIT, NOT_UNIT, QUANTITY, OTHER, ATTRIBUTE = "unit", "not_unit", "quantity", "other", "attribute"

#: The price header of each template language.
TEMPLATE_PRICE_HEADERS = ("цена", "narx", "price")

_PRICE_WORD = r"price|цена|стоимост|\bnarxi?|\bunit\s*cost\b"
#: "Rate" is a price only as a header of these words, and only when no column says price.
_RATE_WORDS = frozenset("rate unit cost per piece pc pcs each nos net basic in usd eur rub uzs cny gbp inr".split())
_TOTAL = r"\b(?:total|amount|extended|summa|jami|umumiy)\b|\bсумм|итог|всего|\bобщ(?:ая|ей|ий|ую)\b"
_QUANTITY_COLUMN = r"\bqty\b|quantity|кол-?во|количеств|weight|\bвес\b|miqdor"
#: A validity or a date of a price is not a price.
_NOT_MONEY = r"valid|\bdate\b|действует\s+(?:с|до)\b|\bсрок\b|\bдата\b"
#: A column that says in what the price is counted, not how much it is.
_ATTRIBUTE = (
    r"\bprice\s+(?:unit|currency|uom)\b|(?:единица|валюта)\s+цены|ед(?:иница|\.)?\s*измерения\s+цены"
    r"|\bnarx\s*(?:birligi|valyutasi)"
)
_OLD = r"\bold\b|previous|\bprior\b|стар(?:ая|ой)\b|прежн|предыдущ|\beski\b|avvalgi"
_DELIVERY = r"доставк|перевозк|delivery|freight|shipping|yetkaz"
#: "Price incl. delivery" is a price of the goods with delivery in it, not the price of delivering.
_WITH_DELIVERY = (
    r"(?:\bincl\.?|\bincluding\b|\binclusive\b|\bwith\b|\bс\b|включая|уч[её]том)\W*(?:of\s+)?(?:the\s+)?"
    r"(?:доставк|delivery|freight|shipping)"
)
_NEUTRAL = frozenset(
    (
        "за ед единицу единицы изм шт штуку одну на от "
        "unit each per pc pcs piece in "
        "birlik dona uchun bir narxi "
        "ндс с без учетом учётом включая vat gst tax incl including excl excluding inclusive without with qqs bilan siz "
        "sum сум"
    ).split()
)


def words(column: str) -> str:
    return re.sub(r"[\s_]+", " ", column).strip()


def _is_rate(text: str) -> bool:
    found = set(re.findall(r"[^\W\d_]+", text))
    return found <= _RATE_WORDS and ("rate" in found or {"unit", "cost"} <= found)


def _class_of(text: str, rate_counts: bool) -> str | None:
    if text in TEMPLATE_PRICE_HEADERS:
        return UNIT
    if re.search(_ATTRIBUTE, text):
        return ATTRIBUTE
    priced = bool(re.search(_PRICE_WORD, text)) or (rate_counts and _is_rate(text))
    counted = re.search(_QUANTITY_COLUMN, text) or (not priced and re.search(r"\bшт\b|\bpcs\b", text))
    total = bool(re.search(_TOTAL, text)) and not counted
    if not (total or priced) or re.search(_NOT_MONEY, strip_dates(text)):
        return None
    if total or re.search(_OLD, text):
        return NOT_UNIT
    if re.search(_DELIVERY, text) and not re.search(_WITH_DELIVERY, text):
        return NOT_UNIT
    if price_per_quantity(text):
        return QUANTITY
    rest = strip_dates(text)
    for currency_word in re.findall(r"[^\W\d_]+(?:['ʻ’][^\W\d_]+)?", rest):
        if header_currencies(currency_word):
            rest = rest.replace(currency_word, " ")
    rest = re.sub(_PRICE_WORD, " ", rest)
    if rate_counts and _is_rate(text):
        rest = re.sub(r"\b(?:rate|cost|net|basic|nos)\b", " ", rest)
    unknown = set(re.findall(r"[^\W\d_]+", rest)) - _NEUTRAL
    return OTHER if unknown else UNIT


def classify(columns) -> dict:
    """`{column: class}` for the money-like headers (lower-cased); the others are absent."""
    rate_counts = not any(re.search(_PRICE_WORD, words(column)) for column in columns)
    found = {column: _class_of(words(column), rate_counts) for column in columns}
    return {column: kind for column, kind in found.items() if kind}


def price_choice(columns) -> tuple[str | None, list]:
    """`(the price column, [])`, or `(None, the columns in doubt)` when it is not clear which one holds it.

    A column of prices for several units is chosen when nothing else is there: the row is then refused with that reason.
    """
    money = classify(columns)
    of = {kind: [c for c in columns if money.get(c) == kind] for kind in (UNIT, NOT_UNIT, QUANTITY, OTHER)}
    if len(of[UNIT]) == 1:
        return of[UNIT][0], []
    if of[UNIT]:
        template = [c for c in of[UNIT] if words(c) in TEMPLATE_PRICE_HEADERS]
        return (template[0], []) if template else (None, of[UNIT])
    if len(of[OTHER]) == 1 and not of[QUANTITY]:
        return of[OTHER][0], []
    if of[OTHER]:
        return None, [c for c in columns if money.get(c) in (OTHER, QUANTITY)]
    if of[QUANTITY]:
        return of[QUANTITY][0], []
    return None, of[NOT_UNIT]
