"""A file with the supplier's own headers → rows under the template headers, for the «Импорт» window.

The window shows, edits and writes by template header (`ai/services/review.py`). The columns are chosen by the same
resolution the engine uses, and what a header says about its cells goes into the values: the currency of
"Unit Price (USD)", the weeks of "Delivery (weeks)", the hundred of "Price per 100 pcs".
"""

from .price_columns import FIELDS, TEMPLATE_HEADERS, resolve_columns
from .price_values import header_currencies, lead_text, price_per_quantity, split_currency

_HEADERS = dict(zip(FIELDS, TEMPLATE_HEADERS["ru"]))


def _filled(value) -> bool:
    return value is not None and value == value and str(value).strip().lower() not in ("", "nan")


def _taken(column: str, beside=()) -> bool:
    """Would the engine take the column for a field, alone or next to the template headers?"""
    return column in resolve_columns([*beside, column]).values()


def template_rows(records: list[dict]) -> list[dict]:
    """Rows of one table (the same keys, in file order) with recognised columns renamed to the template headers.

    A column that no field took stays under its own header only if the engine cannot take it later on either.
    """
    if not records:
        return []
    originals = {str(key).lower().strip(): key for key in records[0]}
    columns = list(originals)
    resolved = resolve_columns(columns, lambda column: [row.get(originals[column]) for row in records])
    used = {column: field for field, column in resolved.items() if column}
    kept = [
        originals[column]
        for column in columns
        if column not in used
        and not _taken(column)
        and not _taken(column, [header.lower() for header in _HEADERS.values()])
    ]
    price_column = resolved.get("price")
    currencies = header_currencies(price_column) if price_column else set()
    per = price_per_quantity(price_column) if price_column else None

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
