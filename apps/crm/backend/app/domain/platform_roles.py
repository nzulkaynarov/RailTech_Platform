"""Роли Платформы как данные: вычисление прав по каталогу (ADR-0012, CRM-01 → R-1).

Каталог возможностей — сгенерированный из `packages/contracts/platform-rbac.yaml` модуль
`platform_roles_generated.py`; здесь правила поверх него (чистые функции, без I/O):

- роль = матрица `access` (раздел -> `full|read`, скрытые не хранятся) и `restricted_fields`;
- права сотрудника = объединение его ролей: максимум по разделу и объединение полей;
- права CRM (casbin) и ERP (`Permission`) вычисляются из каталога по разделу и уровню (уровень
  `full` включает `read`); поле с ограничением открывает права ERP из каталога;
- базовая роль CRM `admin|manager|viewer` — лишь признак (D1-8, B-014): «последний администратор»,
  кого можно назначить на лида, замещающий, режим интерфейса старого фронта. Прав она не даёт —
  права сотрудника с ролями Платформы только из матриц его ролей (`Principal.rbac_roles`). Признак
  вычисляется из той же матрицы (`CRM_BASE_ROLE_BY_ACCESS`: `admin: full` — admin,
  `crm.leads: full` — manager, иначе viewer), без привязки к коду роли; у сотрудника берётся
  старшая (admin > manager > viewer);
- права EDS (`eds_permissions_of`) вычисляются так же, по `EDS_BACKEND`; неактивный сотрудник —
  пустой список; CRM публикует их в `identity.user.*` как `permissions.eds` (задача E4);
- провижининг ERP: `permissions` = вычисленный набор, `role_codes = []`; суперпользователь ERP —
  только у владельца платформы (пометка `users.is_platform_owner`, ДОСТ-2; до C2);
  пользовательская роль с
  `admin: full` (базовая роль CRM `admin` по `by_access`) получает в ERP лишь права своих разделов
  (Q-R1c-1 п. 5).
"""

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from app.domain.erp_permissions import ERP_PERMISSIONS, ErpAccess
from app.domain.platform_roles_generated import (
    CRM_BACKEND,
    CRM_BASE_ROLE_BY_ACCESS,
    CRM_BASE_ROLE_BY_CODE,
    EDS_BACKEND,
    ERP_BACKEND,
    FIELD_ERP_BACKEND,
    RESOURCE_KEYS,
    RESOURCE_LEVELS,
    ROLE_ACCESS,
    ROLE_NAMES,
    ROLE_RESTRICTED_FIELDS,
    SYSTEM_ROLE_CODES,
    TEMPLATE_ROLE_CODES,
)

__all__ = [
    "LEGACY_ROLE_CODES",
    "POLICY_DOMAIN",
    "PUBLISHED_SECTION_PREFIXES",
    "SUBJECT_PREFIX",
    "TEMPLATE_PREFIX",
    "AccessDiff",
    "BaseRolesNotExpressibleError",
    "DerivedAccess",
    "RoleGrant",
    "check_spec",
    "crm_policies",
    "default_roles",
    "derive_access",
    "diff_access",
    "eds_catalog_fingerprint",
    "eds_permissions_for",
    "eds_permissions_of",
    "erp_access_for",
    "erp_catalog_fingerprint",
    "erp_permissions_for",
    "exceeding",
    "keep_narrowed",
    "legacy_code",
    "matrix_from_base_roles",
    "merge_access",
    "normalize_position",
    "role_code_for",
    "role_subject",
]

Level = Literal["full", "read"]

POSITION_MAX_LEN: Final = 120
TEMPLATE_PREFIX: Final = "tpl:"
SUBJECT_PREFIX: Final = "pr:"
POLICY_DOMAIN: Final = "crm"
# Коды ролей каталога без префикса `tpl:` (порядок MANAGER, DIRECTOR, SUPPLY, ENGINEER, ACCOUNTANT,
# ADMIN); публичного поля с кодами в API больше нет (удалено в R-1b).
LEGACY_ROLE_CODES: Final[tuple[str, ...]] = tuple(CRM_BASE_ROLE_BY_CODE)
_LEVEL_RANK: Final[dict[str, int]] = {"read": 1, "full": 2}
# Старшинство базовых ролей CRM при нескольких ролях.
_CRM_RANK: Final[tuple[str, ...]] = ("admin", "manager", "viewer")


@dataclass(frozen=True, slots=True)
class RoleGrant:
    """Что роль даёт сотруднику: код (если есть), матрица и поля с ограничением."""

    access: Mapping[str, str]
    restricted_fields: Sequence[str] = ()
    code: str | None = None


@dataclass(frozen=True, slots=True)
class DerivedAccess:
    """Что вычисляется из набора ролей Платформы сотрудника."""

    crm_role: str
    platform_access: tuple[str, ...]
    erp_role_codes: tuple[str, ...]
    erp_permissions: tuple[str, ...]
    access: Mapping[str, str]
    restricted_fields: tuple[str, ...]
    crm_permissions: frozenset[tuple[str, str]]


# --- коды и субъекты ---------------------------------------------------------------------------


def role_code_for(legacy: str) -> str:
    """Код роли в `platform_roles.code` по старому коду: системные как есть, шаблоны `tpl:<код>`."""
    return legacy if legacy in SYSTEM_ROLE_CODES else TEMPLATE_PREFIX + legacy


def legacy_code(code: str | None) -> str | None:
    """Старый код (`MANAGER`, `ADMIN`, ...) по коду роли; у созданных администратором — `None`."""
    if code is None:
        return None
    legacy = code.removeprefix(TEMPLATE_PREFIX) if code.startswith(TEMPLATE_PREFIX) else code
    in_catalog = legacy in TEMPLATE_ROLE_CODES or legacy in SYSTEM_ROLE_CODES
    return legacy if in_catalog and role_code_for(legacy) == code else None


def role_subject(role_id: int) -> str:
    """Субъект casbin роли Платформы."""
    return f"{SUBJECT_PREFIX}{role_id}"


def normalize_position(value: str | None) -> str | None:
    """Должность (SPEC-v3 §4.3): обрезанный текст ≤ 120 символов; пусто — `None`."""
    text = (value or "").strip()
    if len(text) > POSITION_MAX_LEN:
        raise ValueError(f"position is longer than {POSITION_MAX_LEN} characters")
    return text or None


def default_roles() -> list[dict[str, object]]:
    """Системные роли и шаблоны каталога строками `platform_roles` (тесты, сверка миграции)."""
    rows: list[dict[str, object]] = []
    for code in (*SYSTEM_ROLE_CODES, *TEMPLATE_ROLE_CODES):
        rows.append(
            {
                "code": role_code_for(code),
                "name": ROLE_NAMES[code]["ru"],
                "is_system": code in SYSTEM_ROLE_CODES,
                "access": dict(ROLE_ACCESS[code]),
                "restricted_fields": list(ROLE_RESTRICTED_FIELDS[code]),
            }
        )
    return rows


# --- проверка черновика роли -------------------------------------------------------------------


def check_spec(
    access: Mapping[str, str], restricted_fields: Iterable[str]
) -> tuple[dict[str, str], list[str]]:
    """Матрица и поля роли в каноническом виде; неизвестный раздел или уровень вне `levels`
    раздела, неизвестное поле — `ValueError` (422)."""
    for resource, level in access.items():
        if resource not in RESOURCE_LEVELS:
            raise ValueError(f"unknown resource: {resource}")
        if level not in RESOURCE_LEVELS[resource]:
            raise ValueError(f"level {level!r} is not allowed for {resource}")
    fields = set(restricted_fields)
    unknown = fields - set(FIELD_ERP_BACKEND)
    if unknown:
        raise ValueError(f"unknown restricted fields: {sorted(unknown)}")
    return (
        {key: access[key] for key in RESOURCE_KEYS if key in access},
        [name for name in FIELD_ERP_BACKEND if name in fields],
    )


# --- объединение и вычисление ------------------------------------------------------------------


def merge_access(grants: Iterable[RoleGrant]) -> dict[str, str]:
    """Объединение матриц: максимум по разделу (full > read), порядок каталога."""
    merged: dict[str, str] = {}
    for grant in grants:
        for resource, level in grant.access.items():
            if _LEVEL_RANK.get(level, 0) > _LEVEL_RANK.get(merged.get(resource, ""), 0):
                merged[resource] = level
    return {key: merged[key] for key in RESOURCE_KEYS if key in merged}


def keep_narrowed(
    row: tuple[Mapping[str, str], Sequence[str]],
    base: tuple[Mapping[str, str], Sequence[str]],
    new: tuple[Mapping[str, str], Sequence[str]],
) -> tuple[dict[str, str], list[str]]:
    """Личная строка после правки набора: `row` — строка до правки, `base` и `new` — объединение
    наборов человека до и после. Где строка не ниже `base`, она следует за наборами; суженное
    вручную (раздел ниже `base`, снятое поле) остаётся не выше прежнего — правка набора не
    возвращает отнятое, это делает только запись прав человека."""
    access: dict[str, str] = {}
    for resource, level in new[0].items():
        have = row[0].get(resource, "")
        rank = _LEVEL_RANK.get(have, 0)
        if rank >= _LEVEL_RANK.get(base[0].get(resource, ""), 0) or rank >= _LEVEL_RANK[level]:
            access[resource] = level
        elif rank:
            access[resource] = have
    fields = [f for f in new[1] if f in row[1] or f not in base[1]]
    return access, fields


# Минимальные матрицы базовых ролей CRM: по каждому разделу наименьший уровень, при котором права
# роли до заведения строки (casbin CRM и права ERP `erp_access`) остаются подмножеством прав после
# (`test_base_roles_matrix`). Набор MANAGER не берём: он шире (контракты, подписание, финансы,
# реестры EDS). Неустранимое лишнее: `people.read` ERP (даёт `crm.leads`), `files.upload` EDS
# (даёт `crm.clients: full`), `documents:read` и `kb:read` у viewer; список — `GAINS` в тесте.
# `manager`: лиды и их ведение, клиенты и сделки (+ расчёт ERP). `viewer`: чтение лидов и клиентов
# (+ каталог ERP).
_BASE_ACCESS: Final[dict[str, dict[str, str]]] = {
    "manager": {"crm.leads": "full", "crm.clients": "full"},
    "viewer": {"crm.leads": "read", "crm.clients": "read"},
}
# Разделы ERP тех же ролей добавляются, только если у человека есть доступ к ERP: иначе заведение
# строки выдало бы ему учётную запись ERP (`platform_access`, провижининг).
_BASE_ERP_ACCESS: Final[dict[str, dict[str, str]]] = {
    "manager": {"erp.calc": "full"},
    "viewer": {"erp.stock": "read"},
}
# Что первая запись добавляет сверх прежних прав базовых ролей (ключи — слова для экрана; сверка с
# расчётом по политикам — `GAINS` в тесте): раздел матрицы тянет права, которых у роли не было.
# Ролей может быть несколько: добавится только то, чего нет ни у одной из них.
_BASE_ADDS: Final[dict[str, tuple[str, ...]]] = {
    "manager": ("files_upload",),
    "viewer": ("documents_read", "kb_read"),
}
# Из ключей выше — что роль уже имела: у менеджера чтение документов и базы знаний есть
_BASE_HAS: Final[dict[str, tuple[str, ...]]] = {
    "manager": ("documents_read", "kb_read"),
}
_BASE_ERP_ADDS: Final[tuple[str, ...]] = ("people_read",)


def base_roles_adds(
    roles: Iterable[str], platform_access: Iterable[str] = ("crm", "erp")
) -> list[str]:
    """Что добавит заведение личной строки человеку с этими базовыми ролями: разница между прежними
    действующими правами (все роли вместе) и выведенной матрицей (`matrix_from_base_roles`)."""
    held = set(roles) & set(_BASE_ACCESS)
    found = {key for role in held for key in _BASE_ADDS[role]}
    found -= {key for role in held for key in _BASE_HAS.get(role, ())}
    if held and "erp" in set(platform_access):
        found.update(_BASE_ERP_ADDS)
    return sorted(found)


class BaseRolesNotExpressibleError(ValueError):
    """Права человека без личной строки нельзя записать матрицей без потери: строку лениво не
    заводят (ACCESS-PERSON-ROW). `reason`: `admin` — у базовой роли `admin` CRM `*:*`, матрица
    каталога его не вмещает; `erp_roles` — выбраны системные роли ERP, права которых ведёт ERP."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def matrix_from_base_roles(
    roles: Iterable[str],
    erp_role_codes: Iterable[str] = (),
    platform_access: Iterable[str] = ("crm", "erp"),
) -> tuple[dict[str, str], list[str]]:
    """Матрица и поля сотрудника без личной строки — по его базовым ролям CRM. Заводя строку, права
    нельзя отнять: у личной строки базовые роли CRM права уже не дают (`Principal.rbac_roles`),
    поэтому матрица обязана покрыть всё, что человек имел (`test_base_roles_matrix`), и добавляет
    минимум (`_BASE_ACCESS`); заведение строки владелец подтверждает вторым фактором. Пусто — всё
    «нет». Разделы ERP — только если у человека есть доступ к ERP (`platform_access`). `admin` и
    выбранные роли ERP матрицей не выражаются — `BaseRolesNotExpressibleError`."""
    held = set(roles)
    if "admin" in held:
        raise BaseRolesNotExpressibleError("admin")
    if list(erp_role_codes):
        raise BaseRolesNotExpressibleError("erp_roles")
    with_erp = "erp" in set(platform_access)
    grants = [
        RoleGrant({**_BASE_ACCESS[role], **(_BASE_ERP_ACCESS[role] if with_erp else {})}, (), None)
        for role in sorted(held & set(_BASE_ACCESS))
    ]
    if not grants:
        return {}, []
    return merge_access(grants), []


#: Отметки, которые только ограничивают (не выдают права): их включение не требует второго фактора.
RESTRICTING_FIELDS: Final[frozenset[str]] = frozenset({"catalog_own_only"})


def exceeding(
    have: Mapping[str, str],
    have_fields: Iterable[str],
    want: Mapping[str, str],
    want_fields: Iterable[str],
) -> tuple[list[str], list[str]]:
    """Что в желаемом доступе выше имеющегося: (разделы, поля с ограничением), порядок каталога.

    Шкала `нет < read < full` (`_LEVEL_RANK`); раздел выше, если его уровень в `want` старше, чем в
    `have`; поле — если оно есть в `want_fields` и нет в `have_fields`."""
    sections = [
        key
        for key in RESOURCE_KEYS
        if _LEVEL_RANK.get(want.get(key, ""), 0) > _LEVEL_RANK.get(have.get(key, ""), 0)
    ]
    held = set(have_fields)
    # Отметка-ограничение (`catalog_own_only`) сужает права, а не повышает: на «выше» она не влияет.
    fields = [
        name
        for name in dict.fromkeys(want_fields)
        if name not in held and name not in RESTRICTING_FIELDS
    ]
    # Ограниченный выдающий не снимает отметку с другого: каталог без неё шире его собственного.
    wanted = set(want_fields)
    # «Каталог» дают несколько разделов (stock, calc, EDS): смотрим на итоговое право чтения.
    if "catalog.read" in erp_permissions_for(want, ()):
        fields += [name for name in RESTRICTING_FIELDS if name in held and name not in wanted]
    return sections, fields


def _merge_fields(grants: Iterable[RoleGrant]) -> tuple[str, ...]:
    held = {name for grant in grants for name in grant.restricted_fields}
    return tuple(name for name in FIELD_ERP_BACKEND if name in held)


def _accumulated(
    table: Mapping[str, Mapping[str, tuple[str, ...]]], resource: str, level: str
) -> list[str]:
    """Права раздела на уровне: объединение списков уровней не выше заданного (full ⊇ read)."""
    rows = table.get(resource, {})
    return [
        perm
        for lv, perms in rows.items()
        if _LEVEL_RANK[lv] <= _LEVEL_RANK[level]
        for perm in perms
    ]


def crm_policies(access: Mapping[str, str]) -> frozenset[tuple[str, str]]:
    """Права CRM `(ресурс, действие)` по матрице: `leads:read` -> `("leads", "read")`."""
    pairs: set[tuple[str, str]] = set()
    for resource, level in access.items():
        for perm in _accumulated(CRM_BACKEND, resource, level):
            res, _, action = perm.partition(":")
            pairs.add((res, action))
    return frozenset(pairs)


def erp_permissions_for(access: Mapping[str, str], fields: Iterable[str]) -> tuple[str, ...]:
    """Права ERP по матрице и полям с ограничением, в порядке каталога ERP."""
    granted = {
        p for resource, level in access.items() for p in _accumulated(ERP_BACKEND, resource, level)
    }
    granted |= {p for name in fields for p in FIELD_ERP_BACKEND.get(name, ())}
    return tuple(p for p in ERP_PERMISSIONS if p in granted)


def eds_permissions_for(access: Mapping[str, str]) -> tuple[str, ...]:
    """Права EDS по матрице: объединение кодов разделов на их уровне (full ⊇ read), по алфавиту."""
    granted = {
        p for resource, level in access.items() for p in _accumulated(EDS_BACKEND, resource, level)
    }
    return tuple(sorted(granted))


# Разделы каталога, которые CRM публикует в `identity.user.*` (`permissions.sections`): модулей EDS
# и ERP по префиксу ключа. Остальное (CRM, чаты, настройки) подписчикам не нужно.
PUBLISHED_SECTION_PREFIXES: Final = ("eds.", "erp.")


def eds_catalog_fingerprint(
    backend: Mapping[str, Mapping[str, tuple[str, ...]]] = EDS_BACKEND,
    role_access: Mapping[str, Mapping[str, str]] = ROLE_ACCESS,
    system_codes: Iterable[str] = SYSTEM_ROLE_CODES,
    template_codes: Iterable[str] = TEMPLATE_ROLE_CODES,
) -> str:
    """Отпечаток (sha256) части каталога, от которой зависит `permissions.eds` в `identity.user.*`.

    Входит: действующий состав кодов EDS по каждому разделу и уровню (с учётом `full ⊇ read`; пустые
    уровни и разделы не считаются), права EDS системных ролей и шаблонов ролей (`tpl:<код>`, B-005:
    их матрица из каталога) по их матрицам. Не входит: права CRM
    и ERP, названия, описания, порядок записей и комментарии каталога — их правка отпечаток не
    меняет. Роли с произвольной матрицей — данные, их правки идут обычными событиями сотрудника.
    С D1-8 входят и опубликованные разделы (`permissions.sections`: ключи `eds.*`/`erp.*`) всех
    ролей каталога, системных и шаблонов `tpl:*`, с уровнями: правка раздела `erp.calc.*` меняет
    отпечаток. `v` — версия формата отпечатка, не содержимое."""
    effective = {
        resource: {
            level: sorted(set(_accumulated(backend, resource, level))) for level in ("read", "full")
        }
        for resource in backend
    }
    effective = {
        resource: {lv: codes for lv, codes in levels.items() if codes}
        for resource, levels in effective.items()
    }

    def of_roles(codes: Iterable[str]) -> dict[str, list[str]]:
        return {
            code: sorted(
                {
                    perm
                    for resource, level in role_access.get(code, {}).items()
                    for perm in _accumulated(backend, resource, level)
                }
            )
            for code in sorted(set(codes))
        }

    payload = {
        # 4 — RESP-2: снимок несёт `is_service`, все сотрудники публикуются заново;
        # 3 — D1-8: снимок несёт и `permissions.sections` (опубликованные разделы всех ролей);
        # 2 — B-005: шаблоны `tpl:*` в отпечатке. Номер — версия формата, не содержимое.
        "v": 4,
        "backend": {r: lv for r, lv in sorted(effective.items()) if lv},
        "system_roles": of_roles(system_codes),
        "role_templates": of_roles(template_codes),
        "role_sections": {
            code: {
                resource: level
                for resource, level in sorted(role_access.get(code, {}).items())
                if resource.startswith(PUBLISHED_SECTION_PREFIXES)
            }
            for code in sorted(role_access)
        },
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


#: Версия формата провижининга ERP: растёт при смене состава или смысла полезной нагрузки — воркер
#: при старте ставит провижининг всем с доступом к ERP (3: должность; 4: `is_service`; 5: RESP-3 —
#: владелец уходит как `backoffice` с правами наборов и признаком `superuser`).
ERP_PROVISION_VERSION = 5


def erp_catalog_fingerprint() -> str:
    """Отпечаток части каталога, от которой зависят права ERP сотрудника (провижининг, D2-1).

    Тот же расчёт, что у EDS (`eds_catalog_fingerprint`) по `ERP_BACKEND`, плюс права ERP полей с
    ограничением (`FIELD_ERP_BACKEND`). Смена отпечатка = «провижинить заново всех с доступом к ERP»
    (`services/identity_catalog.py`). `v` растёт и при смене состава провижининга."""
    payload = {
        "v": ERP_PROVISION_VERSION,
        "backend": eds_catalog_fingerprint(ERP_BACKEND),
        "fields": {name: sorted(codes) for name, codes in sorted(FIELD_ERP_BACKEND.items())},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def eds_permissions_of(grants: Iterable[RoleGrant], *, is_active: bool = True) -> tuple[str, ...]:
    """Права EDS сотрудника по его ролям: максимум по разделу, объединение кодов; неактивный и
    сотрудник без ролей — пусто (`user.permissions.eds`, sso-token.md, токен для EDS)."""
    roles = list(grants)
    if not is_active or not roles:
        return ()
    return eds_permissions_for(merge_access(roles))


def _meets(access: Mapping[str, str], condition: str) -> bool:
    resource, _, level = condition.partition(":")
    return _LEVEL_RANK.get(access.get(resource, ""), 0) >= _LEVEL_RANK[level]


def role_crm_base(grant: RoleGrant) -> str:
    """Базовая роль CRM одной роли — признак по матрице, не по коду роли (D1-8): шаблон
    «Бухгалтер» без `crm.leads` — `viewer`, а не `manager`, как в версии 1."""
    for role in ("admin", "manager"):
        if any(_meets(grant.access, c) for c in CRM_BASE_ROLE_BY_ACCESS.get(role, ())):
            return role
    return "viewer"


def handles_leads(grants: Iterable[RoleGrant]) -> bool:
    """Право вести лиды по матрицам ролей (`crm.leads: full`), а не по базовой роли: у админа
    с лидами старшая базовая роль — `admin`, но лиды ему поручены (СОТР-1)."""
    access = merge_access(grants)
    return any(_meets(access, c) for c in CRM_BASE_ROLE_BY_ACCESS.get("manager", ()))


def derive_access(grants: Iterable[RoleGrant]) -> DerivedAccess:
    """Доступ по непустому набору ролей Платформы: объединение матриц и полей."""
    roles = list(grants)
    if not roles:
        raise ValueError("platform roles must not be empty")
    access = merge_access(roles)
    fields = _merge_fields(roles)
    return DerivedAccess(
        crm_role=min((role_crm_base(r) for r in roles), key=_CRM_RANK.index),
        platform_access=("crm", "erp"),
        erp_role_codes=(),
        erp_permissions=erp_permissions_for(access, fields),
        access=access,
        restricted_fields=fields,
        crm_permissions=crm_policies(access),
    )


def erp_access_for(grants: Iterable[RoleGrant], *, is_owner: bool = False) -> ErpAccess:
    """Роль и права провижининга ERP: `backoffice` с `permissions` из наборов человека (`role_codes`
    пусты). Владелец платформы (пометка на человеке, ДОСТ-2) — тот же `backoffice` со своими правами
    плюс `superuser` для настроек до C2 (RESP-3, решение архитектора 2026-12-21): права по заявке,
    сделке, лиду и КП суперпользователь не даёт, их держит набор (например, DIRECTOR). Базовая роль
    CRM `admin` у роли с `admin: full` суперпользователя ERP не даёт (Q-R1c-1 п.5)."""
    roles = list(grants)
    derived = derive_access(roles)
    return ErpAccess("backoffice", derived.erp_permissions, superuser=is_owner)


# --- последствия изменения (preview) -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccessDiff:
    """Разница матриц: разделы `(раздел, уровень)` и поля с ограничением."""

    gained: list[tuple[str, str]]
    lost: list[tuple[str, str]]
    fields_gained: list[str]
    fields_lost: list[str]


def diff_access(
    before: Mapping[str, str],
    after: Mapping[str, str],
    before_fields: Iterable[str] = (),
    after_fields: Iterable[str] = (),
) -> AccessDiff:
    """Что сотрудник получит и потеряет.

    Получит — раздел впервые или с более высоким уровнем (уровень «после»); потеряет — раздел
    пропал или уровень снижен (уровень «до»)."""
    gained: list[tuple[str, str]] = []
    lost: list[tuple[str, str]] = []
    for resource in RESOURCE_KEYS:
        was = _LEVEL_RANK.get(before.get(resource, ""), 0)
        now = _LEVEL_RANK.get(after.get(resource, ""), 0)
        if now > was:
            gained.append((resource, after[resource]))
        elif now < was:
            lost.append((resource, before[resource]))
    held_before, held_after = set(before_fields), set(after_fields)
    return AccessDiff(
        gained=gained,
        lost=lost,
        fields_gained=[f for f in FIELD_ERP_BACKEND if f in held_after - held_before],
        fields_lost=[f for f in FIELD_ERP_BACKEND if f in held_before - held_after],
    )
