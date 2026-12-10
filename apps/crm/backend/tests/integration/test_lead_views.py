"""LID-1: six lead views, one SQL rule each — the list and `/leads/view-counts` never disagree."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.leads import Lead
from app.models.qualification import Escalation
from app.repositories import lead_views
from app.services import web_lead_sla
from tests.integration.crm_helpers import escalated_lead, login, make_user
from tests.integration.test_lead_intake import web_body

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)


@pytest.fixture
def client(live_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


def ago(**delta: float) -> datetime:
    return NOW - timedelta(**delta)


async def add_lead(sessions: async_sessionmaker[AsyncSession], **fields: Any) -> int:
    async with sessions() as session, session.begin():
        lead = Lead(**{"display_name": "Лид", "owner_mode": "human", **fields})
        session.add(lead)
        await session.flush()
        return lead.id


def listed(client: TestClient, headers: dict[str, str], view: str, **params: Any) -> list[int]:
    ids: list[int] = []
    offset = 0
    while True:
        response = client.get(
            "/api/v1/leads",
            params={"view": view, "limit": 5, "offset": offset, **params},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        ids += [item["id"] for item in body["items"]]
        offset += 5
        if offset >= body["total"]:
            return ids


def counts(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    response = client.get("/api/v1/leads/view-counts", headers=headers)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_every_view_count_equals_list_and_rules_hold(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, password = await make_user(sessions, "views-me@railtech.uz", ["manager"])
    other, _ = await make_user(sessions, "views-other@railtech.uz", ["manager"])
    headers = login(client, me.email, password)

    web = {"source": "web", "owner_mode": "paused", "stage": "new"}
    ids = {
        # a new web request nobody answered, deadline ahead
        "web_new": await add_lead(
            sessions,
            **web,
            last_lead_msg_at=ago(hours=1),
            first_response_due_at=NOW + timedelta(hours=1),
        ),
        # the same, deadline passed
        "web_late": await add_lead(
            sessions,
            **web,
            last_lead_msg_at=ago(hours=5),
            first_response_due_at=ago(hours=1),
        ),
        "mine_waiting": await add_lead(
            sessions,
            assigned_user_id=me.id,
            last_lead_msg_at=ago(hours=1),
            last_human_msg_at=ago(hours=2),
        ),
        "mine_answered": await add_lead(
            sessions,
            assigned_user_id=me.id,
            last_lead_msg_at=ago(hours=3),
            last_human_msg_at=ago(hours=1),
        ),
        "other_waiting": await add_lead(
            sessions, assigned_user_id=other.id, last_lead_msg_at=ago(hours=1)
        ),
        "bot_answered": await add_lead(
            sessions,
            owner_mode="bot",
            last_lead_msg_at=ago(hours=2),
            last_bot_msg_at=ago(hours=1),
        ),
        # the bot got a message and has not replied yet: still the bot's conversation
        "bot_unanswered": await add_lead(
            sessions, owner_mode="bot", last_lead_msg_at=ago(minutes=1)
        ),
        "handoff_late": await add_lead(
            sessions, owner_mode="paused", stage="handoff", last_lead_msg_at=ago(hours=3)
        ),
        "client_chat": await add_lead(
            sessions,
            stage="customer",
            assigned_user_id=me.id,
            last_lead_msg_at=ago(minutes=5),
        ),
        "lost": await add_lead(sessions, stage="lost", last_lead_msg_at=ago(days=3)),
        "won": await add_lead(sessions, stage="won", assigned_user_id=me.id),
        "spam": await add_lead(sessions, discarded_kind="spam", last_lead_msg_at=ago(hours=1)),
        "duplicate": await add_lead(sessions, discarded_kind="duplicate", assigned_user_id=me.id),
        "erased": await add_lead(sessions, erased_at=ago(days=1), last_lead_msg_at=ago(hours=1)),
    }
    async with sessions() as session, session.begin():
        session.add(
            Escalation(
                lead_id=ids["handoff_late"],
                reason_codes=["price_or_contract_asked"],
                priority="hot",
                sla_due_at=ago(minutes=10),
            )
        )

    expected = {
        "waiting": {
            "web_new",
            "web_late",
            "mine_waiting",
            "other_waiting",
            "handoff_late",
            "client_chat",
        },
        "mine": {"mine_waiting", "mine_answered", "client_chat"},
        "unassigned": {"web_new", "web_late", "handoff_late"},
        "overdue": {"web_late", "handoff_late"},
        "all": {
            "web_new",
            "web_late",
            "mine_waiting",
            "mine_answered",
            "other_waiting",
            "bot_answered",
            "bot_unanswered",
            "handoff_late",
            "client_chat",
        },
        "closed": {"lost", "won", "spam", "duplicate"},
    }
    numbers = counts(client, headers)
    assert set(numbers) == set(lead_views.VIEWS)
    assert numbers["team"] is None  # no zone held: no «Команда» (LID-4, test_lead_team)
    for view, names in expected.items():
        got = listed(client, headers, view)
        assert set(got) == {ids[n] for n in names}, view
        assert len(got) == len(set(got)) == numbers[view] == len(names), view
    # The bot hands over: the same leads move to «Без менеджера» and «Ждут ответа».
    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id.in_([ids["bot_answered"], ids["bot_unanswered"]]))
            .values(owner_mode="paused")
        )
    assert {ids["bot_answered"], ids["bot_unanswered"]} <= set(listed(client, headers, "waiting"))
    assert {ids["bot_answered"], ids["bot_unanswered"]} <= set(
        listed(client, headers, "unassigned")
    )
    after = counts(client, headers)
    for view in lead_views.VIEWS:
        assert after[view] == (len(listed(client, headers, view)) if view != "team" else None), view
    assert after["unassigned"] == numbers["unassigned"] + 2
    assert after["waiting"] == numbers["waiting"] + 2
    assert ids["erased"] not in {i for v in expected for i in listed(client, headers, v)}

    # Another manager sees his own «mine», the rest is the same for everyone.
    other_headers = login(client, other.email, "Str0ng-password-42")
    other_numbers = counts(client, other_headers)
    assert other_numbers["mine"] == 1
    assert {k: v for k, v in other_numbers.items() if k != "mine"} == {
        k: v for k, v in after.items() if k != "mine"
    }


async def test_web_request_waits_leaves_on_reply_and_returns_on_repeat(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    manager, password = await make_user(sessions, "views-web@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)

    first = client.post("/api/v1/leads/web", json=web_body(live_settings))
    assert first.status_code == 202, first.text
    lead_id = first.json()["lead_id"]
    for view in ("waiting", "unassigned", "all"):
        assert listed(client, headers, view) == [lead_id], view
    assert counts(client, headers) == {
        "waiting": 1,
        "mine": 0,
        "unassigned": 1,
        "overdue": 0,
        "all": 1,
        "closed": 0,
        "team": None,
    }

    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id == lead_id)
            .values(last_human_msg_at=datetime.now(UTC), assigned_user_id=manager.id)
        )
    after_reply = counts(client, headers)
    assert (after_reply["waiting"], after_reply["unassigned"], after_reply["mine"]) == (0, 0, 1)
    assert listed(client, headers, "waiting") == []

    again = client.post(
        "/api/v1/leads/web", json=web_body(live_settings, text="Ещё вопрос про сроки")
    )
    assert again.status_code == 202, again.text
    assert again.json()["lead_id"] == lead_id
    assert listed(client, headers, "waiting") == [lead_id]
    assert counts(client, headers)["waiting"] == 1


async def test_search_finds_name_company_phone_email_and_message_text(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    manager, password = await make_user(sessions, "views-q@railtech.uz", ["manager"])
    headers = login(client, manager.email, password)
    lead_id = client.post("/api/v1/leads/web", json=web_body(live_settings)).json()["lead_id"]
    await add_lead(sessions, display_name="Посторонний", last_lead_msg_at=ago(hours=1))

    for q in ("Алишер", "Рельс", "90 123 45 67", "+998901234567", "a@rail.uz", "интеграция POS"):
        assert listed(client, headers, "all", q=q) == [lead_id], q
    assert listed(client, headers, "waiting", q="Посторонний") != []
    assert listed(client, headers, "closed", q="Алишер") == []


async def test_web_request_the_bot_answers_stays_in_manager_views_until_taken(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """WEB-LEAD-TG-BOT: the client came to Telegram by the link and the bot answers by the
    request. No manager took it, so the request stays in «Без менеджера», the inbox and the
    counters; past the deadline it is «Просроченные» and the reminder goes out — the screen and
    the reminder never disagree. A manager taking it ends the deadline and the views."""
    me, password = await make_user(sessions, "bot-web-me@railtech.uz", ["manager"])
    headers = login(client, me.email, password)
    base = {"source": "web", "owner_mode": "bot", "stage": "new"}
    ahead = await add_lead(
        sessions,
        **base,
        last_lead_msg_at=ago(minutes=5),
        last_bot_msg_at=ago(minutes=4),
        first_response_due_at=NOW + timedelta(hours=1),
    )
    late = await add_lead(
        sessions,
        **base,
        last_lead_msg_at=ago(hours=3),
        last_bot_msg_at=ago(hours=3),
        first_response_due_at=ago(hours=1),
    )
    plain_bot = await add_lead(
        sessions,
        owner_mode="bot",
        last_lead_msg_at=ago(minutes=5),
        last_bot_msg_at=ago(minutes=4),
    )
    inbox = client.get("/api/v1/inbox", headers=headers).json()
    assert {item["id"] for item in inbox["unassigned"]} == {ahead, late}

    assert set(listed(client, headers, "unassigned")) == {ahead, late}
    assert set(listed(client, headers, "overdue")) == {late}
    assert plain_bot not in set(listed(client, headers, "unassigned"))
    numbers = counts(client, headers)
    assert (numbers["unassigned"], numbers["overdue"]) == (2, 1)
    lead = client.get(f"/api/v1/leads/{late}", headers=headers).json()
    assert lead["first_response_overdue"] is True
    assert await web_lead_sla.overdue_ids(sessions, datetime.now(UTC)) == [late]

    async with sessions() as session, session.begin():
        await session.execute(update(Lead).where(Lead.id == late).values(assigned_user_id=me.id))
    assert late not in set(listed(client, headers, "unassigned"))
    assert late not in set(listed(client, headers, "overdue"))
    assert counts(client, headers)["overdue"] == 0
    assert await web_lead_sla.overdue_ids(sessions, datetime.now(UTC)) == []


async def test_lead_taken_and_returned_to_the_bot_leaves_manager_views_and_inbox(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """WEB-LEAD-TG-BOT: a manager took a web request past its deadline and gave it back to the bot.
    The bot leads it again: the stale deadline must not keep it in «Без менеджера»,
    «Просроченные», «Ждут ответа», the inbox and the counters."""
    me, password = await make_user(sessions, "bot-back-me@railtech.uz", ["manager"])
    headers = login(client, me.email, password)
    lead_id = await escalated_lead(sessions, tg_user_id=5102)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id == lead_id)
            .values(
                owner_mode="bot",
                source="web",
                last_lead_msg_at=ago(hours=3),
                last_bot_msg_at=ago(hours=3),
                first_response_due_at=ago(hours=1),
            )
        )
    assert lead_id in set(listed(client, headers, "overdue"))

    base = f"/api/v1/leads/{lead_id}/actions"
    assert client.post(f"{base}/take", headers=headers).status_code == 200
    assert client.post(f"{base}/return_to_bot", json={}, headers=headers).status_code == 200

    for view in ("unassigned", "overdue", "waiting"):
        assert lead_id not in set(listed(client, headers, view)), view
    inbox = client.get("/api/v1/inbox", headers=headers).json()
    assert lead_id not in {item["id"] for item in inbox["unassigned"]}
    numbers = counts(client, headers)
    assert (numbers["unassigned"], numbers["overdue"]) == (0, 0)
    assert await web_lead_sla.overdue_ids(sessions, datetime.now(UTC)) == []
