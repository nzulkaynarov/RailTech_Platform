"""LEAD-OWNER-1: a lead on a service or inactive account is taken or handed over by anyone with
`crm.leads: full`; a normal lead keeps the owner rule; service accounts are never offered."""

from collections.abc import Iterator
from typing import Any, cast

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


# --- RESP-1 review round: leaks, ordering, one source for the buttons -------------------------


async def late_staff(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], email: str, codes: list[str]
) -> Any:
    """A person created while the app runs: its rules are reloaded as after an admin edit."""
    user_id = await staff(sessions, email, email.split("@")[0], codes)
    rbac = getattr(client.app.state, "rbac", None)  # type: ignore[attr-defined]
    if rbac is not None:
        await rbac.safe_reload()
    return _Acc(user_id, email)


async def set_lead(sessions: async_sessionmaker[AsyncSession], lead_id: int, **fields: Any) -> None:
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        for name, value in fields.items():
            setattr(lead, name, value)


async def test_lead_of_an_override_holder_is_not_free_for_everybody(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """The Director reads leads (`crm.leads: read`) but may lead some: his lead is not «free»."""
    director = await late_staff(client, sessions, "dir2@railtech.uz", ["DIRECTOR"])
    await set_lead(sessions, setup.lead_id, assigned_user_id=director.id, owner_mode="human")
    assert act(client, setup, "actions/take").status_code == 409
    refused = act(client, setup, "actions/assign", {"user_id": setup.colleague})
    assert refused.status_code == 403
    card = client.get(
        f"/api/v1/leads/{setup.lead_id}", headers=login(client, setup.manager.email, PASSWORD)
    ).json()["my_access"]
    assert (card["take"], card["reassign"], card["reply"]) == (False, False, False)


async def test_owner_who_lost_the_work_role_leaves_a_free_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """S5: an owner with no lead roles any more cannot work it — the lead is free."""
    gone, _ = await make_user(sessions, "gone@railtech.uz", ["viewer"])
    await set_lead(sessions, setup.lead_id, assigned_user_id=gone.id, owner_mode="human")
    assert act(client, setup, "actions/take").status_code == 200


async def test_refusal_names_people_without_contact_data(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """S6: `who_can` carries id and name only — never an e-mail address."""
    await set_lead(sessions, setup.lead_id, assigned_user_id=setup.colleague, owner_mode="human")
    refused = act(client, setup, "actions/assign", {"user_id": setup.manager.id})
    people = refused.json()["details"]["who_can"]
    assert people
    assert all(set(p) == {"id", "name"} for p in people)
    assert "@" not in refused.text


async def test_first_reply_to_a_free_human_lead_takes_it(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """LIST 237: the owner is a service account (mode «human»): the reply takes the lead."""
    sent = act(client, setup, "messages", {"text": "Здравствуйте"})
    assert sent.status_code in (200, 201, 202), sent.text
    async with sessions() as session:
        lead = await session.get(Lead, setup.lead_id)
    assert lead is not None
    assert lead.assigned_user_id == setup.manager.id


async def test_refused_reply_does_not_move_the_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """The channel is checked before the take: no way to answer — the lead stays where it was."""
    await set_lead(sessions, setup.lead_id, owner_mode="paused", assigned_user_id=None)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Conversation).where(Conversation.lead_id == setup.lead_id).values(is_open=False)
        )
    refused = act(client, setup, "messages", {"text": "Здравствуйте"})
    assert refused.status_code == 409, refused.text
    async with sessions() as session:
        lead = await session.get(Lead, setup.lead_id)
    assert lead is not None
    assert (lead.assigned_user_id, lead.owner_mode) == (None, "paused")


async def test_new_deal_follows_the_rule_and_never_makes_a_service_owner(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    from app.domain.errors import ForbiddenError
    from app.security.principal import Principal

    await set_lead(sessions, setup.lead_id, stage="customer")
    # A working colleague's customer is not for a stranger.
    await set_lead(sessions, setup.lead_id, assigned_user_id=setup.colleague, owner_mode="human")
    assert act(client, setup, "actions/new_deal").status_code == 403
    # A service account never becomes the owner.
    container = client.app.state.container  # type: ignore[attr-defined]
    robot = Principal(setup.robot, "Robot", ("admin",))
    await set_lead(sessions, setup.lead_id, assigned_user_id=None, owner_mode="paused")
    with pytest.raises(ForbiddenError):
        await container.lead_service.new_deal(robot, setup.lead_id)


async def test_closed_bot_lead_without_an_owner_is_closed_by_anyone_who_works_leads(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """Old rule kept: a closed lead in bot mode is nobody's, even with a stale assignee."""
    await set_lead(
        sessions, setup.lead_id, stage="lost", owner_mode="bot", assigned_user_id=setup.colleague
    )
    done = act(client, setup, "actions/discard", {"kind": "spam"})
    assert done.status_code == 200, done.text


def test_assign_needs_a_lead_a_person_leads() -> None:
    from app.services.lead_acting import assign_needs_take

    human, paused, bot = (Lead(owner_mode=m) for m in ("human", "paused", "bot"))
    assert not assign_needs_take(human, False)
    assert assign_needs_take(paused, False)
    assert not assign_needs_take(paused, True)  # a zone holder (also as deputy) hands a paused lead
    assert assign_needs_take(bot, True)


@pytest.mark.parametrize("who", ["owner", "stranger", "override"])
@pytest.mark.parametrize("state", ["colleague_human", "free_robot", "paused_nobody", "bot_owned"])
async def test_every_button_flag_equals_the_outcome_of_its_action(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    setup: Setup,
    who: str,
    state: str,
) -> None:
    """One source: each `my_access` flag is the answer of the action its button calls."""
    colleague = _Acc(setup.colleague, "col@railtech.uz")
    people = {
        "owner": colleague,
        "stranger": setup.manager,
        "override": await late_staff(client, sessions, "dir3@railtech.uz", ["DIRECTOR"]),
    }
    acting = people[who]
    headers = login(client, acting.email, PASSWORD)
    fields: dict[str, dict[str, Any]] = {
        "colleague_human": {"assigned_user_id": setup.colleague, "owner_mode": "human"},
        "free_robot": {"assigned_user_id": setup.robot, "owner_mode": "human"},
        "paused_nobody": {"assigned_user_id": None, "owner_mode": "paused"},
        "bot_owned": {"assigned_user_id": setup.colleague, "owner_mode": "bot"},
    }
    actions: dict[str, tuple[str, str, dict[str, Any] | None]] = {
        "take": ("actions/take", "take", None),
        "reassign": ("actions/assign", "reassign", {"user_id": setup.colleague}),
        "reply": ("messages", "reply", {"text": "Здравствуйте"}),
    }
    for name, (path, flag, body) in actions.items():
        if (name, who, state) == ("take", "owner", "colleague_human"):
            continue  # the owner "taking" his own lead is a no-op the card never offers
        lead_id = await escalated_lead(sessions, 7000 + len(name) * 10 + len(state))
        await set_lead(sessions, lead_id, **fields[state])
        card = client.get(f"/api/v1/leads/{lead_id}", headers=headers).json()
        offered = card["my_access"][flag]
        answer = client.post(f"/api/v1/leads/{lead_id}/{path}", json=body, headers=headers)
        ok = answer.status_code < 400
        # A refusal by the action's own precondition (the owner takes his own lead: 409) is no.
        assert ok == offered, (who, state, name, answer.status_code, answer.text)


# --- the automatic phone request is shown wherever «Взять» is pressed -------------------------


@pytest.mark.parametrize("case", ["ok", "blocked_chat", "no_bot"])
async def test_take_asks_the_phone_exactly_when_the_card_and_the_rows_say_so(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    setup: Setup,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """One rule from the server: card flag == row flag == the background request after «Взять»,
    also when there is no «manager joined» line (a free lead of a service account)."""
    import asyncio

    from app.models.leads import TelegramIdentity
    from app.services.phone_request import PhoneRequestService

    asked: list[int] = []

    async def fake(self: PhoneRequestService, lead: Lead, identity: TelegramIdentity) -> bool:
        if await self._bot_provider() is None:  # as the real one: no bot, nothing is sent
            return False
        asked.append(lead.id)
        return True

    monkeypatch.setattr(PhoneRequestService, "_via_telegram", fake)

    async def bot() -> object | None:
        return None if case == "no_bot" else object()

    container = cast(Any, client.app).state.container
    container.__dict__["telegram_bot"] = bot
    container.__dict__.pop("phone_request_service", None)
    container.__dict__.pop("lead_service", None)
    if case == "blocked_chat":
        async with sessions() as session, session.begin():
            await session.execute(
                update(TelegramIdentity)
                .where(TelegramIdentity.lead_id == setup.lead_id)
                .values(is_blocked=True)
            )
    headers = login(client, setup.manager.email, PASSWORD)
    card = client.get(f"/api/v1/leads/{setup.lead_id}", headers=headers).json()["my_access"]
    rows = client.get("/api/v1/leads?limit=100", headers=headers).json()["items"]
    row = next(r for r in rows if r["id"] == setup.lead_id)
    expected = case == "ok"
    assert card["take"] is True
    assert card["take_notice"] is None, "a free lead of a service account: no «manager joined» line"
    assert card["take_asks_phone"] is expected
    assert (row["can_take"], row["take_asks_phone"]) == (True, expected)

    assert act(client, setup, "actions/take").status_code == 200
    for _ in range(40):  # the request runs in the background of the route
        if asked:
            break
        await asyncio.sleep(0.1)
    assert bool(asked) is expected


async def test_service_account_holds_no_rights_whatever_its_roles(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """The card never offers «Взять» to a service account (the action refuses it)."""
    from app.security.principal import Principal
    from app.services import lead_acting as acting
    from app.services import team as team_service

    robot = await staff(sessions, "robot2@railtech.uz", "Робот", ["DIRECTOR", "tpl:MANAGER"])
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == robot).values(is_service=True))
    async with sessions() as session:
        assert not await team_service.holds(session, robot, "crm.leads.override", "full")
        lead = await session.get(Lead, setup.lead_id)
        assert lead is not None
        mine = await acting.my_access(session, lead, Principal(robot, "Робот", ("manager",)))
    assert (mine.take, mine.reply, mine.close) == (False, False, False)


async def test_rows_and_card_offer_hand_over_and_create_request_of_the_same_rule(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], setup: Setup
) -> None:
    """«Разобрать» and «Создать заявку» of a row, and «Передать менеджеру» of the card, come from
    `decide`: a lead of a service account (no person leads it) is open to all three."""
    headers = login(client, setup.manager.email, PASSWORD)
    card = client.get(f"/api/v1/leads/{setup.lead_id}", headers=headers).json()["my_access"]
    rows = client.get("/api/v1/leads?limit=100", headers=headers).json()["items"]
    row = next(r for r in rows if r["id"] == setup.lead_id)
    assert card["hand_over"] is True
    assert (row["can_hand_over"], row["can_create_request"]) == (True, True)

    async with sessions() as session, session.begin():
        lead = await session.get(Lead, setup.lead_id)
        assert lead is not None
        lead.assigned_user_id, lead.owner_mode = setup.colleague, "human"
    card = client.get(f"/api/v1/leads/{setup.lead_id}", headers=headers).json()["my_access"]
    rows = client.get("/api/v1/leads?limit=100", headers=headers).json()["items"]
    row = next(r for r in rows if r["id"] == setup.lead_id)
    assert card["hand_over"] is False
    assert (row["can_hand_over"], row["can_create_request"]) == (False, False)


@pytest.mark.parametrize("case", ["ok", "no_bot"])
async def test_the_reply_that_takes_a_free_lead_asks_the_phone_like_take_does(
    client: TestClient,
    setup: Setup,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """One rule «took the lead — the bot asks for the number»: the first reply to a free chat lead
    starts the same automatic request (background, same predicate) as «Взять»; no bot — none."""
    import asyncio

    from app.models.leads import TelegramIdentity
    from app.services.phone_request import PhoneRequestService

    asked: list[int] = []

    async def fake(self: PhoneRequestService, lead: Lead, identity: TelegramIdentity) -> bool:
        if await self._bot_provider() is None:
            return False
        asked.append(lead.id)
        return True

    monkeypatch.setattr(PhoneRequestService, "_via_telegram", fake)

    async def bot() -> object | None:
        return None if case == "no_bot" else object()

    container = cast(Any, client.app).state.container
    container.__dict__["telegram_bot"] = bot
    container.__dict__.pop("phone_request_service", None)
    container.__dict__.pop("lead_service", None)
    headers = login(client, setup.manager.email, PASSWORD)

    sent = client.post(
        f"/api/v1/leads/{setup.lead_id}/messages", json={"text": "Здравствуйте"}, headers=headers
    )
    assert sent.status_code == 200, sent.text
    for _ in range(40):  # the request runs in the background of the route
        if asked:
            break
        await asyncio.sleep(0.1)
    assert bool(asked) is (case == "ok")
