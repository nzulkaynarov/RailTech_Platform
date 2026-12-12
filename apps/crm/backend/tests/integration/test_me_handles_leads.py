"""`/me` отдаёт признак «ведёт лиды» — по нему строится аудитория сигнала (ENTRY-LANDING)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


async def test_me_tells_who_handles_leads(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    manager, manager_password = await make_user(sessions, "lead-owner@railtech.uz", ["manager"])
    viewer, viewer_password = await make_user(sessions, "lead-reader@railtech.uz", ["viewer"])

    mine = client.get("/api/v1/me", headers=login(client, manager.email, manager_password)).json()
    other = client.get("/api/v1/me", headers=login(client, viewer.email, viewer_password)).json()

    assert mine["handles_leads"] is True
    assert other["handles_leads"] is False
