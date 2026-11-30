"""Запись возможностей (ДОСТ-2, срез 2): уровень строки → разделы, «вместе с этим» равно
объявленному в каталоге."""

import pytest

from app.capability_write import (
    FLAGS,
    ROWS,
    WRITE,
    NotSettableError,
    apply_changes,
    preview,
    project,
    settable_levels,
)
from app.rbac_generated import RESOURCE_LEVELS, RESTRICTED_FIELDS

FULL = {resource: levels[-1] for resource, levels in RESOURCE_LEVELS.items()}
ALL_FIELDS = [f for f in RESTRICTED_FIELDS if f != "totals_only"]
LIFTS = {(x["row"], x["level"]): x["reaches"] for x in WRITE["lifts"]}
STICKY = {(x["row"], x["level"]): x["kept_by"] for x in WRITE["sticky"]}
COUPLED = {x["row"]: set(x["with"]) for x in WRITE["couplings"]}
CASES = [(row, level) for row in ROWS for level in settable_levels(row)]


def test_every_section_and_field_is_reachable_or_declared_outside() -> None:
    reached = {
        s for spec in ROWS.values() for step in spec["levels"].values() for s in step["sections"]
    }
    assert reached.isdisjoint(WRITE["outside"])
    assert reached | set(WRITE["outside"]) == set(RESOURCE_LEVELS)
    fields = {
        f
        for spec in ROWS.values()
        for step in spec["levels"].values()
        for f in step.get("fields", ())
    }
    assert fields | set(FLAGS) == set(RESTRICTED_FIELDS)


@pytest.mark.parametrize(("row", "level"), CASES)
def test_own_row_gets_exactly_the_requested_level_from_nothing(row: str, level: str) -> None:
    access, fields = apply_changes({}, [], {row: level})
    state = project(access, fields)[row]
    assert state.level == LIFTS.get((row, level), level)
    assert not state.partial


@pytest.mark.parametrize(("row", "level"), CASES)
def test_lowering_from_everything_reaches_the_level_unless_kept_by_other_rows(
    row: str, level: str
) -> None:
    got = preview(FULL, ALL_FIELDS, {row: level}).reached[row]
    if (row, level) in STICKY:
        assert got != level
        also_off = {row: level, **dict.fromkeys(STICKY[row, level], "none")}
        assert preview(FULL, ALL_FIELDS, also_off).reached[row] == level
    else:
        assert got == LIFTS.get((row, level), level)


def test_declared_couplings_equal_the_real_side_effects() -> None:
    actual: dict[str, set[str]] = {}
    for row, level in CASES:
        for start, fields in (({}, []), (FULL, ALL_FIELDS)):
            for effect in preview(start, fields, {row: level}).together:
                actual.setdefault(row, set()).add(effect.row)
    assert actual == COUPLED


def test_sections_outside_the_catalog_are_kept() -> None:
    held = {
        "dashboard.queue": "full",
        "chats.internal": "full",
        "admin.system": "full",
        "unknown.section": "read",
    }
    for row, level in CASES:
        access, _ = apply_changes(held, [], {row: level})
        assert {k: access[k] for k in held} == held


def test_cost_margin_and_prices_edit_fields_not_sections() -> None:
    access, fields = apply_changes(
        {"erp.calc": "read"}, [], {"cost_margin": "view", "partner_prices": "view"}
    )
    assert access == {"erp.calc": "read"}
    assert fields == ["cost_margin", "supplier_prices"]
    access, fields = apply_changes(access, fields, {"cost_margin": "none"})
    assert access == {"erp.calc": "read"}
    assert fields == ["supplier_prices"]


def test_totals_only_is_a_flag_without_a_row() -> None:
    _, fields = apply_changes({}, [], flags={"totals_only": True})
    assert fields == ["totals_only"]
    assert apply_changes({}, fields, flags={"totals_only": False})[1] == []
    with pytest.raises(NotSettableError):
        apply_changes({}, [], flags={"cost_margin": True})


def test_derived_owner_and_missing_levels_are_refused() -> None:
    for row, level in (
        ("registry", "view"),
        ("exceptional", "decide"),
        ("memos", "view"),
        ("calc", "bogus"),
    ):
        with pytest.raises(NotSettableError):
            apply_changes({}, [], {row: level})


def test_raise_wins_over_lower_in_one_change() -> None:
    # «Заявки: работать» и «Расчёт: нет» спорят за `erp.calc`: выдача сильнее, расчёт остаётся
    # включённым.
    access, fields = apply_changes({"erp.calc": "full"}, [], {"calc": "none", "requests": "work"})
    assert access["erp.calc"] == "full"
    assert project(access, fields)["requests"].level == "work"


def test_preview_names_what_changes_together() -> None:
    first = preview({}, [], {"payments": "work"})
    assert first.unmet({"payments": "work"}) == {"payments": "decide"}
    assert {e.row: (e.before, e.after) for e in first.together} == {
        "invoices": ("none", "work"),
        "registry": ("none", "view"),
    }
    # Выдача «Договор: решать» правит и визы финансов, поэтому акты и счета получают «решать»
    # вместе с ним.
    second = preview({}, [], {"contract": "decide"})
    assert {e.row: e.after for e in second.together}["acts"] == "decide"
    assert {e.row: e.after for e in second.together}["invoices"] == "decide"
