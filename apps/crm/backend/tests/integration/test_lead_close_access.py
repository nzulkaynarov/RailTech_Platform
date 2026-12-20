"""LEAD-CLOSE-PATH: кто закрывает, отбрасывает и стирает лида — владелец, держатель зоны, админ."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.escalation import HANDED_OVER
from app.main import create_app
from app.models.leads import Lead, LeadNote
from app.models.qualification import Escalation
from app.models.responsibility_zones import ResponsibilityZone
from app.services.lead_messenger import LeadMessenger
from tests.integration.crm_helpers import (
    FakeCloseReasons,
    FakeSender,
    escalated_lead,
    login,
    make_override_holder,
    make_user,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    app = create_app(live_settings)
    with TestClient(app) as test_client:
        container = app.state.container
        container.__dict__["lead_messenger"] = LeadMessenger(sessions, FakeSender())
        container.__dict__["close_reasons"] = FakeCloseReasons()
        container.__dict__.pop("lead_service", None)
        yield test_client


def url(lead_id: int, path: str) -> str:
    return f"/api/v1/leads/{lead_id}/{path}"


async def lead_row(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> Lead:
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    return lead


async def notes(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> list[str]:
    async with sessions() as session:
        rows = await session.scalars(select(LeadNote.text).where(LeadNote.lead_id == lead_id))
        return list(rows.all())


async def hold_zone(sessions: async_sessionmaker[AsyncSession], code: str, user_id: int) -> None:
    """Зоны из миграции стираются между тестами — заводим нужную и назначаем ответственного."""
    async with sessions() as session, session.begin():
        session.add(
            ResponsibilityZone(
                code=code,
                name_ru=code,
                name_uz=code,
                name_en=code,
                sections=["crm.leads"],
                responsible_user_id=user_id,
            )
        )


async def owned_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], tg: int = 5001
) -> tuple[int, int]:
    """Лид, который ведёт сотрудник `own`; возвращает (id лида, id владельца)."""
    lead_id = await escalated_lead(sessions, tg)
    owner, password = await make_user(sessions, f"own{tg}@railtech.uz", ["manager"])
    taken = client.post(url(lead_id, "actions/take"), headers=login(client, owner.email, password))
    assert taken.status_code == 200
    return lead_id, owner.id


async def test_other_employee_cannot_close_discard_or_erase(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, _ = await owned_lead(client, sessions)
    other, password = await make_user(sessions, "other@railtech.uz", ["manager"])
    headers = login(client, other.email, password)
    card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
    assert card["my_access"]["close"] is False
    assert card["my_access"]["discard"] is False
    lost = client.post(
        url(lead_id, "actions/close_lost"), json={"lost_reason": "x"}, headers=headers
    )
    assert lost.status_code == 403
    for kind in ("spam", "test"):
        res = client.post(url(lead_id, "actions/discard"), json={"kind": kind}, headers=headers)
        assert res.status_code == 403
        assert res.json()["details"]["reason"] == "not_lead_owner"
    row = await lead_row(sessions, lead_id)
    assert (row.stage, row.erased_at, row.discarded_kind) == ("in_progress", None, None)


async def test_zone_holder_erases_a_test_lead_of_a_colleague(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, _ = await owned_lead(client, sessions)
    holder, password = await make_user(sessions, "zone@railtech.uz", ["manager"])
    await hold_zone(sessions, "first_contact", holder.id)
    headers = login(client, holder.email, password)
    mine = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()["my_access"]
    assert (mine["close"], mine["discard"], mine["led_by_name"]) == (True, True, "own5001")
    res = client.post(url(lead_id, "actions/discard"), json={"kind": "test"}, headers=headers)
    assert res.status_code == 200, res.text
    row = await lead_row(sessions, lead_id)
    assert row.erased_at is not None
    assert row.discarded_kind == "test"


async def test_zone_holder_closes_a_colleagues_lead_and_history_says_who(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, owner_id = await owned_lead(client, sessions)
    holder, password = await make_user(sessions, "sales@railtech.uz", ["manager"])
    await hold_zone(sessions, "sales", holder.id)
    headers = login(client, holder.email, password)
    options = client.get("/api/v1/leads/close_options", headers=headers).json()
    res = client.post(
        url(lead_id, "actions/close_lost"),
        json={"lost_reason": options["reasons"][0]["code"]},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    row = await lead_row(sessions, lead_id)
    assert (row.stage, row.assigned_user_id) == ("lost", holder.id)
    assert row.assigned_user_id != owner_id
    assert await notes(sessions, lead_id) == ["закрыл sales (вёл own5001)"]


async def test_admin_closes_and_discards_a_colleagues_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id, _ = await owned_lead(client, sessions)
    admin, password = await make_override_holder(client, sessions, "boss@railtech.uz")
    headers = login(client, admin.email, password)
    res = client.post(url(lead_id, "actions/discard"), json={"kind": "spam"}, headers=headers)
    assert res.status_code == 200, res.text
    assert (await lead_row(sessions, lead_id)).discarded_kind == "spam"
    assert await notes(sessions, lead_id) == ["закрыл boss (вёл own5001)"]


async def test_lead_without_owner_is_closed_by_anyone_who_works_leads(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    lead_id = await escalated_lead(sessions)
    worker, password = await make_user(sessions, "free@railtech.uz", ["manager"])
    headers = login(client, worker.email, password)
    mine = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()["my_access"]
    assert (mine["close"], mine["discard"], mine["take"], mine["led_by_name"]) == (
        True,
        True,
        True,
        None,
    )
    res = client.post(
        url(lead_id, "actions/close_lost"), json={"lost_reason": "x"}, headers=headers
    )
    assert res.status_code == 200, res.text
    row = await lead_row(sessions, lead_id)
    assert (row.stage, row.assigned_user_id) == ("lost", worker.id)
    assert await notes(sessions, lead_id) == []


async def test_handed_over_lead_is_not_closed_by_a_stranger_but_by_the_owner_zone_or_admin(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """«Передать менеджеру» (paused + назначенный): посторонний лида не закрывает."""
    lead_id = await escalated_lead(sessions, 5002)
    target, _ = await make_user(sessions, "target@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.owner_mode = "paused"
        lead.assigned_user_id = target.id
        escalation = await session.scalar(select(Escalation).where(Escalation.lead_id == lead_id))
        assert escalation is not None
        escalation.reason_codes = [HANDED_OVER]  # a real hand-over names the colleague
    stranger, password = await make_user(sessions, "stranger@railtech.uz", ["manager"])
    headers = login(client, stranger.email, password)
    mine = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()["my_access"]
    assert (mine["close"], mine["discard"], mine["take"]) == (False, False, False)
    lost = client.post(
        url(lead_id, "actions/close_lost"), json={"lost_reason": "x"}, headers=headers
    )
    assert lost.status_code == 403
    res = client.post(url(lead_id, "actions/discard"), json={"kind": "test"}, headers=headers)
    assert res.status_code == 403
    row = await lead_row(sessions, lead_id)
    assert (row.assigned_user_id, row.erased_at, row.discarded_kind) == (target.id, None, None)
    assert await notes(sessions, lead_id) == []
    # Администратор закрывает, и история говорит, кто вёл.
    admin, admin_password = await make_override_holder(client, sessions, "adm@railtech.uz")
    admin_headers = login(client, admin.email, admin_password)
    card = client.get(f"/api/v1/leads/{lead_id}", headers=admin_headers).json()["my_access"]
    assert card["led_by_name"] == "target"
    done = client.post(
        url(lead_id, "actions/discard"), json={"kind": "spam"}, headers=admin_headers
    )
    assert done.status_code == 200, done.text
    assert await notes(sessions, lead_id) == ["закрыл adm (вёл target)"]
