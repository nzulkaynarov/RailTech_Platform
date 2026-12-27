"""Правка набора не поднимает личную строку, суженную вручную (SEC-CRM-5, ADR-0033 п. 6)."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories import platform_roles as prepo
from app.repositories import users as repo
from app.services.platform_roles import RolePatch
from app.services.user_views import UserPatch
from tests.integration.test_grant_limit import SYSTEM, Stand, _with_owner

pytestmark = pytest.mark.integration


async def row(stand: Stand, user_id: int) -> dict[str, str]:
    async with stand.sessions() as session:
        [personal] = await prepo.roles_of_user(session, user_id)
        return dict(personal.access)


async def narrow(stand: Stand, user_id: int, access: dict[str, str]) -> None:
    """A hand edit of the personal row, as the access screen writes it."""
    async with stand.sessions() as session, session.begin():
        await prepo.write_personal_matrix(session, user_id, (access, []), None)


async def test_a_set_edit_does_not_restore_what_was_narrowed_by_hand(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    stand = Stand(sessions)
    await _with_owner(stand)
    _, hr = await stand.hr()
    low = await stand.roles.create(SYSTEM, "S1", "", {"dashboard.queue": "read"}, [])
    high = await stand.roles.create(SYSTEM, "S2", "", {"crm.clients": "full"}, [])
    holder, _ = await stand.person("holder@railtech.uz", low.id, high.id)
    await narrow(stand, holder, {"dashboard.queue": "read"})

    wider = {"dashboard.queue": "read", "crm.leads": "read"}
    await stand.roles.update(hr, low.id, RolePatch(access=wider, version=low.version))
    assert await row(stand, holder) == wider  # the ordinary edit reaches the holder


async def test_a_set_edit_does_not_widen_the_editors_own_narrowed_row(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    stand = Stand(sessions)
    await _with_owner(stand)
    hr_id, hr = await stand.hr()
    low = await stand.roles.create(SYSTEM, "S1", "", {"dashboard.queue": "read"}, [])
    high = await stand.roles.create(SYSTEM, "S2", "", {"crm.clients": "full"}, [])
    admin_set = stand.hr_role.id
    await stand.users.update(
        SYSTEM, hr_id, UserPatch(platform_role_ids=[admin_set, low.id, high.id])
    )
    narrowed = {"admin": "full", "dashboard.queue": "full", "crm.leads": "read"}
    await narrow(stand, hr_id, narrowed)

    patch = RolePatch(access={"dashboard.queue": "read", "crm.leads": "read"}, version=low.version)
    await stand.roles.update(hr, low.id, patch)
    assert await row(stand, hr_id) == narrowed


async def test_the_owner_edits_freely_and_the_narrowed_section_stays_narrowed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    stand = Stand(sessions)
    _, owner = await _with_owner(stand)
    role = await stand.roles.create(SYSTEM, "S", "", {"admin": "full", "crm.clients": "full"}, [])
    holder, _ = await stand.person("holder@railtech.uz", role.id)
    await narrow(stand, holder, {"crm.clients": "read"})

    patch = RolePatch(
        access={"admin": "full", "crm.clients": "full", "crm.leads": "full"}, version=role.version
    )
    await stand.roles.update(owner, role.id, patch)
    assert await row(stand, holder) == {"crm.clients": "read", "crm.leads": "full"}
    async with stand.sessions() as session:
        # the base CRM role follows the personal row, not the set
        assert await repo.roles_of(session, holder) == ["manager"]
