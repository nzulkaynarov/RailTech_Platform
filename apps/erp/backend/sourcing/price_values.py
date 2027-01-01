"""Price list cells → values: numbers, currency, stock words, lead time, minimum order. No silent guessing."""

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from core.units import SYNONYMS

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


def parse_number(cell) -> Decimal:
    """A number cell → Decimal, or ValueError("PRICE_NOT_A_NUMBER") when it cannot be read one way only.

    A numeric cell of the workbook is taken as it is. A typed cell: spaces only group digits. With both "," and ".",
    the last one is the decimal mark and the other stands between groups of three ("1,250.00", "1.250,50"). One mark
    repeated groups thousands ("1.250.000"). One mark followed by exactly three digits ("1,250", "1.255") may be
    thousands or decimals and is refused; otherwise it is the decimal mark ("12,5", "150.50").
    """
    if isinstance(cell, (int, float, Decimal)) and not isinstance(cell, bool):
        value = str(cell)
    else:
        value = re.sub(r"\s", "", str(cell))
        commas, dots = value.count(","), value.count(".")
        if commas and dots:
            mark, group = (",", ".") if value.rfind(",") > value.rfind(".") else (".", ",")
            if not re.fullmatch(rf"-?\d{{1,3}}(?:{re.escape(group)}\d{{3}})+{re.escape(mark)}\d+", value):
                raise ValueError("PRICE_NOT_A_NUMBER")
            value = value.replace(group, "").replace(mark, ".")
        elif commas > 1 or dots > 1:
            if not re.fullmatch(r"-?[1-9]\d{0,2}([.,])\d{3}(?:\1\d{3})+", value):
                raise ValueError("PRICE_NOT_A_NUMBER")
            value = value.replace(",", "").replace(".", "")
        elif re.fullmatch(r"-?\d+[.,]\d{3}", value):
            raise ValueError("PRICE_NOT_A_NUMBER")
        else:
            value = value.replace(",", ".")
    if not _PLAIN.fullmatch(value):
        raise ValueError("PRICE_NOT_A_NUMBER")
    try:
        return Decimal(value)
    except InvalidOperation:  # pragma: no cover — the pattern above admits only numbers
        raise ValueError("PRICE_NOT_A_NUMBER")


def _quoted(code: str, cell) -> ValueError:
    return ValueError(f"{code}:{str(cell).strip()[:40]}")


def parse_price(cell, known_codes=()) -> tuple:
    """A price cell → `(Decimal | None, currency code | None)`; a blank cell is `(None, None)`.

    A cell with a currency in it is typed text. Two different currencies are an UNKNOWN_CURRENCY error; what is not one
    number is PRICE_NOT_A_NUMBER with the cell quoted; zero and below are not a price (M3).
    """
    if isinstance(cell, (int, float, Decimal)) and not isinstance(cell, bool):
        if cell != cell:  # NaN: an empty cell
            return None, None
        number, currencies = cell, set()
    else:
        text = "" if cell is None else str(cell).strip()
        if not text or text.lower() == "nan":
            return None, None
        number, currencies = split_currency(text, known_codes)
    if len(currencies) > 1:
        raise ValueError(f"UNKNOWN_CURRENCY:{'/'.join(sorted(currencies))}")
    try:
        value = parse_number(number)
    except ValueError:
        raise _quoted("PRICE_NOT_A_NUMBER", cell) from None
    if value <= 0:
        raise ValueError("PRICE_NOT_POSITIVE")
    return value, next(iter(currencies), None)


_DATE = r"\d{1,2}([./-])\d{1,2}\1\d{2,4}|\d{4}-\d{2}-\d{2}"


#: Words that say the price is for a lot of units, or is written in thousands.
_LOT = (
    r"\b(?:тысяч\w*|тыс\b|сотн\w*|дюжин\w*|десят(?:ок|ка)\b|сто\s+шт|упаковк\w*|упак\b|уп\b|пачк\w*|коробк\w*"
    r"|thousands?\b|hundreds?\b|dozens?\b|packs?\b|box(?:es)?\b|cartons?\b|ming\b"
    r"|млн\b|миллион\w*|млрд\b|mln\b|millions?\b|mio\b"
    r"|ящик\w*|рулон\w*|cases?\b|rolls?\b|crates?\b|quti\b|per\s+(?:ten|gross)\b|(?:yuz|o['’ʻ]n)\s+dona)"
    r"|(?<![^\W\d_])k(?![^\W\d_])|['’ʼ]000\b"
)
_NUMBER = r"\d{1,3}(?:[\s.,'’]\d{3})+(?!\d)|\d+(?:[.,]\d+)?"

#: One unit of goods, as a header may write it (dots and spaces dropped). Packs are not one unit.
UNIT_WORDS = frozenset(
    [word for word, code in SYNONYMS.items() if code != "XPK"]
    + "шт ед единица единицу единицы штуку изм кг г т м м2 м3 л компл unit units metr пог погонный кв куб "
    "квадратный кубический пара pcs birlik dona bir one один одну тонну литр мп".split()
)
#: May stand where the unit is expected without being one: "Цена/Price", "с/без НДС", "p/m".
_BESIDE_UNIT = frozenset(
    "price цена стоимость narx narxi rate usd eur rub uzs cny gbp inr руб сум sum so'm "
    "ндс vat gst tax qqs с без o qqssiz bilan siz uchun вкл".split()
)
#: Kinds of price, not units: "sotish narxi", "ulgurji narxi", "Price per list". Such a header stays a guess.
_PRICE_KINDS = frozenset("sotish ulgurji chakana diler dilerlik list".split())
#: A VAT rate and a year are numbers that do not count units.
_VAT_RATE = r"\d+(?:[.,]\d+)?\s*%|(?:ндс|vat|qqs|gst|tax)\W{0,3}\d+(?:[.,]\d+)?"
_YEAR = r"(?<![\d.,x×*/+\-–])(?<![x×*]\s)20[2-9]\d(?![\d.,+\-–])"


def strip_dates(header: str) -> str:
    """Without dates: with a year anywhere, "day/month" only after "на", "от", "on", "as of"."""
    text = re.sub(_DATE, " ", header or "")
    return re.sub(r"(?i)\b(на|от|on|as of)\s+\d{1,2}[./]\d{1,2}(?![\d./])", r"\1 ", text)


def strip_other_numbers(text: str) -> str:
    """Without what is a number but not a quantity: dates, VAT rates, years, the digit of "м2"."""
    text = re.sub(_VAT_RATE, " ", strip_dates(text))
    text = re.sub(_YEAR, " ", text)
    return re.sub(r"(?<![^\W\d_])[мm][23](?!\d)", " ", text)


def _plain_word(token: str) -> str:
    return re.sub(r"[\s.]", "", token)


def _unknown_unit(text: str, known_codes=()) -> str | None:
    """The word after "за", "per", "/" — or before "narxi", "uchun" — that is not a single unit."""
    allowed = UNIT_WORDS | _BESIDE_UNIT | _PRICE_KINDS
    candidates = re.findall(
        r"(?:\bper\b|\bза\b|(?<!\d)/)\s*(?:(?:1|one|один|одну)(?![\d.,])\s*)?([^\s,;()/\d][^\s,;()/]*)", text
    )
    uzbek = re.search(r"\bnarxi\b|\buchun\b", text)
    if uzbek:
        candidates += re.findall(r"[^\W\d_]+(?:['ʻ’][^\W\d_]+)?", text[: uzbek.start()])
    for token in candidates:
        word = _plain_word(token)
        if word and word not in allowed and not _currency_token(word, _codes(known_codes)):
            return word
    return None


def price_per_quantity(header: str) -> str | None:
    """What a price is given for, when it is a quantity: "Price per 1,000 pcs" → "1000", "Price (100)" → "100",
    "цена за упаковку" → "упаковк…", "Price per case" → "case". A date or a year is not a quantity.
    """
    text = _header_text(header)
    bare = rf"(?<![\d.,])({_NUMBER})"
    for pattern in (
        rf"(?:\bper(?![^\W\d])|(?<!\d)/|\bза\b|\bfor\b)\s*({_NUMBER})",
        rf"(?<![\d.,])({_NUMBER})\s*(?:шт|pcs?\b|pieces?\b|dona\b|nos\b|units\b)",
        bare,
    ):
        for found in re.finditer(pattern, strip_other_numbers(text)):
            number = found.group(1)
            if re.fullmatch(r"\d{1,3}(?:[\s.,'’]\d{3})+", number):
                number = re.sub(r"\D", "", number)
            value = float(number.replace(",", "."))
            # a bare number counts units from ten up; after "per" or before "шт" anything but one does
            if value >= 10 if pattern == bare else value != 1:
                return number
    lot = re.search(_LOT, text)
    return lot.group(0).strip() if lot else None


def _header_text(header: str) -> str:
    return unicodedata.normalize("NFKC", strip_dates(header)).lower()


def unknown_price_unit(header: str) -> str | None:
    """A word standing where the unit of the price is expected that is neither a unit nor a known quantity."""
    return None if price_per_quantity(header) else _unknown_unit(_header_text(header))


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


_UNIT_WORD = r"(?:pcs?|nos?|units?|ea|sets?|kg|m|t|l|шт|штук|компл|dona)\.?"


def parse_quantity(text: str) -> int | None:
    """Minimum order: "10", "10 pcs", "1,000" (a thousand pieces); None when it cannot be read one way only."""
    value = re.sub(r"\s", "", text).lower()
    value = re.sub(rf"(?<=\d){_UNIT_WORD}$", "", value)
    if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", value):
        return int(value.replace(",", ""))
    if re.fullmatch(r"\d+(?:[.,](?:\d{1,2}|\d{4,}))?", value):
        return int(float(value.replace(",", ".")))
    return None
