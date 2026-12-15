"""Правило выдачи: никто не выдаёт и не правит выше своего уровня
(ADR-0033 п. 6, ACCESS-GRANT-LIMIT).

Держатель «вести сотрудников» (раздел `admin`) без пометки владельца выдаёт только роли в пределах
своих уровней по каждому разделу и не правит сотрудника выше себя; владелец платформы выдаёт любое,
«последний владелец» защищён по-прежнему. Один вход — создание,
правка, приглашение, сброс пароля и правка самих наборов.
"""

import datetime
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import GrantExceedsError, LastAdminError
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.services.platform_roles import PlatformRoleService, RolePatch
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.integration.crm_helpers import PASSWORD, login, make_user
from tests.integration.roles_helpers import make_client
from tests.integration.test_platform_access import Queue

pytestmark = pytest.mark.integration
SYSTEM = Actor.system()
# Кадровик: ведёт сотрудников (раздел `admin`) и видит очередь — но не директор и не владелец.
HR_ACCESS = {"admin": "full", "dashboard.queue": "full", "crm.leads": "read"}


class Stand:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self.users = UserService(sessions)
        self.roles = PlatformRoleService(sessions)

    async def code_id(self, code: str) -> int:
        async with self.sessions() as session:
            return (await prepo.by_codes(session, [code]))[0].id

    async def person(self, email: str, *role_ids: int) -> tuple[int, Actor]:
        account, _ = await make_user(self.sessions, email, ["viewer"])
        if role_ids:
            await self.users.update(SYSTEM, account.id, UserPatch(platform_role_ids=list(role_ids)))
        return account.id, Actor(account.id, "user")

    async def junior(self, email: str = "other@railtech.uz") -> int:
        """Сотрудник ниже кадровика: только очередь на чтение."""
        role = await self.roles.create(
            SYSTEM, f"Очередь {email}", "", {"dashboard.queue": "read"}, []
        )
        return (await self.person(email, role.id))[0]

    async def hr(self) -> tuple[int, Actor]:
        role = await self.roles.create(SYSTEM, "Кадровик", "", HR_ACCESS, [])
        self.hr_role = role
        return await self.person("hr@railtech.uz", role.id)

    async def legacy(self, email: str = "legacy@railtech.uz") -> tuple[int, Actor]:
        """Человек без наборов, права идут из базовой роли CRM."""
        account, _ = await make_user(self.sessions, email, ["manager"])
        return account.id, Actor(account.id, "user")


@pytest.fixture
async def stand(sessions: async_sessionmaker[AsyncSession]) -> Stand:
    return Stand(sessions)


async def _with_owner(stand: Stand) -> tuple[int, Actor]:
    return await stand.person("owner@railtech.uz", await stand.code_id("ADMIN"))


async def test_a_staff_manager_cannot_give_the_admin_role_to_self_or_another(stand: Stand) -> None:
    await _with_owner(stand)
    hr_id, hr = await stand.hr()
    other = await stand.junior()
    admin = await stand.code_id("ADMIN")
    for target in (hr_id, other):
        with pytest.raises(GrantExceedsError) as denied:
            await stand.users.update(hr, target, UserPatch(platform_role_ids=[admin]))
        assert "owner" in denied.value.details["sections"]  # type: ignore[operator]
    async with stand.sessions() as session:
        assert [r.code for r in await prepo.set_links_of_user(session, hr_id)] != ["ADMIN"]


async def test_a_role_above_own_level_in_any_section_is_refused(stand: Stand) -> None:
    await _with_owner(stand)
    _, hr = await stand.hr()
    other = await stand.junior()
    director = await stand.code_id("DIRECTOR")  # crm.clients: full — у кадровика этого раздела нет
    with pytest.raises(GrantExceedsError) as denied:
        await stand.users.update(hr, other, UserPatch(platform_role_ids=[director]))
    assert "crm.clients" in denied.value.details["sections"]  # type: ignore[operator]
    # один раздел выше (crm.leads: read -> full) — уже отказ
    narrow = await stand.roles.create(SYSTEM, "Лиды", "", {"crm.leads": "full"}, [])
    with pytest.raises(GrantExceedsError) as denied:
        await stand.users.update(hr, other, UserPatch(platform_role_ids=[narrow.id]))
    assert denied.value.details["sections"] == ["crm.leads"]


async def test_a_role_within_own_levels_is_granted(stand: Stand) -> None:
    await _with_owner(stand)
    _, hr = await stand.hr()
    other = await stand.junior()
    within = await stand.roles.create(SYSTEM, "Очередь", "", {"dashboard.queue": "read"}, [])
    view = await stand.users.update(hr, other, UserPatch(platform_role_ids=[within.id]))
    assert view.platform_role_ids == [within.id]


async def test_a_staff_manager_cannot_edit_someone_above_own_level(stand: Stand) -> None:
    owner_id, _ = await _with_owner(stand)
    director_id, _ = await stand.person("dir@railtech.uz", await stand.code_id("DIRECTOR"))
    _, hr = await stand.hr()
    within = await stand.roles.create(SYSTEM, "Очередь", "", {"dashboard.queue": "read"}, [])
    for target in (director_id, owner_id):
        with pytest.raises(GrantExceedsError):
            await stand.users.update(hr, target, UserPatch(platform_role_ids=[within.id]))
        with pytest.raises(GrantExceedsError):  # не только роли: любая правка карточки
            await stand.users.update(hr, target, UserPatch(is_active=False))
        with pytest.raises(GrantExceedsError):  # приглашение, сброс пароля и фактора — тот же вход
            await stand.users.ensure_manageable(hr, target)


async def test_the_platform_owner_can_grant_anything_to_others(stand: Stand) -> None:
    _, owner = await _with_owner(stand)
    other = await stand.junior()
    both = [await stand.code_id("DIRECTOR"), await stand.code_id("ADMIN")]
    view = await stand.users.update(owner, other, UserPatch(platform_role_ids=both))
    assert sorted(view.platform_role_ids) == sorted(both)
    assert view.is_platform_owner
    await stand.users.ensure_manageable(owner, other)


async def test_a_staff_manager_cannot_raise_own_level(stand: Stand) -> None:
    await _with_owner(stand)
    hr_id, hr = await stand.hr()
    director = await stand.code_id("DIRECTOR")
    own_role = (await stand.roles.create(SYSTEM, "Своя", "", {"admin": "full"}, [])).id
    with pytest.raises(GrantExceedsError):  # добавить себе директора к своей роли
        await stand.users.update(hr, hr_id, UserPatch(platform_role_ids=[own_role, director]))
    async with stand.sessions() as session:
        assert director not in [r.id for r in await prepo.set_links_of_user(session, hr_id)]


async def test_the_last_owner_is_still_protected(stand: Stand) -> None:
    owner_id, owner = await _with_owner(stand)
    narrow = await stand.roles.create(SYSTEM, "Очередь", "", {"dashboard.queue": "read"}, [])
    with pytest.raises(LastAdminError):
        await stand.users.update(owner, owner_id, UserPatch(platform_role_ids=[narrow.id]))


async def test_creating_and_inviting_go_through_the_same_rule(stand: Stand) -> None:
    await _with_owner(stand)
    _, hr = await stand.hr()
    admin = await stand.code_id("ADMIN")
    with pytest.raises(GrantExceedsError):
        await stand.users.create(hr, "new@railtech.uz", "New", [], platform_role_ids=[admin])
    with pytest.raises(GrantExceedsError):  # старый путь: базовая роль CRM `admin`
        await stand.users.create(hr, "legacy@railtech.uz", "Legacy", ["admin"])
    within = await stand.roles.create(SYSTEM, "Очередь", "", {"dashboard.queue": "read"}, [])
    view, _ = await stand.users.create(
        hr, "ok@railtech.uz", "Ok", [], platform_role_ids=[within.id]
    )
    assert view.platform_role_ids == [within.id]


async def test_editing_a_set_cannot_exceed_own_level(stand: Stand) -> None:
    await _with_owner(stand)
    _, hr = await stand.hr()
    with pytest.raises(GrantExceedsError):  # новый набор выше своего
        await stand.roles.create(hr, "Всё", "", {"crm.clients": "full"}, [])
    mine = await stand.roles.create(hr, "Моё", "", {"dashboard.queue": "read"}, [])  # в пределах
    with pytest.raises(GrantExceedsError):  # правка набора как обход выдачи
        await stand.roles.update(
            hr, mine.id, RolePatch(access={"crm.clients": "full"}, version=mine.version)
        )
    renamed = await stand.roles.update(hr, mine.id, RolePatch(name="Моё 2", version=mine.version))
    assert renamed.name == "Моё 2"


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    yield from make_client(sessions, live_settings, Queue())


async def test_the_api_answers_403_and_guards_invite_reset_and_second_factor(
    stand: Stand, client: TestClient
) -> None:
    owner_id, _ = await _with_owner(stand)
    await stand.hr()
    headers = login(client, "hr@railtech.uz", PASSWORD)
    director_id, _ = await stand.person("dir@railtech.uz", await stand.code_id("DIRECTOR"))
    for path, body in (
        (f"/api/v1/users/{director_id}/invite", None),
        (f"/api/v1/users/{director_id}/reset-password", None),
        (f"/api/v1/users/{owner_id}/reset-password/email", None),
        (f"/api/v1/users/{owner_id}/second-factor/reset", {"reason": "lost phone"}),
    ):
        response = client.post(path, json=body, headers=headers)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["code"] == "grant_exceeds_own"


async def test_editing_own_set_cannot_raise_own_level(stand: Stand) -> None:
    """Уровень правящего берётся из базы до правки: иначе он сравнивается сам с собой."""
    await _with_owner(stand)
    _, hr = await stand.hr()
    mine = stand.hr_role
    raised = {**HR_ACCESS, "crm.clients": "full", "eds.memo.approve": "full"}
    with pytest.raises(GrantExceedsError) as denied:
        await stand.roles.update(hr, mine.id, RolePatch(access=raised, version=mine.version))
    sections = denied.value.details["sections"]
    assert isinstance(sections, list)
    assert {"crm.clients", "eds.memo.approve"} <= set(sections)
    async with stand.sessions() as session:
        stored = await prepo.get(session, mine.id)
        assert stored is not None
        assert dict(stored.access) == HR_ACCESS  # набор не изменён


async def test_editing_a_set_held_by_someone_above_is_refused(stand: Stand) -> None:
    owner_id, _ = await _with_owner(stand)
    _, hr = await stand.hr()
    shared = await stand.roles.create(
        SYSTEM, "Общий", "", {"dashboard.queue": "read", "crm.leads": "read"}, []
    )
    admin = await stand.code_id("ADMIN")
    await stand.users.update(SYSTEM, owner_id, UserPatch(platform_role_ids=[admin, shared.id]))
    patch = RolePatch(access={"dashboard.queue": "read"}, version=shared.version)
    with pytest.raises(GrantExceedsError) as denied:  # владелец потерял бы раздел
        await stand.roles.update(hr, shared.id, patch)
    assert denied.value.details["kind"] == "holder"
    async with stand.sessions() as session:
        stored = await prepo.get(session, shared.id)
        assert stored is not None
        assert dict(stored.access) == {"dashboard.queue": "read", "crm.leads": "read"}
    # набор, который держат только равные и ниже, правится
    own = await stand.roles.create(SYSTEM, "Низкий", "", {"dashboard.queue": "read"}, [])
    await stand.person("low@railtech.uz", own.id)
    narrowed = RolePatch(access={"crm.leads": "read"}, version=own.version)
    assert (await stand.roles.update(hr, own.id, narrowed)).access == {"crm.leads": "read"}


async def test_a_person_without_sets_is_above_any_non_owner(stand: Stand) -> None:
    """Права человека без наборов — базовые роли и `erp_role_codes`; матрицей их не измерить."""
    await _with_owner(stand)
    _, hr = await stand.hr()
    legacy_id, _ = await stand.legacy()
    with pytest.raises(GrantExceedsError):  # создать с базовой ролью
        await stand.users.create(hr, "m@railtech.uz", "M", ["manager"])
    for patch in (
        UserPatch(erp_role_codes=["FINANCE", "HEAD"]),
        UserPatch(platform_access=["crm", "erp"]),
        UserPatch(roles=["manager"]),
        UserPatch(full_name="Другое имя"),
    ):
        with pytest.raises(GrantExceedsError):
            await stand.users.update(hr, legacy_id, patch)
    with pytest.raises(GrantExceedsError):  # сброс пароля, приглашение, сброс фактора
        await stand.users.ensure_manageable(hr, legacy_id)
    hr_id = hr.user_id
    assert hr_id is not None
    with pytest.raises(GrantExceedsError):  # себе базовую роль или доступ тоже не выдать
        await stand.users.update(hr, hr_id, UserPatch(roles=["admin"]))
    assert (await stand.users.get(legacy_id)).erp_role_codes == []


async def test_the_base_role_admin_without_sets_may_do_all(stand: Stand) -> None:
    """Администратор CRM без наборов (`legacy_admin`) выдаёт и правит любое: у него и так `*:*`."""
    account, _ = await make_user(stand.sessions, "boss@railtech.uz", ["admin"])
    boss = Actor(account.id, "user")
    legacy_id, _ = await stand.legacy()
    created, _ = await stand.users.create(boss, "m@railtech.uz", "M", ["manager"])
    assert created.roles == ["manager"]
    updated = await stand.users.update(boss, legacy_id, UserPatch(erp_role_codes=["FINANCE"]))
    assert updated.erp_role_codes == ["FINANCE"]
    await stand.users.ensure_manageable(boss, legacy_id)
    admin = await stand.code_id("ADMIN")
    other = await stand.junior()
    view = await stand.users.update(boss, other, UserPatch(platform_role_ids=[admin]))
    assert view.is_platform_owner


async def test_deputy_in_another_card_goes_through_the_target_rule(
    stand: Stand, client: TestClient
) -> None:
    owner_id, _ = await _with_owner(stand)
    hr_id, _ = await stand.hr()
    junior = await stand.junior()
    headers = login(client, "hr@railtech.uz", PASSWORD)
    today = datetime.date.today()
    period = {
        "deputy_from": today.isoformat(),
        "deputy_to": (today + datetime.timedelta(7)).isoformat(),
    }
    # себя заместителем владельца: заместитель действует от его имени — выше своего уровня
    denied = client.patch(
        f"/api/v1/users/{owner_id}", json={"deputy_user_id": hr_id, **period}, headers=headers
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "grant_exceeds_own"
    assert (await stand.users.get(owner_id)).deputy_user_id is None
    cleared = client.patch(
        f"/api/v1/users/{owner_id}", json={"clear_deputy": True}, headers=headers
    )
    assert cleared.status_code == 403
    # сотруднику своего уровня и ниже — можно
    allowed = client.patch(
        f"/api/v1/users/{junior}", json={"deputy_user_id": hr_id, **period}, headers=headers
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["deputy_user_id"] == hr_id
