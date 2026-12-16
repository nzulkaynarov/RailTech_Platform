"""`GET /api/v1/team/service-ids` (ACCESS-CATALOG-SCOPE): id служебных записей, только числа."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import User
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


async def test_an_employee_without_users_read_gets_ids_only_and_inactive_ones_count(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    manager, password = await make_user(sessions, "dilshod@railtech.uz", ["manager"])
    robot, _ = await make_user(sessions, "robot-one@railtech.uz", ["manager"])
    sleeping, _ = await make_user(sessions, "robot-two@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == robot.id).values(is_service=True))
        await session.execute(
            update(User).where(User.id == sleeping.id).values(is_service=True, is_active=False)
        )
    headers = login(client, manager.email, password)

    # у менеджера нет права на раздел «Пользователи»: общий список ему закрыт
    assert client.get("/api/v1/users", headers=headers).status_code == 403

    response = client.get("/api/v1/team/service-ids", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == sorted([robot.id, sleeping.id])  # только числа; отключённая тоже
    assert manager.email not in response.text
    assert "robot" not in response.text


async def test_without_a_session_there_is_no_answer(client: TestClient) -> None:
    assert client.get("/api/v1/team/service-ids").status_code in (401, 403)
