"""A file with the supplier's own headers → rows under the template headers, for the «Импорт» window.

The window shows, edits and writes by template header (`ai/services/review.py`). The columns are chosen by the same
resolution the engine uses, and what a header says about its cells goes into the values: the currency of
"Unit Price (USD)", the weeks of "Delivery (weeks)", the hundred of "Price per 100 pcs".
"""

from functools import lru_cache

from .price_columns import FIELDS, TEMPLATE_HEADERS, may_name_the_goods, numbers_only, resolve_columns
from .price_headers import OTHER, PRICE_FROM, classify, price_choice
from .price_values import header_currencies, lead_text, price_per_quantity, split_currency, unknown_price_unit

_HEADERS = dict(zip(FIELDS, TEMPLATE_HEADERS["ru"]))


def _filled(value) -> bool:
    return value is not None and value == value and str(value).strip().lower() not in ("", "nan")


def _taken(column: str, beside=()) -> bool:
    """Would the engine take the column for a field, alone or next to the template headers?"""
    return column in resolve_columns([*beside, column]).values()


@lru_cache(maxsize=512)
def _plan(columns: tuple, numeric: frozenset) -> tuple:
    """Which columns go to which field and which stay, decided once for a set of headers (`numeric`: the possible name
    columns that hold numbers only). The window converts stored rows one by one on every read, so everything that
    depends on the headers alone is worked out here: also whether the price column is a guess, its currencies and
    what its price is given for."""
    resolved = resolve_columns(list(columns), lambda column: ["1"] if column in numeric else ["x"])
    doubt = set(price_choice(columns)[1])  # stay in the row, so that the write names them again
    price = resolved.get("price")
    if price and unknown_price_unit(price):  # not read: the file's column stays, the person types the price
        doubt.add(price)
        price = resolved["price"] = None
    used = {column: field for field, column in resolved.items() if column}
    beside = [header.lower() for header in _HEADERS.values()]
    kept = [c for c in columns if c not in used and (c in doubt or not (_taken(c) or _taken(c, beside)))]
    about_price = (
        (classify(columns).get(price) == OTHER, header_currencies(price), price_per_quantity(price))
        if price
        else (False, set(), None)
    )
    return resolved, kept, about_price


def template_rows(records: list[dict]) -> list[dict]:
    """Rows of one table (the same keys, in file order) with recognised columns renamed to the template headers.

    A column that no field took stays under its own header only if the engine cannot take it later on either.
    """
    if not records:
        return []
    originals = {str(key).lower().strip(): key for key in records[0] if key != PRICE_FROM}
    numeric = frozenset(
        column
        for column, key in originals.items()
        if may_name_the_goods(column) and numbers_only(row.get(key) for row in records)
    )
    resolved, kept_columns, (guessed, currencies, per) = _plan(tuple(originals), numeric)
    used = {column: field for field, column in resolved.items() if column}
    kept = [originals[column] for column in kept_columns]
    price_column = resolved.get("price")

    result = []
    for record in records:
        row = {_HEADERS[field]: record.get(originals[column]) for column, field in used.items()}
        price = row.get(_HEADERS["price"])
        if _filled(price) and currencies:
            written = split_currency(str(price))[1] if isinstance(price, str) else set()
            if not _filled(row.get(_HEADERS["currency"])) and not (written and written <= currencies):
                row[_HEADERS["currency"]] = "/".join(sorted(currencies))
        if _filled(price) and per:
            row[_HEADERS["price"]] = f"{price} / {per}"  # not one number: the row is refused until a person divides
        if resolved.get("lead") and _filled(row.get(_HEADERS["lead"])):
            row[_HEADERS["lead"]] = lead_text(resolved["lead"], str(row[_HEADERS["lead"]]).strip())
        if guessed and _filled(row.get(_HEADERS["price"])):
            row[PRICE_FROM] = originals[price_column].strip()
        elif PRICE_FROM in record:
            row[PRICE_FROM] = record[PRICE_FROM]
        result.append({**row, **{key: record[key] for key in kept}})
    return result


def json_cell(value):
    """A workbook cell for the draft: numbers stay numbers, anything else (dates, booleans) is its text."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)


def template_row(values: dict) -> dict:
    """One stored row. A value already under a template header (a person edited it) wins over the file's column."""
    template = set(_HEADERS.values())
    own = {key: value for key, value in values.items() if key not in template}
    converted = template_rows([own])[0] if own else {}
    return {**converted, **{key: value for key, value in values.items() if key in template}}
