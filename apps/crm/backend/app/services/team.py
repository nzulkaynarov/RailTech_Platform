"""Сотрудники для выбора: кому передать лида и кто исполнитель раздела каталога (D1-8, B-007).

Раздел — ключ каталога `platform-rbac.yaml` (`erp.calc.goods`, `eds.payments`, …). Сотрудник входит
в выборку, если объединение матриц его ролей Платформы даёт раздел на нужном уровне (`full` ⊇
`read`). Матрицы системных ролей берутся из каталога, остальных — из данных роли (как при
вычислении прав). Сотрудник без ролей Платформы (старый вход по базовой роли) раздела не имеет.
Отдаются только id, имя, инициалы и должность: почта, телефон и роли наружу не уходят.
"""

from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import ForbiddenError, ValidationFailedError
from app.domain.lead_access import WORK_ROLES
from app.domain.platform_roles import RoleGrant, merge_access
from app.domain.platform_roles_generated import RESOURCE_KEYS
from app.models.auth import User
from app.models.platform_roles import PlatformRole
from app.repositories import lead_team
from app.repositories import platform_roles as prepo
from app.repositories import users as users_repo
from app.schemas.leads import TeamMember
from app.security.principal import Principal
from app.services.user_platform import can_grant_section, role_refs, standing_of

Level = Literal["full", "read"]
_RANK = {"read": 1, "full": 2}


def initials_of(name: str, email: str = "") -> str:
    """Инициалы для аватара: первые буквы двух первых слов имени, иначе первая буква почты."""
    letters = "".join(part[0] for part in name.split()[:2]).upper()
    return (letters or email[:1].upper())[:3]


def checked_section(section: str) -> str:
    """Раздел должен быть в каталоге: опечатка — 422, а не пустой список."""
    if section not in RESOURCE_KEYS:
        raise ValidationFailedError(f"unknown section: {section}", field="section")
    return section


async def by_section(
    session: AsyncSession,
    section: str,
    level: Level,
    *,
    skip_service: bool = True,
    skip_owner: bool = False,
    skip_ids: frozenset[int] = frozenset(),
) -> list[TeamMember]:
    """Активные сотрудники, у которых раздел на уровне не ниже `level`; по имени.

    `skip_service` — без служебных учётных записей (ДОСТ-1п, RESP-2; по умолчанию): служебная
    запись не предлагается человеком ни в одном списке; `False` — только если вызывающему нужны все.
    `skip_owner` — без владельца платформы, `skip_ids` — без названных (вызывающий).
    """
    checked_section(section)
    users = await users_repo.list_users(session)
    held = await prepo.roles_by_user(session)
    members: list[TeamMember] = []
    for user in users:
        if not user.is_active or (skip_service and user.is_service):
            continue
        if user.id in skip_ids or (skip_owner and user.is_platform_owner):
            continue
        access = merge_access(RoleGrant(ref.access) for ref in role_refs(held.get(user.id, [])))
        if _RANK.get(access.get(section, ""), 0) >= _RANK[level]:
            members.append(member_of(user.full_name, user.email, user.id, user.position))
    members.sort(key=lambda m: (m.full_name.casefold(), m.id))
    return members


async def holds(
    session: AsyncSession, user_id: int, section: str, level: Level, *, by_role: bool = False
) -> bool:
    """Держит ли сотрудник раздел на уровне (объединение матриц ролей).

    Владелец платформы по умолчанию — всё: так отвечают настройки, разделы и выдача возможностей
    (`grantors_of`). В правилах объекта (кто действует по чужой заявке, сделке, лиду, КП) он обычный
    человек со своими наборами — они вызывают `by_role=True` (RESP-3, решение 2026-12-21;
    то же правило в ERP — `holds_by_role`). Служебная учётная запись прав не держит (RESP-1)."""
    user = await users_repo.get(session, user_id)
    if user is None or not user.is_active or user.is_service:
        return False
    if user.is_platform_owner and not by_role:
        return True
    held = await prepo.roles_by_user(session)
    access = merge_access(RoleGrant(ref.access) for ref in role_refs(held.get(user_id, [])))
    return _RANK.get(access.get(section, ""), 0) >= _RANK[level]


async def grantors_of(
    session: AsyncSession, caller_id: int, section: str, level: Level
) -> list[TeamMember]:
    """Кто может выдать раздел на уровне (WAY-1a): правило выдачи, не «держит `admin`».

    Не-владелец выдаёт только то, что есть у него самого (ADR-0033 п. 6), поэтому «Администратор»
    без раздела не назван; владелец платформы назван (выдаёт любое). Служебных и вызывающего нет.
    Правило ACCESS-HINT то же, что у `holders`: держателю раздела на этом уровне ответа нет
    (`ForbiddenError`) — карту прав по ключам и уровням ответ не рисует.
    """
    checked_section(section)
    if await holds(session, caller_id, section, level):
        raise ForbiddenError("section is held by the caller")
    members: list[TeamMember] = []
    for user in await users_repo.list_users(session):
        if not user.is_active or user.is_service or user.id == caller_id:
            continue
        if can_grant_section(await standing_of(session, user.id), section, level):
            members.append(member_of(user.full_name, user.email, user.id, user.position))
    members.sort(key=lambda m: (m.full_name.casefold(), m.id))
    return members


async def holders(
    session: AsyncSession, caller_id: int, section: str, level: Level
) -> list[TeamMember]:
    """Кто может это сделать (ACCESS-HINT): активные сотрудники с разделом на уровне.

    Отвечаем только тому, кому раздела не хватает (где он и правда получил бы 403): держатель
    раздела получает `ForbiddenError` — карту прав компании по ключам и уровням ответ не даёт.
    Из списка исключены вызывающий, владелец платформы и служебные учётные записи. Выдающие
    возможности (`admin` на изменение) идут в конце: широкая роль держит почти всё, и первой её
    называть — прятать специалиста за «и ещё N».
    """
    checked_section(section)
    if await holds(session, caller_id, section, level):
        raise ForbiddenError("section is held by the caller")
    not_me = frozenset({caller_id})
    people = await by_section(
        session, section, level, skip_service=True, skip_owner=True, skip_ids=not_me
    )
    admins = await by_section(
        session, "admin", "full", skip_service=True, skip_owner=True, skip_ids=not_me
    )
    wide = {m.id for m in admins}
    return sorted(people, key=lambda m: (m.id in wide, m.full_name.casefold(), m.id))


async def has_unnamed_holders(
    session: AsyncSession, caller_id: int, section: str, level: Level
) -> bool:
    """Someone holds the section whom `holders` never names: an active platform owner other than the
    caller who has it by his own capabilities (WHO-CAN-TRUE-1). By the object rule, not by ownership
    (RESP-3): the owner without `eds.payments` gets 403 there like anyone else. Service accounts
    hold nothing (RESP-1). A flag only, no identity."""
    for user in await users_repo.list_users(session):
        if not user.is_platform_owner or user.id == caller_id:
            continue
        if await holds(session, user.id, section, level, by_role=True):
            return True
    return False


def member_of(full_name: str, email: str, user_id: int, position: str | None) -> TeamMember:
    return TeamMember(
        id=user_id,
        full_name=full_name,
        initials=initials_of(full_name, email),
        position=position or None,
    )


LEADS_WORK: tuple[str, Level] = ("crm.leads", "full")


def _works(user: User, held: list[PlatformRole], base_roles: list[str]) -> bool:
    """One rule «this person works leads» (RESP-1): active, not a service account, and
    `crm.leads: full` by the union of Platform roles; a person without Platform roles (old sign-in
    by a base role) works leads by the base role `manager`/`admin`. The platform owner works all."""
    if not user.is_active or user.is_service:
        return False
    if user.is_platform_owner:
        return True
    if not held:
        return bool(WORK_ROLES & set(base_roles))
    access = merge_access(RoleGrant(ref.access) for ref in role_refs(held))
    section, level = LEADS_WORK
    return _RANK.get(access.get(section, ""), 0) >= _RANK[level]


async def works_leads(session: AsyncSession, user_id: int) -> bool:
    """Active person with `crm.leads: full` — may take a lead and reply to the client; the single
    target-eligibility rule for hand over, assign and the deactivation transfer."""
    user = await users_repo.get(session, user_id)
    if user is None:
        return False
    held = await prepo.roles_of_user(session, user_id)
    return _works(user, list(held), await users_repo.roles_of(session, user_id))


async def workers(session: AsyncSession) -> list[TeamMember]:
    """Whom a lead may be handed to: the people `works_leads` accepts, never a service account."""
    users = await users_repo.list_users(session)
    roles = await users_repo.roles_by_user(session)
    held = await prepo.roles_by_user(session)
    return sorted(
        (
            member_of(u.full_name, u.email, u.id, u.position)
            for u in users
            if _works(u, held.get(u.id, []), roles.get(u.id, []))
        ),
        key=lambda m: (m.full_name.casefold(), m.id),
    )


async def lead_workers(session: AsyncSession) -> list[TeamMember]:
    """Whom the first line hands a lead to (D17G-1): the same people as `workers`."""
    return await workers(session)


async def hand_over_candidates(
    session: AsyncSession, me: Principal, restrict_to_team: bool
) -> list[TeamMember]:
    """Whom `me` may hand a lead to: a zone holder handing over a team member's lead (LID-4) sees
    only the people of his zones and himself (`restrict_to_team`); for others — the list without
    himself. The caller decides «zone holder» with `lead_acting`."""
    everyone = await workers(session)
    if not restrict_to_team:
        return [m for m in everyone if m.id != me.user_id]
    ids = set(await session.scalars(lead_team.team_ids(me.user_id))) | {me.user_id}
    return [m for m in everyone if m.id in ids]
