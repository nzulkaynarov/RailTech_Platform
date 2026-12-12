"""Подсказки экрану по правилу выдачи (ADR-0033 п. 6, ACCESS-GRANT-LIMIT-UI): признаки «могу менять»
у сотрудника и «могу выдать» у набора считаются той же функцией, что и проверка, и не добавляют
запросов на каждую строку списка. Сервер при записи по-прежнему решает сам."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import GrantExceedsError
from app.repositories import users as users_repo
from app.security.audit import Actor
from app.services.user_views import UserPatch
from tests.integration.crm_helpers import PASSWORD, login
from tests.integration.roles_helpers import make_client
from tests.integration.test_grant_limit import SYSTEM, Stand, _with_owner
from tests.integration.test_platform_access import Queue

pytestmark = pytest.mark.integration


@pytest.fixture
async def stand(sessions: async_sessionmaker[AsyncSession]) -> Stand:
    return Stand(sessions)


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    yield from make_client(sessions, live_settings, Queue())


async def _world(stand: Stand) -> dict[str, Actor]:
    """Владелец, кадровик, директор, человек ниже кадровика и человек без наборов."""
    _, owner = await _with_owner(stand)
    _, hr = await stand.hr()
    await stand.person("dir@railtech.uz", await stand.code_id("DIRECTOR"))
    await stand.junior()
    await stand.roles.create(SYSTEM, "Лиды", "", {"crm.leads": "full"}, [])
    _, legacy = await stand.legacy()
    return {"owner": owner, "hr": hr, "legacy": legacy}


async def test_hints_agree_with_the_enforcement_for_every_pair(stand: Stand) -> None:
    """Для каждого читающего: признак совпадает с тем, что делает проверка (один разбор уровня)."""
    actors = await _world(stand)
    for name, actor in actors.items():
        for view in await stand.users.list_all(actor):
            try:
                await stand.users.ensure_manageable(actor, view.id)
                allowed = True
            except GrantExceedsError:
                allowed = False
            assert view.can_manage is allowed, (name, view.email)
        for role in await stand.roles.list_roles(actor):
            target = await stand.junior(f"probe-{name}-{role.id}@railtech.uz")
            try:
                await stand.users.update(actor, target, UserPatch(platform_role_ids=[role.id]))
                granted = True
            except GrantExceedsError:
                granted = False
            assert role.can_grant is granted, (name, role.name)


async def test_the_owner_sees_everything_and_a_manager_sees_the_limits(stand: Stand) -> None:
    actors = await _world(stand)
    owner_roles = await stand.roles.list_roles(actors["owner"])
    assert all(r.can_grant for r in owner_roles)
    assert all(u.can_manage for u in await stand.users.list_all(actors["owner"]))
    hr_roles = {r.code or r.name: r.can_grant for r in await stand.roles.list_roles(actors["hr"])}
    assert hr_roles["ADMIN"] is False
    assert hr_roles["DIRECTOR"] is False
    assert hr_roles["Лиды"] is False  # crm.leads: full выше своего read
    hr_users = {u.email: u.can_manage for u in await stand.users.list_all(actors["hr"])}
    assert hr_users["owner@railtech.uz"] is False
    assert hr_users["dir@railtech.uz"] is False
    assert hr_users["legacy@railtech.uz"] is False
    assert hr_users["other@railtech.uz"] is True
    assert hr_users["hr@railtech.uz"] is True  # свою карточку правит любой


async def test_without_an_actor_there_are_no_hints(stand: Stand) -> None:
    await _world(stand)
    assert all(u.can_manage is None for u in await stand.users.list_all())
    assert all(r.can_grant is None for r in await stand.roles.list_roles())


async def test_the_list_costs_the_same_number_of_queries_for_any_size(
    stand: Stand, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Без N+1: уровень читающего считается один раз на запрос, строки — из уже прочитанного."""
    actors = await _world(stand)
    engine = sessions.kw["bind"].sync_engine
    counted: list[str] = []

    def count(*args: object, **kwargs: object) -> None:
        counted.append("q")

    async def queries(call: object) -> int:
        counted.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            await call  # type: ignore[misc]
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(counted)

    hr = actors["hr"]
    few_users = await queries(stand.users.list_all(hr))
    few_roles = await queries(stand.roles.list_roles(hr))
    for i in range(8):
        await stand.junior(f"extra{i}@railtech.uz")
        await stand.roles.create(SYSTEM, f"Набор {i}", "", {"dashboard.queue": "read"}, [])
    assert await queries(stand.users.list_all(hr)) == few_users
    assert await queries(stand.roles.list_roles(hr)) == few_roles


async def test_the_denial_names_the_level_and_the_api_exposes_the_hints(
    stand: Stand, client: TestClient
) -> None:
    await _world(stand)
    headers = login(client, "hr@railtech.uz", PASSWORD)
    users = {u["email"]: u for u in client.get("/api/v1/users", headers=headers).json()}
    assert users["owner@railtech.uz"]["can_manage"] is False
    assert users["other@railtech.uz"]["can_manage"] is True
    roles = {r["name"]: r for r in client.get("/api/v1/platform-roles", headers=headers).json()}
    assert roles["Лиды"]["can_grant"] is False
    one = client.get(f"/api/v1/users/{users['owner@railtech.uz']['id']}", headers=headers)
    assert one.json()["can_manage"] is False
    # отказ называет нужный уровень по разделу
    other = users["other@railtech.uz"]["id"]
    denied = client.patch(
        f"/api/v1/users/{other}", json={"platform_role_ids": [roles["Лиды"]["id"]]}, headers=headers
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["details"]["levels"] == {"crm.leads": "full"}


async def test_a_forbidden_target_is_refused_before_a_step_up_code_is_asked(
    stand: Stand, client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Заведомо запрещённое не просит код второго фактора: сперва отказ по уровню."""
    actors = await _world(stand)
    hr = actors["hr"]
    headers = login(client, "hr@railtech.uz", PASSWORD)
    async with sessions() as session, session.begin():
        user = await users_repo.get(session, hr.user_id or 0)
        assert user is not None
        user.totp_enabled_at = datetime.now(UTC)  # вход с кодом включён уже после входа
    junior = await stand.roles.create(SYSTEM, "Низкий", "", {"dashboard.queue": "read"}, [])
    owner = actors["owner"].user_id
    denied = client.patch(
        f"/api/v1/users/{owner}", json={"platform_role_ids": [junior.id]}, headers=headers
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "grant_exceeds_own"  # а не step_up_required
    # человек ниже уровня: код нужен, как и раньше
    other = await stand.junior("someone@railtech.uz")
    asked = client.patch(
        f"/api/v1/users/{other}", json={"platform_role_ids": [junior.id]}, headers=headers
    )
    assert asked.status_code == 403
    assert asked.json()["code"] == "step_up_required"
