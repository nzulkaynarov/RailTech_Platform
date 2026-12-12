"""Роли Платформы в изменениях пользователя (CRM-01 → R-1; вынесено из `services/users.py`).

Роли — данные (`platform_roles`). Непустой набор вычисляет роль CRM (для старого фронта),
`platform_access`, а права ERP считаются из матриц ролей при каждом провижининге; ручные значения
в том же запросе игнорируются. Пустой набор не принимается — 422 `roles_required` (R3-D-1): у
сотрудника хотя бы одна роль, закрыть доступ — отключить сотрудника (`is_active = false`).

Инварианты: в компании всегда есть хотя бы один активный администратор (роль `ADMIN`) и хотя бы
один активный директор (роль `DIRECTOR`, если он уже был) — иначе 409 `last_admin`/`last_director`.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import (
    GrantExceedsError,
    LastAdminError,
    LastDirectorError,
    RolesRequiredError,
    ValidationFailedError,
)
from app.domain.platform_roles import (
    RoleGrant,
    derive_access,
    exceeding,
    handles_leads,
    normalize_position,
)
from app.domain.platform_roles_generated import (
    ROLE_ACCESS,
    ROLE_RESTRICTED_FIELDS,
    SYSTEM_ROLE_CODES,
)
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as repo
from app.repositories import users as users_repo
from app.security.audit import Actor

if TYPE_CHECKING:
    from app.services.users import UserPatch

ADMIN_CODE = "ADMIN"
DIRECTOR_CODE = "DIRECTOR"


@dataclass(frozen=True, slots=True)
class RoleRef:
    """Ссылка на роль в карточке сотрудника и её матрица (матрицу отдаёт только `/me`, R-2)."""

    id: int
    name: str
    system: bool
    code: str | None = None
    access: Mapping[str, str] = field(default_factory=dict)
    restricted_fields: tuple[str, ...] = ()


def grants_of(roles: Iterable[PlatformRole]) -> list[RoleGrant]:
    return [RoleGrant(dict(r.access), tuple(r.restricted_fields), r.code) for r in roles]


def _matrix(role: PlatformRole) -> tuple[dict[str, str], tuple[str, ...]]:
    """Матрица роли: у системных — из каталога (неизменна, ADR-0012 п. 2), у прочих — данные."""
    if role.is_system and role.code in SYSTEM_ROLE_CODES:
        return dict(ROLE_ACCESS[role.code]), tuple(ROLE_RESTRICTED_FIELDS[role.code])
    return dict(role.access), tuple(role.restricted_fields)


def leads_handled(platform: Sequence[PlatformRole] | None, base_roles: Iterable[str]) -> bool:
    """Ведёт ли сотрудник лиды (получает сигнал о запросах с сайта): по матрицам ролей Платформы
    (`handles_leads`), без них (старые записи) — по базовой роли `manager`. Одно определение:
    им считают и аудиторию сигнала (`staff_notifier._staff`), и признак в профиле."""
    if platform is None:
        return "manager" in base_roles
    return handles_leads(grants_of(platform))


def role_refs(roles: Iterable[PlatformRole]) -> list[RoleRef]:
    refs: list[RoleRef] = []
    for r in roles:
        access, fields = _matrix(r)
        refs.append(RoleRef(r.id, r.name, r.is_system, r.code, access, fields))
    return refs


def checked_position(value: str | None) -> str | None:
    try:
        return normalize_position(value)
    except ValueError as exc:
        raise ValidationFailedError(str(exc), field="position") from exc


async def resolve_requested(
    session: AsyncSession, role_ids: Sequence[int] | None
) -> list[PlatformRole] | None:
    """Роли из запроса (`platform_role_ids`); `None` — не менять.

    Пустой набор — 422 `roles_required`, неизвестная роль — 422: код решает, не модель."""
    if role_ids is None:
        return None
    if not role_ids:
        raise RolesRequiredError(
            "an employee needs at least one platform role; deactivate the employee instead",
            field="platform_role_ids",
        )
    wanted = sorted(set(role_ids))
    found = await repo.by_ids(session, wanted)
    if len(found) != len(wanted):
        missing = sorted(set(wanted) - {r.id for r in found})
        raise ValidationFailedError(f"unknown platform roles: {missing}", field="platform_role_ids")
    return found


def resolve_patch(
    held: Sequence[PlatformRole], requested: Sequence[PlatformRole] | None, patch: "UserPatch"
) -> "UserPatch":
    """Патч с вычисленными ролями CRM и доступом, если роли Платформы управляют ими."""
    effective = held if requested is None else requested
    if effective:
        derived = derive_access(grants_of(effective))
        return replace(
            patch,
            roles=[derived.crm_role],
            platform_access=list(derived.platform_access),
            erp_role_codes=list(derived.erp_role_codes),
        )
    return patch


async def guard_system_holders(
    session: AsyncSession,
    *,
    user_id: int,
    user_active: bool,
    held: Sequence[PlatformRole],
    requested: Sequence[PlatformRole] | None,
    deactivating: bool,
    user_service: bool = False,
    becoming_service: bool = False,
) -> None:
    """Нельзя оставить компанию без активного администратора или директора (409).

    Служебная учётная запись в счёт не идёт: пометка последнего настоящего держателя служебным —
    такая же потеря роли, как снятие или отключение."""
    if not user_active or user_service:
        return  # неактивный и служебный сотрудник в счёт «последнего» не идёт
    keep = None if requested is None else {r.id for r in requested}
    for role in held:
        if not role.is_system:
            continue
        leaving = deactivating or becoming_service or (keep is not None and role.id not in keep)
        if not leaving:
            continue
        # Владелец платформы — пометка на человеке (ДОСТ-2, ADR-0033 п. 5, 7).
        if (
            role.code == ADMIN_CODE
            and await users_repo.count_active_owners(session, excluding=user_id) == 0
        ):
            raise LastAdminError("the last active platform owner cannot lose the ownership")
        if (
            role.code == DIRECTOR_CODE
            and await repo.count_active_holders(session, role.id, excluding=user_id) == 0
        ):
            raise LastDirectorError("the last active director cannot lose the DIRECTOR role")


OWNER_KEY = "owner"  # в `details.sections` отказа: пометка «владелец платформы»


@dataclass(frozen=True, slots=True)
class Standing:
    """Уровень сотрудника для правила выдачи: матрица и поля его наборов (ADR-0033 п. 6).

    `unlimited` — владелец платформы (пометка) или администратор CRM без ролей Платформы (у него
    и так `*:*`): выдаёт и правит любое. `has_sets` — есть ли наборы; у человека без них права идут
    из базовых ролей CRM и `erp_role_codes`, и сопоставить их с матрицей разделов нельзя: такой
    человек для невладельца «выше любого» (правит его только владелец)."""

    access: Mapping[str, str]
    fields: tuple[str, ...]
    is_owner: bool
    unlimited: bool
    has_sets: bool = True


async def standing_of(session: AsyncSession, user_id: int) -> Standing:
    user = await users_repo.get(session, user_id)
    sets = await repo.sets_of_user(session, user_id)
    access, fields = repo.sets_matrix(sets)
    owner = bool(user is not None and user.is_platform_owner)
    legacy_admin = not sets and "admin" in await users_repo.roles_of(session, user_id)
    return Standing(access, tuple(fields), owner, owner or legacy_admin, bool(sets))


TARGET = "target"  # `details.kind`: нельзя менять самого сотрудника (его уровень выше вашего)
HOLDER = "holder"  # `details.kind`: нельзя менять роль, которую держит сотрудник выше вашего
GRANT = "grant"  # `details.kind`: нельзя выдать больше, чем есть у вас


def _deny(
    sections: Sequence[str], fields: Sequence[str] = (), kind: str = GRANT
) -> GrantExceedsError:
    return GrantExceedsError(
        "you cannot grant or change more than you have yourself: "
        + ", ".join([*sections, *fields]),
        sections=list(sections),
        fields=list(fields),
        kind=kind,
    )


async def enforce_grant_limit(
    session: AsyncSession,
    actor: Actor,
    *,
    requested: Sequence[PlatformRole] | None,
    base_roles: Sequence[str] | None = None,
    sets_less_access: bool = False,
) -> None:
    """Правило выдачи ролей (ADR-0033 п. 6): никто не выдаёт выше своего уровня по любому разделу.

    Один вход для создания, правки и приглашения сотрудника. `requested` — наборы Платформы, что
    будут выданы (`None` — не меняются); `base_roles` — базовые роли CRM, `sets_less_access` —
    правка `platform_access` / `erp_role_codes` человеку без наборов: оба пути у невладельца
    закрыты целиком (права по ним не измерить матрицей). Владелец платформы выдаёт любое;
    системный актор (CLI, мастер) не ограничен. Нарушение — 403 `grant_exceeds_own` с
    `details.sections` / `details.fields`."""
    if actor.type != "user" or actor.user_id is None:
        return
    me = await standing_of(session, actor.user_id)
    if me.unlimited:
        return  # владелец платформы и админ CRM без наборов выдают любое
    if requested is not None:
        want_access, want_fields = repo.sets_matrix(requested)
        gives_owner = any(r.is_system and r.code == ADMIN_CODE for r in requested)
        sections, fields = exceeding(me.access, me.fields, want_access, want_fields)
        if gives_owner and not me.is_owner:
            sections = [OWNER_KEY, *sections]
        if sections or fields:
            raise _deny(sections, fields)
    elif base_roles or sets_less_access:
        raise _deny([OWNER_KEY])  # старый путь: базовые роли CRM, доступ и роли ERP без наборов


async def enforce_target_limit(
    session: AsyncSession, actor: Actor, target_id: int, *, kind: str = TARGET
) -> None:
    """Невладелец не правит сотрудника с уровнем выше своего, владельца платформы и человека без
    наборов (ADR-0033 п. 6). Касается правки, приглашения, замещения, сброса пароля и второго
    фактора. Свою карточку правит любой."""
    if actor.type != "user" or actor.user_id is None or actor.user_id == target_id:
        return
    me = await standing_of(session, actor.user_id)
    if me.unlimited:
        return
    target = await standing_of(session, target_id)
    if target.unlimited or not target.has_sets:
        raise _deny([OWNER_KEY], kind=kind)
    sections, fields = exceeding(me.access, me.fields, target.access, target.fields)
    if sections or fields:
        raise _deny(sections, fields, kind)


async def enforce_spec_limit(
    session: AsyncSession,
    actor: Actor,
    access: Mapping[str, str],
    restricted_fields: Sequence[str],
    *,
    standing: Standing | None = None,
) -> None:
    """Набор, который создаёт или правит невладелец, не даёт выше его собственного уровня: иначе
    правка набора была бы обходом правила выдачи (держатели пересчитываются сразу).

    `standing` — уровень выдающего, снятый ДО правки набора: после неё его собственный набор уже
    изменён, и сравнение шло бы с новым значением."""
    if actor.type != "user" or actor.user_id is None:
        return
    me = standing or await standing_of(session, actor.user_id)
    if me.unlimited:
        return
    sections, fields = exceeding(me.access, me.fields, access, restricted_fields)
    if sections or fields:
        raise _deny(sections, fields)
