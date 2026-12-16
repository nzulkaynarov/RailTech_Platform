"""Сборка ответов «Что может человек» (ДОСТ-1): карточка, таблица «Кто что может», предупреждения.

Чистые функции без сети: данные (люди, роли, зоны, подпись) приносит `app/api/capabilities.py`.
Права не меняются.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from app.capabilities import (
    CAPABILITIES,
    FREE_FOR_ALL,
    GROUPS,
    RowState,
    at_least,
    evaluate,
    held_by,
    summarize,
)
from app.capabilities_generated import DATA
from app.capability_write import max_grantable, settable_levels
from app.rbac import intersect
from app.schemas import RoleRef
from app.schemas_capabilities import (
    CapabilityAction,
    CapabilityAuthority,
    CapabilityFlag,
    CapabilityGroup,
    CapabilityLevelActions,
    CapabilityMatrix,
    CapabilityPerson,
    CapabilityRow,
    CapabilitySummary,
    CapabilityText,
    CapabilityWarning,
    CapabilityZone,
    EmployeeCapabilities,
    MatrixCapability,
    MatrixCell,
    MatrixEmployee,
    MatrixGroup,
)
from app.schemas_eds_signing import SigningAuthority
from app.schemas_profile import DeputyPeriod
from app.schemas_zones import ZoneText

OTHERS_MAX = 5
_EXCEPTIONAL = "exceptional"


@dataclass(frozen=True)
class RoleView:
    """Роль для расчёта: то, что нужно `app.rbac`, плюс системная ли она и её код."""

    id: int
    name: str
    system: bool
    code: str | None
    access: Mapping[str, str]
    restricted_fields: Sequence[str]
    # Набор даёт пометку владельца: только он «приносит» суперпользователя ERP в «из каких ролей»
    grants_owner: bool = False

    def ref(self) -> RoleRef:
        return RoleRef(id=str(self.id), name=self.name, system=self.system, code=self.code)


@dataclass
class Person:
    id: str
    name: str
    initials: str
    position: str | None
    avatar_url: str | None
    roles: list[RoleView]
    deputy: DeputyPeriod | None = None
    is_owner: bool = False
    # Личная строка прав человека — действующая матрица (ADR-0033 п. 2): когда она есть, строки
    # считаются по ней, а `roles` — только «откуда» (наборы, которыми строка была заполнена).
    personal: RoleView | None = None
    version: int | None = None
    # Строки нет, и лениво её завести нельзя (CRM: `admin` по базовой роли или роли ERP): `admin`
    # | `erp_roles`; права меняют набором ролей, экран показывает объяснение вместо редактора
    access_refusal: str | None = None
    # Строки нет: что её заведение добавит сверх прежних прав (ключи для экрана)
    access_adds: list[str] = field(default_factory=list)
    states: dict[str, RowState] = field(default_factory=dict)

    @property
    def effective(self) -> list[RoleView]:
        return [self.personal] if self.personal is not None else self.roles

    def ref(self) -> CapabilityPerson:
        return CapabilityPerson(
            id=self.id,
            name=self.name,
            initials=self.initials,
            position=self.position,
            avatar_url=self.avatar_url,
        )


@dataclass(frozen=True)
class GrantReader:
    """Кто читает карточку: матрица и поля, по которым считается «максимальный уровень, который
    можно выдать» (подсказка экрану, право решает CRM при записи)."""

    access: Mapping[str, str]
    fields: Sequence[str]
    owner: bool


@dataclass(frozen=True)
class Extras:
    """Подпись и зоны по сотрудникам; `known = False` — читать их было нечем (нет раздела)."""

    signing_known: bool = False
    signing: Mapping[str, list[CapabilityAuthority]] = field(default_factory=dict)
    zones_known: bool = False
    zones: Mapping[str, list[CapabilityZone]] = field(default_factory=dict)


def _text(raw: Mapping[str, str]) -> CapabilityText:
    return CapabilityText(ru=raw["ru"], uz=raw["uz"], en=raw["en"])


def prepare(people: Iterable[Person]) -> list[Person]:
    """Считает строки каталога каждого сотрудника по объединению его ролей."""
    out = list(people)
    for person in out:
        person.states = evaluate(held_by(person.effective, owner=person.is_owner))
    return out


def _from_roles(person: Person, cap_key: str) -> list[RoleRef]:
    """Роли, каждая из которых сама по себе даёт этой строке уровень выше «нет»."""
    refs: list[RoleRef] = []
    if person.states[cap_key].level == "none":
        return refs  # ручная правка могла забрать то, что давал набор
    for role in person.roles:
        owner = person.is_owner and role.grants_owner
        if person.personal is not None:  # набор — только в пределах личной строки
            access, fields = intersect(role.access, role.restricted_fields, person.personal)
            role = replace(role, access=access, restricted_fields=fields)
        if evaluate(held_by([role], owner=owner))[cap_key].level != "none":
            refs.append(role.ref())
    return refs


def _row(
    cap: Mapping[str, Any],
    person: Person,
    everyone: Sequence[Person],
    *,
    with_others: bool,
    reader: GrantReader | None = None,
) -> CapabilityRow:
    state = person.states[cap["key"]]
    others: list[Person] = []
    if with_others and state.level != "none":
        others = [
            p
            for p in everyone
            if p.id != person.id and at_least(p.states[cap["key"]].level, state.level)
        ]
    return CapabilityRow(
        key=cap["key"],
        group=cap["group"],
        name=_text(cap["name"]),
        level=state.level,
        partial=state.partial,
        levels=[
            CapabilityLevelActions(
                level=level["level"],
                actions=[
                    CapabilityAction(
                        key=a["key"],
                        text=_text(a["text"]),
                        on=state.on[a["key"]],
                        gates=list(a["gates"]),
                    )
                    for a in level["actions"]
                ],
            )
            for level in cap["levels"]
        ],
        from_roles=_from_roles(person, cap["key"]),
        others=[p.ref() for p in others[:OTHERS_MAX]],
        others_total=len(others),
        **_grant_hint(cap["key"], reader),
        **_row_flags(cap["key"], person, reader),
    )


_WRITE = DATA["write"]
FLAG_ROWS: dict[str, str] = _WRITE["flag_rows"]


def _row_flags(key: str, person: Person, reader: GrantReader | None) -> dict[str, Any]:
    """Отметки-ограничения строки и включены ли они у человека (по его личной строке прав)."""
    if reader is None:
        return {}
    held = set(person.personal.restricted_fields) if person.personal is not None else set()
    flags = [
        CapabilityFlag(field=name, name=_text(_WRITE["flag_names"][name]), on=name in held)
        for name, row in FLAG_ROWS.items()
        if row == key
    ]
    return {"flags": flags} if flags else {}


def _grant_hint(key: str, reader: GrantReader | None) -> dict[str, Any]:
    """«Правится ли» строка и «максимальный уровень, который может выдать читающий»."""
    if reader is None:
        return {}
    return {
        "editable": bool(settable_levels(key)),
        "max_level": max_grantable(key, reader.access, reader.fields, owner=reader.owner),
    }


def has_deputy(person: Person, today: date) -> bool:
    return person.deputy is not None and person.deputy.date_to >= today.isoformat()


def warnings(
    everyone: Sequence[Person], extras: Extras, today: date, *, only: str | None = None
) -> list[CapabilityWarning]:
    """«Единственный, кто решает» и «никто не решает». Виза без права подписи — не проблема."""
    found: list[CapabilityWarning] = []
    for cap in CAPABILITIES:
        key = cap["key"]
        if key == _EXCEPTIONAL or not any(lv["level"] == "decide" for lv in cap["levels"]):
            continue
        holders = [p for p in everyone if p.states[key].level == "decide"]
        if not holders:
            if only is None:
                found.append(CapabilityWarning(code="nobody_decides", capability=key))
        elif len(holders) == 1 and (only is None or holders[0].id == only):
            found.append(
                CapabilityWarning(
                    code="only_decider",
                    capability=key,
                    person=holders[0].ref(),
                    has_deputy=has_deputy(holders[0], today),
                )
            )
    return found


def new_warnings(
    everyone: Sequence[Person],
    person_id: str,
    after: Mapping[str, RowState],
    extras: Extras,
    today: date,
) -> list[CapabilityWarning]:
    """Предупреждения, которых до правки не было: «единственный, кто решает» и «никто не решает»,
    если строки человека станут `after`. Человека нет в списке (отключён) — компания не меняется."""
    before = warnings(everyone, extras, today)
    changed = [p for p in everyone if p.id != person_id]
    current = next((p for p in everyone if p.id == person_id), None)
    if current is None:
        return []
    ghost = replace(current, states=dict(after))
    seen = {(w.code, w.capability, w.person.id if w.person else None) for w in before}
    return [
        w
        for w in warnings([*changed, ghost], extras, today)
        if (w.code, w.capability, w.person.id if w.person else None) not in seen
    ]


def card(
    person: Person,
    everyone: Sequence[Person],
    extras: Extras,
    today: date,
    *,
    with_others: bool = True,
    grantors: list[CapabilityPerson] | None = None,
    reader: GrantReader | None = None,
) -> EmployeeCapabilities:
    """Карточка «Что может этот человек»: итог словами, строки по шагам, подпись, зоны."""
    summary = summarize(person.states)
    by_group: dict[str, list[CapabilityRow]] = {g["key"]: [] for g in GROUPS}
    for cap in CAPABILITIES:
        by_group[cap["group"]].append(
            _row(cap, person, everyone, with_others=with_others, reader=reader)
        )
    zones = extras.zones.get(person.id, [])
    return EmployeeCapabilities(
        employee=person.ref(),
        roles=[r.ref() for r in person.roles],
        summary=CapabilitySummary(
            does=CapabilityText(**summary.does) if summary.does else None,
            decides=CapabilityText(**summary.decides) if summary.decides else None,
            lacks=CapabilityText(**summary.lacks) if summary.lacks else None,
        ),
        groups=[
            CapabilityGroup(
                key=g["key"], step=_text(g["step"]), name=_text(g["name"]), rows=by_group[g["key"]]
            )
            for g in GROUPS
        ],
        signing_known=extras.signing_known,
        signing=extras.signing.get(person.id, []),
        zones_known=extras.zones_known,
        zones=zones,
        deputy=person.deputy,
        warnings=warnings(everyone, extras, today, only=person.id) if with_others else [],
        free_for_all=_text(FREE_FOR_ALL),
        grantors=grantors,
        version=person.version,
        access_refusal=person.access_refusal,
        access_adds=(person.access_adds or None) if person.version == 0 else None,
    )


def matrix(everyone: Sequence[Person], extras: Extras, today: date) -> CapabilityMatrix:
    """Таблица «Кто что может» по действующим сотрудникам."""
    groups = [
        MatrixGroup(
            key=g["key"],
            step=_text(g["step"]),
            name=_text(g["name"]),
            capabilities=[
                MatrixCapability(
                    key=cap["key"],
                    name=_text(cap["name"]),
                    levels=[lv["level"] for lv in cap["levels"]],
                )
                for cap in CAPABILITIES
                if cap["group"] == g["key"]
            ],
        )
        for g in GROUPS
    ]
    return CapabilityMatrix(
        groups=groups,
        employees=[
            MatrixEmployee(
                person=p.ref(),
                roles=[r.ref() for r in p.roles],
                cells={
                    key: MatrixCell(level=s.level, partial=s.partial) for key, s in p.states.items()
                },
                signing=extras.signing.get(p.id, []),
                zones=extras.zones.get(p.id, []),
                deputy=p.deputy,
            )
            for p in everyone
        ],
        signing_known=extras.signing_known,
        zones_known=extras.zones_known,
        warnings=warnings(everyone, extras, today),
        free_for_all=_text(FREE_FOR_ALL),
    )


def zones_by_person(raw_zones: Iterable[Mapping[str, Any]]) -> dict[str, list[CapabilityZone]]:
    """Зоны CRM -> по сотруднику: где он ответственный, замещающий или куратор."""
    out: dict[str, list[CapabilityZone]] = {}
    for zone in raw_zones:
        if not zone.get("is_active", True):
            continue
        for role, key in (
            ("responsible", "responsible"),
            ("deputy", "deputy"),
            ("curator", "curator"),
        ):
            holder = zone.get(key)
            if not isinstance(holder, Mapping) or not holder.get("is_active", True):
                continue
            valid_to = zone.get("valid_to")
            out.setdefault(str(holder["id"]), []).append(
                CapabilityZone(
                    id=str(zone["id"]),
                    code=str(zone["code"]),
                    name=ZoneText.model_validate(zone["name"]),
                    role=role,
                    valid_to=str(valid_to) if valid_to else None,
                )
            )
    return out


def authorities_by_person(
    items: Iterable[SigningAuthority],
) -> dict[str, list[CapabilityAuthority]]:
    """Действующие права подписи EDS -> по держателю (`status` active или expiring)."""
    out: dict[str, list[CapabilityAuthority]] = {}
    for item in items:
        if item.status not in ("active", "expiring"):
            continue
        out.setdefault(item.holder.id, []).append(
            CapabilityAuthority(
                id=str(item.id),
                kinds=list(item.kinds),
                limit=item.limit,
                basis=item.basis,
                basis_number=item.basis_number,
                valid_to=item.valid_to.isoformat() if item.valid_to else None,
            )
        )
    return out
