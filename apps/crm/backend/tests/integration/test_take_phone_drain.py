"""CRM-CONN-LEAK: фоновая просьба о номере после «Взять» доживает до остановки приложения.

Раньше задача `_ask_phone` не ждалась: остановка приложения убирала пул соединений раньше, чем
она брала сессию, и соединение оставалось открытым до сборщика мусора (ResourceWarning из
`BaseConnection.__del__` падал на случайном соседнем тесте).
"""

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from tests.integration.crm_helpers import escalated_lead, login, make_user

pytestmark = pytest.mark.integration


async def test_the_phone_request_started_by_take_finishes_before_the_app_stops(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    finished: list[int] = []

    async def request_phone(who: Any, lead_id: int, **_: Any) -> Any:
        await asyncio.sleep(0.3)  # работа дольше, чем остановка приложения без ожидания
        finished.append(lead_id)
        return SimpleNamespace()

    lead_id = await escalated_lead(sessions)
    manager, password = await make_user(sessions, "drain@railtech.uz", ["manager"])
    app = create_app(live_settings)
    with TestClient(app) as client:
        app.state.container.__dict__["phone_request_service"] = SimpleNamespace(
            request_phone=request_phone
        )
        headers = login(client, manager.email, password)
        done = client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=headers)
        assert done.status_code == 200, done.text
        assert finished == [], "просьба идёт в фоне, «Взять» её не ждёт"
    assert finished == [lead_id]
