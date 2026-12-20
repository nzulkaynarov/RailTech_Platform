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
from app.domain.platform_roles import RoleGrant, merge_access
from app.domain.platform_roles_generated import RESOURCE_KEYS
from app.repositories import lead_team
from app.repositories import leads as leads_repo
from app.repositories import platform_roles as prepo
from app.repositories import users as users_repo
from app.schemas.leads import TeamMember
from app.security.principal import Principal
from app.services import lead_close_access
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


async def holds(session: AsyncSession, user_id: int, section: str, level: Level) -> bool:
    """Держит ли сотрудник раздел на уровне (объединение матриц ролей); владелец платформы — всё."""
    user = await users_repo.get(session, user_id)
    if user is None or not user.is_active:
        return False
    if user.is_platform_owner:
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


def member_of(full_name: str, email: str, user_id: int, position: str | None) -> TeamMember:
    return TeamMember(
        id=user_id,
        full_name=full_name,
        initials=initials_of(full_name, email),
        position=position or None,
    )


LEADS_WORK: tuple[str, Level] = ("crm.leads", "full")


async def lead_workers(session: AsyncSession) -> list[TeamMember]:
    """Кому первая линия передаёт лида (D17G-1): работа с клиентом — `crm.leads: full`."""
    return await by_section(session, *LEADS_WORK)


async def works_leads(session: AsyncSession, user_id: int) -> bool:
    """Активный сотрудник с `crm.leads: full` — может «Забрать» и ответить клиенту."""
    user = await users_repo.get(session, user_id)
    if user is None or not user.is_active or user.is_service:  # RESP-2
        return False
    held = await prepo.roles_by_user(session)
    access = merge_access(RoleGrant(ref.access) for ref in role_refs(held.get(user_id, [])))
    section, level = LEADS_WORK
    return _RANK.get(access.get(section, ""), 0) >= _RANK[level]


async def workers(session: AsyncSession) -> list[TeamMember]:
    """Активные менеджеры и админы (базовая роль CRM — признак «ведёт лидов»): кому передать."""
    users = await users_repo.list_users(session)
    roles = await users_repo.roles_by_user(session)
    return [
        member_of(u.full_name, u.email, u.id, u.position)
        for u in users
        if u.is_active and not u.is_service and {"manager", "admin"} & set(roles.get(u.id, []))
    ]


async def hand_over_candidates(
    session: AsyncSession, me: Principal, lead_id: int
) -> list[TeamMember]:
    """Whom `me` may hand the lead to: a zone holder handing over a team member's lead
    (LID-4) sees only the people of his zones and himself; for others the list without himself."""
    everyone = await workers(session)
    lead = await leads_repo.get_lead(session, lead_id)
    if (
        lead is None
        or me.is_admin
        or not await lead_close_access.holds_owner_zone(session, lead, me)
    ):
        return [m for m in everyone if m.id != me.user_id]
    ids = set(await session.scalars(lead_team.team_ids(me.user_id))) | {me.user_id}
    return [m for m in everyone if m.id in ids]
