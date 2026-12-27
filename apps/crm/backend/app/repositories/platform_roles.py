"""Доступ к ролям Платформы, их выдаче сотрудникам и политикам casbin (`pr:<id>`)."""

from collections.abc import Iterable, Mapping, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.platform_roles import (
    POLICY_DOMAIN,
    SUBJECT_PREFIX,
    RoleGrant,
    crm_policies,
    matrix_from_base_roles,
    merge_access,
    role_subject,
)
from app.domain.platform_roles_generated import (
    ROLE_ACCESS,
    ROLE_RESTRICTED_FIELDS,
    SYSTEM_ROLE_CODES,
)
from app.models.auth import CasbinRule, User
from app.models.platform_roles import PlatformRole, UserPlatformRole, UserPlatformRoleReserve


async def get(
    session: AsyncSession, role_id: int, *, for_update: bool = False
) -> PlatformRole | None:
    stmt = select(PlatformRole).where(PlatformRole.id == role_id)
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.scalars(stmt)).first()


async def by_ids(session: AsyncSession, role_ids: Iterable[int]) -> list[PlatformRole]:
    stmt = (
        select(PlatformRole)
        .where(PlatformRole.id.in_(list(role_ids)), PlatformRole.kind == "set")
        .order_by(PlatformRole.id)
    )
    return list((await session.scalars(stmt)).all())


async def by_codes(session: AsyncSession, codes: Iterable[str]) -> list[PlatformRole]:
    stmt = select(PlatformRole).where(PlatformRole.code.in_(list(codes))).order_by(PlatformRole.id)
    return list((await session.scalars(stmt)).all())


async def list_roles(
    session: AsyncSession, *, include_personal: bool = False
) -> list[PlatformRole]:
    """Наборы (бывшие роли); личные строки сотрудников — только с `include_personal`."""
    stmt = select(PlatformRole).order_by(PlatformRole.id)
    if not include_personal:
        stmt = stmt.where(PlatformRole.kind == "set")
    return list((await session.scalars(stmt)).all())


async def name_taken(session: AsyncSession, name: str, *, excluding: int | None = None) -> bool:
    stmt = select(func.count()).where(func.lower(PlatformRole.name) == name.strip().lower())
    if excluding is not None:
        stmt = stmt.where(PlatformRole.id != excluding)
    return bool(await session.scalar(stmt))


async def member_counts(session: AsyncSession) -> dict[int, int]:
    stmt = select(UserPlatformRoleReserve.role_id, func.count()).group_by(
        UserPlatformRoleReserve.role_id
    )
    return {rid: int(n) for rid, n in (await session.execute(stmt)).all()}


async def roles_of_user(session: AsyncSession, user_id: int) -> list[PlatformRole]:
    stmt = (
        select(PlatformRole)
        .join(UserPlatformRole, UserPlatformRole.role_id == PlatformRole.id)
        .where(UserPlatformRole.user_id == user_id)
        .order_by(PlatformRole.id)
    )
    return list((await session.scalars(stmt)).all())


async def roles_by_user(session: AsyncSession) -> dict[int, list[PlatformRole]]:
    stmt = (
        select(UserPlatformRole.user_id, PlatformRole)
        .join(PlatformRole, PlatformRole.id == UserPlatformRole.role_id)
        .order_by(PlatformRole.id)
    )
    result: dict[int, list[PlatformRole]] = {}
    for user_id, role in (await session.execute(stmt)).all():
        result.setdefault(user_id, []).append(role)
    return result


async def set_link_ids_of_user(session: AsyncSession, user_id: int) -> list[int]:
    """Id наборов сотрудника (резерв), не его личной строки."""
    stmt = select(UserPlatformRoleReserve.role_id).where(UserPlatformRoleReserve.user_id == user_id)
    return sorted((await session.scalars(stmt)).all())


async def personal_ids_of_user(session: AsyncSession, user_id: int) -> list[int]:
    stmt = select(UserPlatformRole.role_id).where(UserPlatformRole.user_id == user_id)
    return sorted((await session.scalars(stmt)).all())


async def set_links_of_user(session: AsyncSession, user_id: int) -> list[PlatformRole]:
    """Наборы, которыми сотрудник заполнен (показ карточки, коды в событии, держатели набора)."""
    stmt = (
        select(PlatformRole)
        .join(UserPlatformRoleReserve, UserPlatformRoleReserve.role_id == PlatformRole.id)
        .where(UserPlatformRoleReserve.user_id == user_id)
        .order_by(PlatformRole.id)
    )
    return list((await session.scalars(stmt)).all())


async def set_links_by_user(session: AsyncSession) -> dict[int, list[PlatformRole]]:
    stmt = (
        select(UserPlatformRoleReserve.user_id, PlatformRole)
        .join(PlatformRole, PlatformRole.id == UserPlatformRoleReserve.role_id)
        .order_by(PlatformRole.id)
    )
    result: dict[int, list[PlatformRole]] = {}
    for user_id, role in (await session.execute(stmt)).all():
        result.setdefault(user_id, []).append(role)
    return result


async def holders_by_role(session: AsyncSession) -> dict[int, list[tuple[int, bool]]]:
    """Держатели каждого набора: `(user_id, is_platform_owner)` — одним запросом, для признаков."""
    stmt = select(UserPlatformRoleReserve.role_id, User.id, User.is_platform_owner).join(
        User, User.id == UserPlatformRoleReserve.user_id
    )
    result: dict[int, list[tuple[int, bool]]] = {}
    for role_id, user_id, owner in (await session.execute(stmt)).all():
        result.setdefault(role_id, []).append((user_id, bool(owner)))
    return result


async def rbac_identity(session: AsyncSession, user_id: int) -> tuple[int, ...]:
    """Роли Платформы для проверки прав — их id (субъекты casbin `pr:<id>`)."""
    return tuple(await personal_ids_of_user(session, user_id))


async def holders_of_set(session: AsyncSession, role_id: int) -> list[int]:
    stmt = select(UserPlatformRoleReserve.user_id).where(UserPlatformRoleReserve.role_id == role_id)
    return sorted((await session.scalars(stmt)).all())


async def set_user_roles(
    session: AsyncSession, user_id: int, role_ids: Sequence[int], granted_by: int | None
) -> None:
    """Выдать сотруднику наборы: резерв и личная строка (матрица — копия наборов, ADR-0033 п. 4)."""
    keep = set(role_ids)
    held = set(await set_link_ids_of_user(session, user_id))
    if held - keep:
        await session.execute(
            delete(UserPlatformRoleReserve).where(
                UserPlatformRoleReserve.user_id == user_id,
                UserPlatformRoleReserve.role_id.in_(held - keep),
            )
        )
    for role_id in sorted(keep - held):
        session.add(
            UserPlatformRoleReserve(user_id=user_id, role_id=role_id, granted_by=granted_by)
        )
    await session.flush()
    await materialize_personal(session, user_id, granted_by)


def sets_matrix(sets: Iterable[PlatformRole]) -> tuple[dict[str, str], list[str]]:
    """Матрица и поля по наборам: у системных — из каталога (неизменна), у прочих — данные."""
    grants = [
        RoleGrant(dict(ROLE_ACCESS[r.code]), tuple(ROLE_RESTRICTED_FIELDS[r.code]), r.code)
        if r.is_system and r.code in SYSTEM_ROLE_CODES
        else RoleGrant(dict(r.access), tuple(r.restricted_fields), r.code)
        for r in sets
    ]
    fields = list(dict.fromkeys(f for g in grants for f in g.restricted_fields))
    return merge_access(grants), fields


async def write_personal_matrix(
    session: AsyncSession,
    user_id: int,
    matrix: tuple[Mapping[str, str], Sequence[str]],
    by: int | None,
) -> None:
    """Записать матрицу в личную строку человека (версия растёт, если она изменилась) и правила
    casbin. Строка должна быть: её создаёт `materialize_personal`."""
    ids = await personal_ids_of_user(session, user_id)
    personal = await get(session, ids[0], for_update=True) if ids else None
    if personal is None:
        return
    access, fields = dict(matrix[0]), list(matrix[1])
    if (personal.access, personal.restricted_fields) != (access, fields):
        personal.access, personal.restricted_fields = access, fields
        personal.version += 1
        personal.updated_by = by
        await session.flush()
    await replace_policies(session, personal.id, crm_policies(access))


async def materialize_personal(
    session: AsyncSession,
    user_id: int,
    granted_by: int | None,
    *,
    matrix: tuple[Mapping[str, str], Sequence[str]] | None = None,
) -> None:
    """Привести личную строку сотрудника, правила casbin, пометку владельца и `applied_set_id` к
    его наборам (копия, живой связи нет). Нет наборов — личной строки нет. `matrix` — готовая
    матрица вместо объединения наборов (правка набора сохраняет суженное вручную)."""
    from app.models.auth import User

    sets = await set_links_of_user(session, user_id)
    personal_ids = await personal_ids_of_user(session, user_id)
    user = await session.get(User, user_id)
    if not sets:
        if personal_ids:
            await session.execute(
                delete(UserPlatformRole).where(UserPlatformRole.user_id == user_id)
            )
            await delete_policies(session, [role_subject(i) for i in personal_ids])
            await session.execute(delete(PlatformRole).where(PlatformRole.id.in_(personal_ids)))
        if user is not None:
            user.is_platform_owner = False
            user.applied_set_id = None
        await session.flush()
        return
    if matrix is None:
        access, fields = sets_matrix(sets)
    else:
        access, fields = dict(matrix[0]), list(matrix[1])
    personal = await get(session, personal_ids[0]) if personal_ids else None
    if personal is None:
        personal = PlatformRole(
            code=None,
            name=f"personal:{user_id}",
            description="",
            is_system=False,
            kind="personal",
            owner_user_id=user_id,
            access=access,
            restricted_fields=fields,
            created_by=granted_by,
            updated_by=granted_by,
        )
        session.add(personal)
        await session.flush()
        session.add(UserPlatformRole(user_id=user_id, role_id=personal.id, granted_by=granted_by))
    elif (personal.access, personal.restricted_fields) != (access, fields):
        personal.access, personal.restricted_fields = access, fields
        personal.version += 1
        personal.updated_by = granted_by
    await session.flush()
    await replace_policies(session, personal.id, crm_policies(access))
    if user is not None:
        user.is_platform_owner = any(r.code == "ADMIN" for r in sets)
        user.applied_set_id = sets[0].id if len(sets) == 1 else None
        await session.flush()


async def ensure_personal(
    session: AsyncSession,
    user_id: int,
    granted_by: int | None,
    base_roles: Sequence[str],
    erp_role_codes: Sequence[str] = (),
    platform_access: Sequence[str] = ("crm", "erp"),
) -> tuple[PlatformRole, bool]:
    """Личная строка сотрудника; нет — заводит (ACCESS-PERSON-ROW): по его наборам, а без наборов —
    по базовым ролям CRM (`matrix_from_base_roles`): у строки базовые роли прав уже не дают, поэтому
    матрица покрывает всё, что у него было. Что матрицей не выразить (`admin` CRM, роли ERP) —
    `BaseRolesNotExpressibleError`, строка не создаётся. Пометку владельца и `applied_set_id` без
    наборов не трогает. Вторая часть ответа — строка создана сейчас. Вызывающий держит блокировку
    пользователя: две записи создадут одну строку."""
    ids = await personal_ids_of_user(session, user_id)
    if ids:
        existing = await get(session, ids[0], for_update=True)
        if existing is not None:
            return existing, False
    if await set_links_of_user(session, user_id):
        await materialize_personal(session, user_id, granted_by)
        created = await get(session, (await personal_ids_of_user(session, user_id))[0])
        if created is None:
            raise RuntimeError("the personal row was not materialized")
        return created, True
    else:
        access, fields = matrix_from_base_roles(base_roles, erp_role_codes, platform_access)
        personal = PlatformRole(
            code=None,
            name=f"personal:{user_id}",
            description="",
            is_system=False,
            kind="personal",
            owner_user_id=user_id,
            access=access,
            restricted_fields=fields,
            created_by=granted_by,
            updated_by=granted_by,
        )
        session.add(personal)
        await session.flush()
        session.add(UserPlatformRole(user_id=user_id, role_id=personal.id, granted_by=granted_by))
        await session.flush()
        await replace_policies(session, personal.id, crm_policies(access))
        return personal, True


async def active_people_with_personal(
    session: AsyncSession, *, excluding: int | None = None
) -> list[tuple[User, PlatformRole | None]]:
    """Активные неслужебные люди и их личная строка (None — строки нет); для счёта держателей."""
    stmt = (
        select(User, PlatformRole)
        .outerjoin(UserPlatformRole, UserPlatformRole.user_id == User.id)
        .outerjoin(PlatformRole, PlatformRole.id == UserPlatformRole.role_id)
        .where(User.is_active.is_(True), User.is_service.is_(False))
    )
    if excluding is not None:
        stmt = stmt.where(User.id != excluding)
    return [(u, p) for u, p in (await session.execute(stmt)).all()]


async def lock_system_roles(session: AsyncSession) -> None:
    """Сериализует изменения системных ролей и их держателей (инвариант «≥ 1 админ и директор»)."""
    await session.execute(
        select(PlatformRole.id).where(PlatformRole.is_system.is_(True)).with_for_update()
    )


# --- политики casbin ---------------------------------------------------------------------------


async def policy_rows(session: AsyncSession) -> dict[str, set[tuple[str, str]]]:
    """Текущие правила ролей Платформы в БД: субъект `pr:<id>` -> {(ресурс, действие)}."""
    stmt = select(CasbinRule.v0, CasbinRule.v2, CasbinRule.v3).where(
        CasbinRule.ptype == "p", CasbinRule.v0.like(f"{SUBJECT_PREFIX}%")
    )
    result: dict[str, set[tuple[str, str]]] = {}
    for subject, resource, action in (await session.execute(stmt)).all():
        if subject and resource and action:
            result.setdefault(subject, set()).add((resource, action))
    return result


async def replace_policies(
    session: AsyncSession, role_id: int, policies: Iterable[tuple[str, str]]
) -> None:
    """Правила casbin роли: заменить набор целиком (в той же транзакции, что и роль)."""
    subject = role_subject(role_id)
    await delete_policies(session, [subject])
    for resource, action in sorted(policies):
        session.add(CasbinRule(ptype="p", v0=subject, v1=POLICY_DOMAIN, v2=resource, v3=action))
    await session.flush()


async def delete_policies(session: AsyncSession, subjects: Iterable[str]) -> None:
    subject_list = list(subjects)
    if subject_list:
        await session.execute(
            delete(CasbinRule).where(CasbinRule.ptype == "p", CasbinRule.v0.in_(subject_list))
        )
