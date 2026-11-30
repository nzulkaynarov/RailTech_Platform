"""Запись возможностей (ДОСТ-2, срез 2): уровень строки → разделы, «вместе с этим» равно
объявленному в каталоге."""

from collections.abc import Mapping, Sequence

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
from app.rbac_generated import RESOURCE_LEVELS, RESTRICTED_FIELDS, SYSTEM_ROLES, TEMPLATES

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


BUILT_IN = {**SYSTEM_ROLES, **TEMPLATES}
SPECIAL = {"totals_only"}
OUTSIDE = set(WRITE["outside"])


def _built_in_starts() -> list[tuple[Mapping[str, str], Sequence[str]]]:
    """Матрицы встроенных ролей и их состояния «одна строка снята»: то, с чего правят на деле."""
    base: list[tuple[Mapping[str, str], Sequence[str]]] = [
        (role["access"], role["restricted_fields"]) for role in BUILT_IN.values()
    ]
    starts: list[tuple[Mapping[str, str], Sequence[str]]] = [({}, []), (FULL, ALL_FIELDS), *base]
    for access, fields in [(FULL, ALL_FIELDS), *base]:
        for row in ROWS:
            if "none" in settable_levels(row):
                starts.append(apply_changes(access, fields, {row: "none"}))
    return starts


def test_declared_couplings_equal_the_real_side_effects() -> None:
    actual: dict[str, set[str]] = {}
    for start, fields in _built_in_starts():
        for row, level in CASES:
            for effect in preview(start, fields, {row: level}).together:
                actual.setdefault(row, set()).add(effect.row)
    assert actual == COUPLED


def test_cost_and_partner_prices_are_coupled_when_fields_outlive_the_calc_section() -> None:
    # После «Расчёт: нет» и «Заявки: нет» поля остаются в матрице при «нет» в обеих строках;
    # «Себестоимость: смотреть» выдаёт `erp.calc:read` и тем включает «Цены партнёров».
    access, fields = apply_changes(FULL, ALL_FIELDS, {"calc": "none", "requests": "none"})
    assert fields == ["cost_margin", "supplier_prices"]
    shown = project(access, fields)
    assert shown["cost_margin"].level == shown["partner_prices"].level == "none"
    effects = {e.row: e.after for e in preview(access, fields, {"cost_margin": "view"}).together}
    assert effects["partner_prices"] == "view"


def test_audit_off_on_admin_takes_purchases_decide_with_it() -> None:
    admin = SYSTEM_ROLES["ADMIN"]
    effects = {
        e.row: (e.before, e.after)
        for e in preview(
            admin["access"], list(admin["restricted_fields"]), {"audit": "none"}
        ).together
    }
    assert effects["purchases"] == ("decide", "none")


# Сверка проекции и таблицы записи на встроенных ролях: роль проецируется в строки, строки заново
# выставляются на пустую матрицу, проекции сравниваются. Расхождения перечислены явно, у каждого
# причина; «*» — строка включена не вся («не всё»). Любое новое расхождение ломает тест.
_SETTINGS_ROWS = ("staff", "channels", "articles", "audit", "tickets")
ROUND_TRIP_DIFFS: dict[str, dict[str, dict[str, tuple[str | None, str | None]]]] = {
    # Знания бота у менеджера держатся через `crm.leads:full`; `bot: view` пишется как `admin:read`,
    # а он же открывает смотреть сотрудников, каналы, статьи, журнал и обращения.
    "MANAGER": {
        "sections": {"admin": (None, "read")},
        "rows": dict.fromkeys(_SETTINGS_ROWS, ("none", "view")),
    },
    # «Заявки» и «Расчёт» у снабженца были «не всё» (расчёт только услуг, без клиентов); запись
    # выставляет уровень целиком: добавляет `crm.clients` и `erp.calc.services`.
    "SUPPLY": {
        "sections": {"crm.clients": (None, "full"), "erp.calc.services": (None, "full")},
        "rows": {
            "clients": ("none", "work"),
            "requests": ("work*", "work"),
            "calc": ("decide*", "decide"),
            "quote": ("none", "work*"),
        },
    },
    # То же для инженера: «не всё» по расчёту товаров, `crm.clients` растёт с «читать» до «полный».
    "ENGINEER": {
        "sections": {"crm.clients": ("read", "full"), "erp.calc.goods": (None, "full")},
        "rows": {
            "clients": ("view", "work"),
            "requests": ("work*", "work"),
            "calc": ("decide*", "decide"),
            "quote": ("none", "work*"),
        },
    },
    # «Договор: решать» пишет обе визы (финансы и право), у бухгалтера только финансы,
    # запись добавляет визу права.
    "ACCOUNTANT": {
        "sections": {"eds.visa.legal": (None, "full")},
        "rows": {
            "contract": ("decide*", "decide"),
            "contract_templates": ("none", "decide*"),
            "purchases": ("view", "decide*"),
        },
    },
    # Строки те же: запись одной из них добавляет чтение почты (`crm.mail:read`), в шаблоне его нет.
    "REGISTRAR": {"sections": {"crm.mail": (None, "read")}, "rows": {}},
    "MANAGER_ALL": {
        "sections": {"eds.visa.legal": (None, "full"), "admin": (None, "read")},
        "rows": {
            "contract": ("decide*", "decide"),
            "contract_templates": ("none", "decide*"),
            "purchases": ("work", "decide"),
            **dict.fromkeys(_SETTINGS_ROWS, ("none", "view")),
        },
    },
    # У юриста `eds.projects:read` повышается до `full` («оформлять акт» и реестр), склад и каталог
    # пишутся одним разделом `erp.stock:full`, настройки компании — `company.settings:full`.
    "LAWYER": {
        "sections": {
            "eds.projects": ("read", "full"),
            "eds.visa.finance": (None, "full"),
            "erp.stock": (None, "full"),
            "company.settings": (None, "full"),
        },
        "rows": {
            "contract": ("decide*", "decide"),
            "contract_templates": ("decide*", "decide"),
            "invoices": ("none", "decide*"),
            "acts": ("view", "decide"),
            "catalog": ("none", "work"),
            "purchases": ("decide*", "decide"),
            "warehouse": ("none", "work"),
            "registry": ("view", "work"),
            "company": ("none", "work"),
        },
    },
    # «Закупки: решать» и «Договор» пишутся через визу права; склад и каталог — через
    # `erp.stock:full`.
    "ADMIN": {
        "sections": {"erp.stock": (None, "full"), "eds.visa.legal": (None, "full")},
        "rows": {
            "contract": ("none", "decide*"),
            "contract_templates": ("work", "decide"),
            "catalog": ("none", "work"),
            "purchases": ("decide*", "decide"),
            "warehouse": ("none", "work"),
        },
    },
    "DIRECTOR": {"sections": {}, "rows": {}},
}


def _tag(state: object) -> str:
    return f"{state.level}{'*' if state.partial else ''}"  # type: ignore[attr-defined]


@pytest.mark.parametrize("name", list(BUILT_IN))
def test_built_in_role_projected_and_rewritten_differs_only_by_the_declared_gaps(name: str) -> None:
    role = BUILT_IN[name]
    access = dict(role["access"])
    fields = [f for f in role["restricted_fields"] if f not in SPECIAL]
    shown = project(access, fields)
    levels = {
        row: state.level
        for row, state in shown.items()
        if row in ROWS and state.level in settable_levels(row)
    }
    new_access, new_fields = apply_changes({}, [], levels)
    again = project(new_access, new_fields)
    sections = {
        key: (access.get(key), new_access.get(key))
        for key in (set(access) | set(new_access)) - OUTSIDE
        if access.get(key) != new_access.get(key)
    }
    rows = {
        row: (_tag(shown[row]), _tag(again[row]))
        for row in shown
        if _tag(shown[row]) != _tag(again[row])
    }
    assert set(new_fields) == set(fields)
    assert {"sections": sections, "rows": rows} == ROUND_TRIP_DIFFS[name]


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
