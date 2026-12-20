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
from app.repositories import lead_team
from app.repositories import platform_roles as repo
from app.repositories import users as users_repo
from app.security.audit import Actor

if TYPE_CHECKING:
    from app.models.auth import User
    from app.services.users import UserPatch

ADMIN_CODE = "ADMIN"
DIRECTOR_CODE = "DIRECTOR"


def grants_owner(role: PlatformRole) -> bool:
    """Системный набор «Администратор» — единственный источник пометки владельца платформы
    (ADR-0033 п. 5): кто его держит, тот помечен; экран спрашивает этот признак, а не код."""
    return role.is_system and role.code == ADMIN_CODE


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


def resolve_patch(matrix: "Matrix | None", patch: "UserPatch") -> "UserPatch":
    """Патч с ролями CRM и доступом, вычисленными по ЛИЧНОЙ матрице после изменения (не по наборам:
    ручная правка строки не отменяется любой другой правкой). Нет строки — патч как есть."""
    if matrix is None:
        return patch
    derived = derive_access([RoleGrant(dict(matrix[0]), tuple(matrix[1]), None)])
    return replace(
        patch,
        roles=[derived.crm_role],
        platform_access=list(derived.platform_access),
        erp_role_codes=list(derived.erp_role_codes),
    )


Matrix = tuple[Mapping[str, str], Sequence[str]]


def above(have: Matrix, want: Matrix) -> bool:
    """В `want` что-то выше, чем в `have`: раздел старше или поле добавлено."""
    sections, fields = exceeding(have[0], have[1], want[0], want[1])
    return bool(sections or fields)


_OWNER_MATRIX: Matrix = (ROLE_ACCESS["ADMIN"], ROLE_RESTRICTED_FIELDS["ADMIN"])
_DIRECTOR_MATRIX: Matrix = (ROLE_ACCESS[DIRECTOR_CODE], ROLE_RESTRICTED_FIELDS[DIRECTOR_CODE])


@dataclass(frozen=True, slots=True)
class HolderAfter:
    """Каким станет человек после изменения: активен, служебный, пометка владельца и ЛИЧНАЯ
    матрица (`None` — личной строки не будет)."""

    user_id: int
    active: bool
    service: bool
    owner: bool
    matrix: Matrix | None


def _holds(active: bool, service: bool, matrix: Matrix | None, want: Matrix) -> bool:
    return active and not service and matrix is not None and not above(matrix, want)


async def guard_holders(session: AsyncSession, changes: Sequence[HolderAfter]) -> None:
    """ЕДИНОЕ узкое место «последнего владельца и директора»: каждая запись, что меняет личную
    строку человека или выводит его из счёта (PUT матрицы, PATCH сотрудника — активность, служебная
    пометка, наборы; правка набора — каждый держатель), зовёт его ДО записи, под `lock_admin_set` и
    `lock_system_roles`.

    Держатель — активный неслужебный человек, чья действующая личная строка не ниже матрицы роли
    (владелец — плюс пометка). Для каждой матрицы: кто был держателем и перестал, а держателей после
    изменения не осталось, — 409 `last_admin` / `last_director`. Не держатель, которого записью
    только поднимают (но не до полной матрицы), ничего не «теряет»."""
    changed = {c.user_id: c for c in changes}
    owners_before: set[int] = set()
    directors_before: set[int] = set()
    for user, personal in await repo.active_people_with_personal(session):
        if personal is None:
            continue
        matrix: Matrix = (personal.access, personal.restricted_fields)
        if user.is_platform_owner and not above(matrix, _OWNER_MATRIX):
            owners_before.add(user.id)
        if not above(matrix, _DIRECTOR_MATRIX):
            directors_before.add(user.id)

    def after(before: set[int], want: Matrix, *, owners: bool) -> set[int]:
        kept = before - set(changed)
        gained = {
            c.user_id
            for c in changed.values()
            if (c.owner or not owners) and _holds(c.active, c.service, c.matrix, want)
        }
        return kept | gained

    owners_after = after(owners_before, _OWNER_MATRIX, owners=True)
    if (owners_before & set(changed)) - owners_after and not owners_after:
        raise LastAdminError("the last active platform owner cannot lose the ownership rights")
    directors_after = after(directors_before, _DIRECTOR_MATRIX, owners=False)
    if (directors_before & set(changed)) - directors_after and not directors_after:
        raise LastDirectorError("the last active director cannot lose the director rights")


async def patch_state(
    session: AsyncSession, user: "User", requested: Sequence[PlatformRole] | None
) -> tuple[Matrix | None, bool]:
    """Личная матрица и пометка владельца человека ПОСЛЕ правки `PATCH`: наборы в запросе
    переписывают строку (как `materialize_personal`), без них строка остаётся как есть."""
    if requested is None:
        personal = next(iter(await repo.roles_of_user(session, user.id)), None)
        matrix: Matrix | None = (
            None if personal is None else (personal.access, personal.restricted_fields)
        )
        return matrix, bool(user.is_platform_owner)
    return repo.sets_matrix(requested), any(grants_owner(r) for r in requested)


async def guard_patch_holder(
    session: AsyncSession,
    user: "User",
    patch: "UserPatch",
    matrix: Matrix | None,
    owner: bool,
) -> None:
    """Узкое место для `PATCH /users/{id}`: активность, служебная пометка, матрица и пометка
    владельца после правки (`patch_state`)."""
    await guard_holders(
        session,
        [
            HolderAfter(
                user.id,
                user.is_active if patch.is_active is None else patch.is_active,
                user.is_service if patch.is_service is None else patch.is_service,
                owner,
                matrix,
            )
        ],
    )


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


def standing_from(
    *,
    is_owner: bool,
    sets: Sequence[PlatformRole],
    base_roles: Iterable[str],
    personal: PlatformRole | None = None,
) -> Standing:
    """Уровень по уже прочитанным данным: единственное место, где он считается (проверка правила
    и признаки «могу» для экранов берут его отсюда). Есть личная строка — уровень по ней: она и
    есть действующая матрица, а после ручной правки (ACCESS-PERSON-WRITE) расходится с наборами."""
    if personal is not None:
        return Standing(
            dict(personal.access), tuple(personal.restricted_fields), is_owner, is_owner, True
        )
    access, fields = repo.sets_matrix(sets)
    legacy_admin = not sets and "admin" in base_roles
    return Standing(access, tuple(fields), is_owner, is_owner or legacy_admin, bool(sets))


async def standing_of(session: AsyncSession, user_id: int) -> Standing:
    user = await users_repo.get(session, user_id)
    personal = next(iter(await repo.roles_of_user(session, user_id)), None)
    base_roles = [] if personal else await users_repo.roles_of(session, user_id)
    owner = bool(user is not None and user.is_platform_owner)
    return standing_from(is_owner=owner, sets=[], base_roles=base_roles, personal=personal)


TARGET = "target"  # `details.kind`: нельзя менять самого сотрудника (его уровень выше вашего)
HOLDER = "holder"  # `details.kind`: нельзя менять роль, которую держит сотрудник выше вашего
GRANT = "grant"  # `details.kind`: нельзя выдать больше, чем есть у вас


@dataclass(frozen=True, slots=True)
class Denial:
    """Чем выше уровень, чем у выдающего: разделы (`owner` — первым), поля и нужный уровень."""

    sections: list[str]
    fields: list[str]
    levels: dict[str, str]


def _denial(
    me: Standing, want_access: Mapping[str, str], want_fields: Sequence[str]
) -> Denial | None:
    sections, fields = exceeding(me.access, me.fields, want_access, want_fields)
    if not sections and not fields:
        return None
    return Denial(sections, fields, {key: want_access[key] for key in sections})


def can_grant_section(me: Standing, section: str, level: str) -> bool:
    """Может ли выдающий дать раздел на уровне: правило ADR-0033 п. 6 (не выше своего) плюс сам
    доступ к выдаче (`admin: full`). Владелец и админ CRM без наборов выдают любое. Тот же разбор
    `_denial`, что у проверки выдачи, — «к кому идти» (WAY-1a) не расходится с ней."""
    if me.unlimited:
        return True
    if me.access.get("admin") != "full":
        return False
    return _denial(me, {section: level}, []) is None


def grant_denial(me: Standing, requested: Sequence[PlatformRole]) -> Denial | None:
    """Правило выдачи наборов (ADR-0033 п. 6): `None` — выдать можно. Тот же разбор у проверки
    (`enforce_grant_limit`) и у признака «могу выдать» для экрана."""
    if me.unlimited:
        return None
    want_access, want_fields = repo.sets_matrix(requested)
    denial = _denial(me, want_access, want_fields) or Denial([], [], {})
    gives_owner = any(grants_owner(r) for r in requested)
    if gives_owner and not me.is_owner:
        denial = Denial([OWNER_KEY, *denial.sections], denial.fields, denial.levels)
    return denial if denial.sections or denial.fields else None


def target_denial(me: Standing, target: Standing) -> Denial | None:
    """Правило правки сотрудника: `None` — менять можно. Владельца и человека без наборов
    правит только владелец (его уровень измерить матрицей нельзя)."""
    if me.unlimited:
        return None
    if target.unlimited or not target.has_sets:
        return Denial([OWNER_KEY], [], {})
    return _denial(me, target.access, target.fields)


def zone_requirements(code: str, sections: Sequence[str]) -> dict[str, str]:
    """Уровень, который зона даёт её держателю по каждому разделу: чтение; у лидовых зон
    (`LEAD_ZONES`: держатель передаёт чужих лидов, LID-4) разделы лидов — полный."""
    lead = code in lead_team.LEAD_ZONES
    return {key: "full" if lead and key.startswith("crm.leads") else "read" for key in sections}


def zone_denial(me: Standing, code: str, sections: Sequence[str]) -> Denial | None:
    """Правило назначения ответственным за зону: назначающий держит разделы зоны на уровне, который
    зона даёт держателю (`zone_requirements`) — тот же разбор `_denial`, что у выдачи наборов.
    `None` — назначить можно."""
    if me.unlimited:
        return None
    return _denial(me, zone_requirements(code, sections), [])


def _deny(denial: Denial, kind: str = GRANT) -> GrantExceedsError:
    return GrantExceedsError(
        "you cannot grant or change more than you have yourself: "
        + ", ".join([*denial.sections, *denial.fields]),
        sections=list(denial.sections),
        fields=list(denial.fields),
        levels=dict(denial.levels),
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
    `details.sections` / `details.fields` / `details.levels`."""
    if actor.type != "user" or actor.user_id is None:
        return
    me = await standing_of(session, actor.user_id)
    if me.unlimited:
        return  # владелец платформы и админ CRM без наборов выдают любое
    if requested is not None:
        if denial := grant_denial(me, requested):
            raise _deny(denial)
    elif base_roles or sets_less_access:
        raise _deny(Denial([OWNER_KEY], [], {}))  # старый путь: базовые роли, доступ и роли ERP


async def enforce_zone_limit(
    session: AsyncSession, actor: Actor, code: str, sections: Sequence[str]
) -> None:
    """Невладелец не назначает ответственного, замещающего или куратора зоны, разделов которой нет
    у него самого (ADR-0033 п. 6). Отказ — тот же 403 `grant_exceeds_own`, что у выдачи ролей;
    системный актор не ограничен."""
    if actor.type != "user" or actor.user_id is None:
        return
    me = await standing_of(session, actor.user_id)
    if denial := zone_denial(me, code, sections):
        raise _deny(denial)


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
    if denial := target_denial(me, await standing_of(session, target_id)):
        raise _deny(denial, kind)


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
    if denial := _denial(me, access, restricted_fields):
        raise _deny(denial)


def can_manage(me: Standing, actor_id: int, target_id: int, target: Standing) -> bool:
    """Признак «могу менять» для списка: та же функция, что у проверки (`target_denial`)."""
    return actor_id == target_id or target_denial(me, target) is None


def can_grant(me: Standing, role: PlatformRole) -> bool:
    """Признак «могу выдать» набор: тот же разбор, что у проверки (`grant_denial`)."""
    return grant_denial(me, [role]) is None


def can_edit_role(
    me: Standing,
    actor_id: int,
    holders: Iterable[tuple[int, Standing]],
    access: Mapping[str, str],
    restricted_fields: Sequence[str],
) -> bool:
    """Признак «могу менять набор»: тот же разбор, что у проверки правки. Держатели — как
    `enforce_target_limit` (`kind=HOLDER`, свою карточку правит любой); сам набор — как
    `enforce_spec_limit` (`kind=GRANT`): невладелец не правит набор выше своего уровня."""
    if me.unlimited:
        return True
    if _denial(me, access, restricted_fields) is not None:
        return False
    return all(can_manage(me, actor_id, user_id, standing) for user_id, standing in holders)
