"""Price list cells → values: numbers, currency, stock words, lead time, minimum order. No silent guessing."""

import re
from decimal import Decimal, InvalidOperation

#: ISO codes recognised in a price cell or a price header even before they are added to the directory.
COMMON_CURRENCIES = frozenset("USD EUR RUB UZS CNY GBP INR KZT TRY AED CHF JPY KRW".split())

# "¥" is left out on purpose: it is both CNY and JPY.
_SYMBOLS = {
    "us$": "USD",
    "$": "USD",
    "€": "EUR",
    "₽": "RUB",
    "руб.": "RUB",
    "руб": "RUB",
    "£": "GBP",
    "₹": "INR",
    "сум": "UZS",
    "so'm": "UZS",
    "soʻm": "UZS",
    "söm": "UZS",
}

#: Usual words for availability (upper case) → stock status code; includes the names printed in the uz / en templates.
STOCK_WORDS = {
    "EX-STOCK": "IN_STOCK",
    "EX STOCK": "IN_STOCK",
    "EXSTOCK": "IN_STOCK",
    "FROM STOCK": "IN_STOCK",
    "IN STOCK": "IN_STOCK",
    "AVAILABLE": "IN_STOCK",
    "OMBORDA BOR": "IN_STOCK",
    "ON ORDER": "ON_ORDER",
    "TO ORDER": "ON_ORDER",
    "MADE TO ORDER": "ON_ORDER",
    "MADE-TO-ORDER": "ON_ORDER",
    "BUYURTMA ASOSIDA": "ON_ORDER",
    "EXPECTED": "EXPECTED",
    "KUTILMOQDA": "EXPECTED",
    "OUT OF STOCK": "OUT_OF_STOCK",
    "NOT AVAILABLE": "OUT_OF_STOCK",
    "MAVJUD EMAS": "OUT_OF_STOCK",
}

_PLAIN = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _codes(known) -> set:
    return COMMON_CURRENCIES | {code.upper() for code in known}


def _currency_token(token: str, known: set):
    token = token.strip().lower()
    if token in _SYMBOLS:
        return _SYMBOLS[token]
    return token.upper() if token.upper() in known else None


def split_currency(text: str, known_codes=()) -> tuple[str, set]:
    """Cut a currency written before or after the number: `(number text, currencies found)`."""
    known = _codes(known_codes)
    rest, found = text.strip(), set()
    for pattern in (r"^([^\d\s\-.,]+)\s*", r"\s*([^\d\s\-.,](?:[^\d\s]*))$"):
        match = re.search(pattern, rest)
        currency = _currency_token(match.group(1), known) if match else None
        if currency:
            found.add(currency)
            rest = (rest[: match.start()] + rest[match.end() :]).strip()
    return rest, found


def parse_number(text: str) -> Decimal:
    """A written number → Decimal, or ValueError("PRICE_NOT_A_NUMBER") when it cannot be read one way only.

    Spaces (any kind) only group digits. With both "," and ".", the last one is the decimal mark and the other must
    stand between groups of three: "1,250.00", "1.250,50". One mark repeated groups thousands: "1.250.000". A single
    comma is a decimal mark ("12,5") unless exactly three digits follow one to three digits ("1,250": 1250 or 1.25?)
    — that is refused. A single dot is a decimal mark, as spreadsheet numbers arrive; "1.250" and "150.000" are
    refused too: a numeric cell never keeps a trailing zero, so this was typed and may mean thousands.
    """
    value = re.sub(r"[\s  ]", "", text)
    commas, dots = value.count(","), value.count(".")
    if commas and dots:
        mark, group = (",", ".") if value.rfind(",") > value.rfind(".") else (".", ",")
        if not re.fullmatch(rf"-?\d{{1,3}}(?:{re.escape(group)}\d{{3}})+{re.escape(mark)}\d+", value):
            raise ValueError("PRICE_NOT_A_NUMBER")
        value = value.replace(group, "").replace(mark, ".")
    elif commas > 1 or dots > 1:
        if not re.fullmatch(r"-?[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})+", value):
            raise ValueError("PRICE_NOT_A_NUMBER")
        value = value.replace(",", "").replace(".", "")
    elif commas:
        if re.fullmatch(r"-?[1-9]\d{0,2},\d{3}", value):
            raise ValueError("PRICE_NOT_A_NUMBER")
        value = value.replace(",", ".")
    elif re.fullmatch(r"-?[1-9]\d{0,2}\.\d{2}0", value):
        raise ValueError("PRICE_NOT_A_NUMBER")
    if not _PLAIN.fullmatch(value):
        raise ValueError("PRICE_NOT_A_NUMBER")
    try:
        return Decimal(value)
    except InvalidOperation:  # pragma: no cover — the pattern above admits only numbers
        raise ValueError("PRICE_NOT_A_NUMBER")


def parse_price(text: str, known_codes=()) -> tuple:
    """A price cell → `(Decimal | None, currency code | None)`; a blank cell is `(None, None)`.

    Two different currencies in one cell are an UNKNOWN_CURRENCY error; zero and below are not a price (M3).
    """
    if not text:
        return None, None
    number, currencies = split_currency(text, known_codes)
    if len(currencies) > 1:
        raise ValueError(f"UNKNOWN_CURRENCY:{'/'.join(sorted(currencies))}")
    value = parse_number(number)
    if value <= 0:
        raise ValueError("PRICE_NOT_POSITIVE")
    return value, next(iter(currencies), None)


def header_currencies(header: str, known_codes=()) -> set:
    """Currencies named in a price header: "Unit Price (USD)", "Цена, сум", "Price $"."""
    known = _codes(known_codes)
    tokens = re.findall(r"us\$|[$€₽£₹]|руб\.|[^\W\d_]+(?:['ʻ][^\W\d_]+)?", (header or "").lower())
    return {currency for token in tokens if (currency := _currency_token(token, known))}


def lead_text(header: str, cell: str) -> str:
    """ "Delivery (weeks)" with a bare "4" means four weeks: the unit of the header goes into the stored term."""
    if not cell or not re.fullmatch(r"\d+(?:\.0)?(?:\s*[-–—]\s*\d+)?", cell):
        return cell
    for pattern, unit in ((r"week|wks?\b|hafta", "weeks"), (r"month", "months")):
        if re.search(pattern, header or ""):
            return f"{cell.removesuffix('.0')} {unit}"
    return cell


def parse_quantity(text: str, default: int) -> int:
    """Minimum order: "1,000" is a thousand pieces, anything unreadable is the default."""
    if not text:
        return default
    value = re.sub(r"[\s  ]", "", text)
    if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", value):
        return int(value.replace(",", ""))
    try:
        return int(float(value.replace(",", ".")))
    except (ValueError, TypeError, OverflowError):
        return default
