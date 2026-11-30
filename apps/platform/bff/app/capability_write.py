"""Запись возможностей (ДОСТ-2, срез 2; ADR-0033 п. 3): уровень строки -> разделы матрицы.

Чистые функции, без хранения. Шкала «Нет · Смотреть · Работать · Решать» на странице человека —
проекция матрицы разделов (`app.capabilities.evaluate`). Обратный путь — дельта к матрице по явной
таблице `write` каталога (`platform-capabilities.yaml`, v2): она не выводится из условий `gates`.
Разделы вне словаря возможностей (`outside`) запись не трогает.

Разделы склеены (один раздел держит несколько строк), поэтому правка строки меняет и другие.
`preview` считает это настоящим расчётом «до и после» и возвращает «вместе с этим изменится»;
перечень связок в каталоге сверяет тест. Право на выдачу эти функции не проверяют: правило выдачи
— в CRM, ошибка здесь привилегий не даёт.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from app.capabilities import LEVEL_ORDER, RowState, codes_of, evaluate
from app.capabilities_generated import DATA
from app.rbac_generated import RESOURCE_MODULE, RESTRICTED_FIELDS

WRITE: Final[dict[str, Any]] = DATA["write"]
ROWS: Final[dict[str, dict[str, Any]]] = WRITE["rows"]
FLAGS: Final[tuple[str, ...]] = tuple(WRITE["flags"])
_SECTION_RANK: Final[dict[str | None, int]] = {None: 0, "read": 1, "full": 2}


class NotSettableError(ValueError):
    """Уровень выдать нельзя: строка производная, только для владельца или такого уровня нет."""


def settable_levels(row: str) -> tuple[str, ...]:
    """Уровни, которые можно выставить строке (с «нет»); у производной строки и «только
    владельцу» — пусто."""
    spec = ROWS[row]
    if spec["readonly"]:
        return ()
    return ("none", *(name for name in LEVEL_ORDER[1:] if name in spec["levels"]))


def requirement(row: str, level: str) -> tuple[dict[str, str], set[str]]:
    """Что должно быть в матрице, чтобы строка стояла на уровне: разделы и поля (уровни
    накапливаются)."""
    sections: dict[str, str] = {}
    fields: set[str] = set()
    for name in LEVEL_ORDER[1 : LEVEL_ORDER.index(level) + 1]:
        step = ROWS[row]["levels"].get(name)
        if step is None:
            continue
        for resource, need in step["sections"].items():
            if _SECTION_RANK[need] > _SECTION_RANK[sections.get(resource)]:
                sections[resource] = need
        fields.update(step.get("fields", ()))
    return sections, fields


def _lower(access: dict[str, str], held: set[str], row: str, level: str) -> None:
    """Снять с матрицы то, что даёт строке уровни выше `level`, кроме нужного оставшимся уровням."""
    keep_sections, keep_fields = requirement(row, level)
    spec = ROWS[row]
    for name in LEVEL_ORDER[LEVEL_ORDER.index(level) + 1 :]:
        step = spec["levels"].get(name)
        if step is None:
            continue
        held.difference_update(set(step.get("fields", ())) - keep_fields)
        if spec["keeps_sections"]:
            continue
        for resource in step["sections"]:
            wanted = keep_sections.get(resource)
            if _SECTION_RANK[access.get(resource)] > _SECTION_RANK[wanted]:
                if wanted is None:
                    del access[resource]
                else:
                    access[resource] = wanted


def apply_changes(
    access: Mapping[str, str],
    fields: Iterable[str],
    levels: Mapping[str, str] | None = None,
    flags: Mapping[str, bool] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Матрица и поля после правки: `levels` — строка → уровень (`none|view|work|decide`),
    `flags` — поле-пометка → вкл.

    Все снятия идут до всех выдач: если в одной правке строки спорят за раздел, выдача сильнее.
    """
    levels = levels or {}
    for row, level in levels.items():
        if row not in ROWS:
            raise NotSettableError(f"нет строки {row}")
        if level not in settable_levels(row):
            raise NotSettableError(f"строке {row} нельзя выставить уровень {level}")
    for name in flags or {}:
        if name not in FLAGS:
            raise NotSettableError(f"нет пометки {name}")
    result = dict(access)
    held = set(fields)
    for row, level in levels.items():
        _lower(result, held, row, level)
    for row, level in levels.items():
        need_sections, need_fields = requirement(row, level)
        for resource, need in need_sections.items():
            if _SECTION_RANK[need] > _SECTION_RANK[result.get(resource)]:
                result[resource] = need
        held.update(need_fields)
    for name, on in (flags or {}).items():
        (held.add if on else held.discard)(name)
    ordered = {key: result[key] for key in RESOURCE_MODULE if key in result}
    ordered.update({key: value for key, value in result.items() if key not in ordered})
    return ordered, [name for name in RESTRICTED_FIELDS if name in held]


def project(
    access: Mapping[str, str],
    fields: Iterable[str],
    *,
    superuser: bool = False,
) -> dict[str, RowState]:
    """Строки каталога у человека по его матрице: то, что покажет шкала."""
    return evaluate(codes_of(access, fields, superuser=superuser))


@dataclass(frozen=True)
class Effect:
    """Что изменилось в строке, которую не правили: «вместе с этим изменится»."""

    row: str
    before: str
    after: str
    partial_before: bool
    partial_after: bool


@dataclass(frozen=True)
class Preview:
    access: dict[str, str]
    fields: list[str]
    reached: dict[str, str]
    together: list[Effect] = field(default_factory=list)

    def unmet(self, levels: Mapping[str, str]) -> dict[str, str]:
        """Строки, чей итоговый уровень не тот, что просили (выше — «нельзя без», ниже — держит
        другой раздел)."""
        return {row: got for row, got in self.reached.items() if got != levels[row]}


def preview(
    access: Mapping[str, str],
    fields: Iterable[str],
    levels: Mapping[str, str] | None = None,
    flags: Mapping[str, bool] | None = None,
    *,
    superuser: bool = False,
) -> Preview:
    """Правка «до и после»: новая матрица, уровни правленых строк и остальные строки, которые
    изменились вместе с ними."""
    levels = levels or {}
    new_access, new_fields = apply_changes(access, fields, levels, flags)
    before = project(access, fields, superuser=superuser)
    after = project(new_access, new_fields, superuser=superuser)
    together = [
        Effect(key, before[key].level, state.level, before[key].partial, state.partial)
        for key, state in after.items()
        if key not in levels
        and (state.level, state.partial) != (before[key].level, before[key].partial)
    ]
    return Preview(new_access, new_fields, {row: after[row].level for row in levels}, together)
