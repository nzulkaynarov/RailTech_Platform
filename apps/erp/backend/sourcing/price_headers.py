"""Which column of a price list is the price of ONE unit.

A price is written only when that is clear: a silent wrong price is worse than a refusal. Every money-like header
gets one class:

- UNIT — an exact template header, or a price word with every other word and number understood (a single unit,
  currency, VAT, a date, a year);
- NOT_UNIT — a total, a delivery or freight price, an old price, a column of price units or price currency;
- QUANTITY — a price of several units ("per 100", "за тыс. шт", "за упаковку");
- OTHER — a price word with words the module does not know ("Цена дилерская", "FOB price", "Прайс"). It is taken
  when it is the only one, and the row then says which column the price came from.
"""

import re
import unicodedata

from .price_values import (
    UNIT_WORDS,
    header_currencies,
    price_per_quantity,
    strip_dates,
    strip_other_numbers,
    unknown_price_unit,
)

UNIT, NOT_UNIT, QUANTITY, OTHER, ATTRIBUTE = "unit", "not_unit", "quantity", "other", "attribute"

#: A key of a draft row: the file's own price header, kept while the row still holds the price read from it.
PRICE_FROM = "__price_from"

#: The price header of each template language.
TEMPLATE_PRICE_HEADERS = ("цена", "narx", "price")

_PRICE_WORD = r"price|цена|стоимост|расценк|прайс|\bnarxi?|\bunit\s*cost\b"
#: These two also stand in other headers ("Артикул по прайсу"), and are never understood well enough to be a unit price.
_LOOSE_PRICE_WORD = r"расценк\w*|прайс\w*"
_VAT = r"ндс|\bvat\b|\bgst\b|\btax\b|\bqqs"
#: Only these make a VAT word part of a price; "Цена НДС" is the tax itself.
_VAT_PHRASE = (
    r"%|\b(?:с|без|вкл\w*|включая|учетом|учётом|incl\w*|excl\w*|with|without|plus|bilan|siz)\b"
    r"|qqssiz|в\s*т\.?\s*ч|том числе|\+|\bw/o\b"
)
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
_NEUTRAL = (
    frozenset(
        (
            "за ед единицу единицы изм шт штуку одну на от "
            "unit each per pc pcs piece in "
            "birlik dona uchun bir narxi "
            "ндс с без учетом учётом включая vat gst tax incl including excl excluding inclusive without with qqs bilan siz "
            "sum сум plus том числе вт ч вкл включительно w o п qqssiz"
        ).split()
    )
    | UNIT_WORDS
)


def words(column: str) -> str:
    return re.sub(r"[\s_]+", " ", unicodedata.normalize("NFKC", column)).strip()


def _is_rate(text: str) -> bool:
    found = set(re.findall(r"[^\W\d_]+", text))
    return found <= _RATE_WORDS and ("rate" in found or {"unit", "cost"} <= found)


def _another_field(text: str) -> bool:
    from .price_columns import recognised_elsewhere  # price_columns imports this module

    return recognised_elsewhere(text)


def _class_of(text: str, rate_counts: bool) -> str | None:
    if text in TEMPLATE_PRICE_HEADERS:
        return UNIT
    if re.search(_ATTRIBUTE, text):
        return ATTRIBUTE
    priced = bool(re.search(_PRICE_WORD, text)) or (rate_counts and _is_rate(text))
    # a total word, or a loose price word, is money only when no other field knows the header ("Total stock")
    strict = re.search(_PRICE_WORD, re.sub(_LOOSE_PRICE_WORD, " ", text)) or (rate_counts and _is_rate(text))
    if not strict and _another_field(text):
        return None
    counted = re.search(_QUANTITY_COLUMN, text) or (not priced and re.search(r"\bшт\b|\bpcs\b", text))
    total = bool(re.search(_TOTAL, text)) and not counted
    if not (total or priced) or re.search(_NOT_MONEY, strip_dates(text)):
        return None
    if total or re.search(_OLD, text):
        return NOT_UNIT
    if re.search(_DELIVERY, text) and not re.search(_WITH_DELIVERY, text):
        return NOT_UNIT
    if re.search(_VAT, text) and not re.search(_VAT_PHRASE, text):
        return NOT_UNIT
    if price_per_quantity(text) or unknown_price_unit(text):
        return QUANTITY
    if re.search(_LOOSE_PRICE_WORD, text):
        return OTHER
    rest = strip_other_numbers(text)
    left_over = [number for number in re.findall(r"\d+(?:[.,]\d+)?", rest) if number != "1"]
    for currency_word in re.findall(r"[^\W\d_]+(?:['ʻ’][^\W\d_]+)?", rest):
        if header_currencies(currency_word):
            rest = rest.replace(currency_word, " ")
    rest = re.sub(_PRICE_WORD, " ", rest)
    if rate_counts and _is_rate(text):
        rest = re.sub(r"\b(?:rate|cost|net|basic|nos)\b", " ", rest)
    unknown = set(re.findall(r"[^\W\d_]+", rest)) - _NEUTRAL
    return OTHER if unknown or left_over else UNIT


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
        # "Rate" beside "Ext. Price": either may be the price of one
        rates = [c for c in columns if c not in money and _is_rate(words(c))]
        return (None, [*rates, of[OTHER][0]]) if rates else (of[OTHER][0], [])
    if of[OTHER]:
        return None, [c for c in columns if money.get(c) in (OTHER, QUANTITY)]
    if of[QUANTITY]:
        return of[QUANTITY][0], []
    return None, of[NOT_UNIT]
