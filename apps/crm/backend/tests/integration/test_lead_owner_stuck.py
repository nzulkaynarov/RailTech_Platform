"""LEAD-OWNER-1: a lead on a service or inactive account is taken or handed over by anyone with
`crm.leads: full`; a normal lead keeps the owner rule; service accounts are never offered."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.auth import AuditLog, User
from app.models.leads import Conversation, Lead
from app.services.lead_messenger import LeadMessenger
from tests.integration.crm_helpers import PASSWORD, FakeSender, escalated_lead, login, make_user
from tests.integration.test_team_by_section import staff

pytestmark = pytest.mark.integration


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings, sender: FakeSender
) -> Iterator[TestClient]:
    app = create_app(live_settings)
    with TestClient(app) as test_client:
        container = app.state.container
        container.__dict__["lead_messenger"] = LeadMessenger(sessions, sender)
        container.__dict__.pop("lead_service", None)
        yield test_client


class Setup:
    def __init__(self, lead_id: int, robot: int, manager: Any, colleague: int) -> None:
        self.lead_id, self.robot, self.manager, self.colleague = lead_id, robot, manager, colleague


@pytest.fixture
async def setup(sessions: async_sessionmaker[AsyncSession]) -> Setup:
    """A lead stands on a service account; the employee is a manager with `crm.leads: full`."""
    robot, _ = await make_user(sessions, "robot@railtech.uz", ["admin"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == robot.id).values(is_service=True))
        lead_id = await escalated_lead(sessions)
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.owner_mode, lead.assigned_user_id = "human", robot.id
    manager = await staff(sessions, "man@railtech.uz", "Алия Каримова", ["tpl:MANAGER"])
    colleague = await staff(sessions, "col@railtech.uz", "Тимур Коллегин", ["tpl:MANAGER"])
    return Setup(lead_id, robot.id, _Acc(manager, "man@railtech.uz"), colleague)


class _Acc:
    def __init__(self, id: int, email: str) -> None:
        self.id, self.email = id, email


def act(client: TestClient, s: Setup, path: str, body: dict[str, Any] | None = None) -> Any:
    return client.post(
        f"/api/v1/leads/{s.lead_id}/{path}",
        json=body,
        headers=login(client, s.manager.email, PASSWORD),
    )


async def test_manager_hands_over_the_lead_of_a_service_account(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    done = act(client, setup, "actions/assign", {"user_id": setup.colleague})
    assert done.status_code == 200, done.text
    async with sessions() as session:
        lead = await session.get(Lead, setup.lead_id)
        audit = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "lead.assign"))
        ).one()
    assert lead is not None
    assert lead.assigned_user_id == setup.colleague
    assert (audit.after or {})["on_behalf_of_user_id"] == setup.robot


async def test_manager_takes_the_lead_of_a_service_account(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    assert act(client, setup, "actions/take").status_code == 200
    async with sessions() as session:
        lead = await session.get(Lead, setup.lead_id)
        audit = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "lead.take"))
        ).one()
    assert lead is not None
    assert lead.assigned_user_id == setup.manager.id
    assert (audit.after or {})["on_behalf_of_user_id"] == setup.robot


async def test_lead_of_an_inactive_person_can_be_taken(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id == setup.robot).values(is_service=False, is_active=False)
        )
    assert act(client, setup, "actions/take").status_code == 200


async def test_lead_of_a_working_colleague_is_still_refused(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, setup.lead_id)
        assert lead is not None
        lead.assigned_user_id = setup.colleague
    refused = act(client, setup, "actions/assign", {"user_id": setup.manager.id})
    assert refused.status_code == 403
    assert refused.json()["details"]["reason"] == "not_lead_owner"
    assert act(client, setup, "actions/take").status_code == 409


async def test_stuck_lead_needs_the_leads_right(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    viewer, _ = await make_user(sessions, "view@railtech.uz", ["viewer"])
    headers = login(client, viewer.email, PASSWORD)
    url = f"/api/v1/leads/{setup.lead_id}/actions/assign"
    assert client.post(url, json={"user_id": setup.colleague}, headers=headers).status_code == 403


async def test_service_accounts_are_not_offered_as_colleagues(
    client: TestClient, setup: Setup
) -> None:
    headers = login(client, setup.manager.email, PASSWORD)
    plain = client.get("/api/v1/team", headers=headers)
    for_lead = client.get(f"/api/v1/team?for_lead={setup.lead_id}", headers=headers)
    for answer in (plain, for_lead):
        assert answer.status_code == 200, answer.text
        assert setup.robot not in {m["id"] for m in answer.json()}
    assert setup.colleague in {m["id"] for m in for_lead.json()}


async def test_my_access_offers_take_and_reassign_on_a_stuck_lead(
    client: TestClient, setup: Setup
) -> None:
    card = client.get(
        f"/api/v1/leads/{setup.lead_id}", headers=login(client, setup.manager.email, PASSWORD)
    )
    mine = card.json()["my_access"]
    assert mine["take"] is True
    assert mine["reassign"] is True


async def test_client_hears_nothing_when_colleagues_swap_the_lead(
    client: TestClient, setup: Setup, sender: FakeSender
) -> None:
    assert act(client, setup, "actions/assign", {"user_id": setup.colleague}).status_code == 200
    assert act(client, setup, "actions/take").status_code in (200, 409)
    assert sender.sent == []


async def test_take_of_a_stuck_lead_is_internal(
    client: TestClient, setup: Setup, sender: FakeSender
) -> None:
    assert act(client, setup, "actions/take").status_code == 200
    assert sender.sent == []


async def test_mail_lead_take_sends_no_separate_notice(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    setup: Setup,
    sender: FakeSender,
) -> None:
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, setup.lead_id)
        assert lead is not None
        lead.owner_mode, lead.assigned_user_id, lead.source = "paused", None, "email"
        await session.execute(
            update(Conversation).where(Conversation.lead_id == lead.id).values(is_open=False)
        )  # mail only: no chat to say «менеджер подключился» in
    assert act(client, setup, "actions/take").status_code == 200
    assert sender.sent == []


async def test_chat_lead_taken_from_the_bot_still_tells_the_client(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    setup: Setup,
    sender: FakeSender,
) -> None:
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, setup.lead_id)
        assert lead is not None
        lead.owner_mode, lead.assigned_user_id = "paused", None
    assert act(client, setup, "actions/take").status_code == 200
    assert len(sender.sent) == 1


async def test_taking_a_spam_lead_back_stays_silent(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    setup: Setup,
    sender: FakeSender,
) -> None:
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, setup.lead_id)
        assert lead is not None
        lead.owner_mode, lead.assigned_user_id, lead.discarded_kind = "paused", None, "spam"
    assert act(client, setup, "actions/take").status_code == 200
    assert sender.sent == []


async def test_lead_made_by_a_service_account_stays_without_manager(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    from app.schemas.lead_intake import ManualLeadIn
    from app.security.principal import Principal

    container = client.app.state.container  # type: ignore[attr-defined]
    robot = Principal(setup.robot, "Platform Admin", ("admin",))
    body = ManualLeadIn(source="email", name="Клиент", email="client@example.com")
    lead_id = await container.lead_intake.create_manual(robot, body)
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
    assert lead is not None
    assert lead.assigned_user_id is None
    assert lead.owner_mode == "paused"
