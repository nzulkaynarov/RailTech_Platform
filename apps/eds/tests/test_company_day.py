"""The day in EDS is the company's day: `now().date()` is the UTC day and is wrong from 00:00 to 05:00 in Tashkent."""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def _utc_days(source: str) -> list[int]:
    """Lines with `<moment>.date()` where the moment was not moved to a time zone, and with `date.today()`."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not node.args):
            continue
        base = node.func.value
        moved = isinstance(base, ast.Call) and isinstance(base.func, ast.Attribute) and base.func.attr == "astimezone"
        if (node.func.attr == "date" and not moved) or (node.func.attr == "today" and ast.unparse(base) == "date"):
            found.append(node.lineno)
    return found


def test_the_guard_sees_a_utc_day() -> None:
    assert _utc_days("a = now.date()\nb = clock.now().date()\nc = date.today()\n") == [1, 2, 3]
    assert _utc_days("a = now.astimezone(TZ).date()\nb = clock.company_date(now)\n") == []


def test_no_day_is_taken_in_utc() -> None:
    wrong = [
        f"{path.relative_to(APP)}:{line}" for path in sorted(APP.rglob("*.py")) for line in _utc_days(path.read_text())
    ]
    assert wrong == [], "use clock.company_date(moment)"
