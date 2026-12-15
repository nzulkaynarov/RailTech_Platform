"""Личные строки прав в работе (ДОСТ-2, срез 3, ADR-0033): выдача наборов и правка набора.

Пока выдача идёт через `platform_role_ids`, наборы копируются в личную строку сотрудника: матрица —
максимум по разделу, правила casbin `pr:<id>` строки, пометка владельца у `ADMIN`, `applied_set_id`
при одном наборе. Правка набора пересчитывает личные строки держателей. Сверка
`verify-personal-rows` на всём этом даёт ноль расхождений.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli.verify_personal_rows import verify
from app.domain.platform_roles import RoleGrant, crm_policies, merge_access, role_subject
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.services.platform_policies import sync_policies
from app.services.platform_roles import PlatformRoleService, RolePatch
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.integration.crm_helpers import make_user

pytestmark = pytest.mark.integration


async def _ids(sessions: async_sessionmaker[AsyncSession], *codes: str) -> list[int]:
    """Id наборов в порядке запрошенных кодов."""
    async with sessions() as session:
        found = {r.code: r.id for r in await prepo.by_codes(session, codes)}
    return [found[c] for c in codes]


async def _personal(session: AsyncSession, user_id: int) -> PlatformRole:
    (row,) = (
        await session.scalars(
            select(PlatformRole).where(
                PlatformRole.kind == "personal", PlatformRole.owner_user_id == user_id
            )
        )
    ).all()
    return row


async def test_issuing_sets_fills_the_personal_row_and_the_owner_mark(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    boss, _ = await make_user(sessions, "boss@railtech.uz", ["admin"])
    ann, _ = await make_user(sessions, "ann@railtech.uz", ["viewer"])
    await sync_policies(sessions)  # правила наборов, как их держит приложение
    manager, accountant, admin = await _ids(sessions, "tpl:MANAGER", "tpl:ACCOUNTANT", "ADMIN")
    service = UserService(sessions)
    actor = Actor.system()
    await service.update(actor, boss.id, UserPatch(platform_role_ids=[admin]))  # второй владелец

    view = await service.update(actor, ann.id, UserPatch(platform_role_ids=[manager, accountant]))

    assert sorted(view.platform_role_ids) == sorted([manager, accountant])  # показ — наборы
    assert (view.is_platform_owner, view.applied_set_id) == (False, None)
    async with sessions() as session:
        row = await _personal(session, ann.id)
        sets = await prepo.set_links_of_user(session, ann.id)
        assert row.access == merge_access([RoleGrant(dict(s.access)) for s in sets])
        assert await prepo.personal_ids_of_user(session, ann.id) == [row.id]
        rules = (await prepo.policy_rows(session))[role_subject(row.id)]
        assert rules == set(crm_policies(row.access))
        assert await verify(session) == []

    view = await service.update(actor, ann.id, UserPatch(platform_role_ids=[admin]))
    assert (view.is_platform_owner, view.applied_set_id) == (True, admin)
    view = await service.update(actor, ann.id, UserPatch(platform_role_ids=[manager]))
    assert (view.is_platform_owner, view.applied_set_id) == (False, manager)
    async with sessions() as session:
        assert (await _personal(session, ann.id)).version == 3  # одна строка, правки растят версию
        assert await verify(session) == []


async def test_editing_a_set_recomputes_the_personal_rows_of_its_holders(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await make_user(sessions, "boss@railtech.uz", ["admin"])  # админ в компании остаётся
    ann, _ = await make_user(sessions, "ann@railtech.uz", ["viewer"])
    actor = Actor.system()
    roles = PlatformRoleService(sessions)
    created = await roles.create(actor, "Узкая", "", {"crm.leads": "read"}, [])
    await UserService(sessions).update(actor, ann.id, UserPatch(platform_role_ids=[created.id]))

    await roles.update(
        actor, created.id, RolePatch(access={"crm.leads": "full"}, version=created.version)
    )

    async with sessions() as session:
        row = await _personal(session, ann.id)
        assert row.access == {"crm.leads": "full"}
        rules = (await prepo.policy_rows(session))[role_subject(row.id)]
        assert rules == set(crm_policies({"crm.leads": "full"}))
        assert rules > set(crm_policies({"crm.leads": "read"}))
        assert await verify(session) == []
