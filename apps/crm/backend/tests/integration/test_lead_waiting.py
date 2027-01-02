"""LEADS-WAIT-1: «since when the client waits» is one fact of the lead row, the same rule as the
«Ждут ответа» / «Просроченные» views; the site request is the first item of the conversation."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models.inbound_mail import InboundMail
from app.models.leads import Conversation, Lead, Message
from app.models.qualification import QualifierRun
from app.services.lead_thread import MAIL_ITEM_BASE, WEB_REQUEST_ITEM_ID
from tests.integration.crm_helpers import login, make_user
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


async def headers_of(
    sessions: async_sessionmaker[AsyncSession], client: TestClient
) -> tuple[int, dict[str, str]]:
    me, password = await make_user(sessions, "waiting-me@railtech.uz", ["manager"])
    return me.id, login(client, me.email, password)


def rows(client: TestClient, headers: dict[str, str], view: str) -> dict[int, Any]:
    response = client.get("/api/v1/leads", params={"view": view, "limit": 200}, headers=headers)
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


def conversation(
    client: TestClient, headers: dict[str, str], lead_id: int, **params: Any
) -> list[dict[str, Any]]:
    response = client.get(f"/api/v1/leads/{lead_id}/messages", params=params, headers=headers)
    assert response.status_code == 200, response.text
    result: list[dict[str, Any]] = response.json()
    return result


def post_web(client: TestClient, settings: Settings, **patch: Any) -> int:
    response = client.post("/api/v1/leads/web", json=web_body(settings, **patch))
    assert response.status_code == 202, response.text
    lead_id = response.json()["lead_id"]
    assert isinstance(lead_id, int)
    return lead_id


async def test_waiting_since_follows_the_waiting_and_overdue_views_in_every_view(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, headers = await headers_of(sessions, client)
    web = {"source": "web", "owner_mode": "paused", "stage": "new"}
    asked = ago(hours=5)
    ids = {
        "new": await add_lead(
            sessions,
            **web,
            last_lead_msg_at=asked,
            first_response_due_at=NOW + timedelta(hours=1),
        ),
        "answered": await add_lead(
            sessions,
            assigned_user_id=me,
            last_lead_msg_at=ago(hours=3),
            last_human_msg_at=ago(hours=1),
        ),
        # past its first-response deadline, nobody took it, the bot has answered in Telegram
        "overdue_no_manager": await add_lead(
            sessions,
            source="web",
            owner_mode="bot",
            last_lead_msg_at=asked,
            last_bot_msg_at=ago(hours=4),
            first_response_due_at=ago(hours=1),
        ),
        "closed": await add_lead(
            sessions, stage="lost", assigned_user_id=me, last_lead_msg_at=asked
        ),
    }
    waits = {ids["new"], ids["overdue_no_manager"]}

    seen: dict[int, set[str | None]] = {}
    for view in ("waiting", "mine", "unassigned", "overdue", "all", "closed"):
        for lead_id, row in rows(client, headers, view).items():
            seen.setdefault(lead_id, set()).add(row["waiting_since"])
    assert set(seen) == set(ids.values())
    for lead_id, values in seen.items():
        assert len(values) == 1, lead_id
        assert (values != {None}) == (lead_id in waits), lead_id
    assert at(next(iter(seen[ids["new"]]))) == asked
    # one rule: exactly the leads of «Ждут ответа» and «Просроченные» carry the fact
    assert set(rows(client, headers, "waiting")) | set(rows(client, headers, "overdue")) == waits

    for name, lead_id in ids.items():
        card = client.get(f"/api/v1/leads/{lead_id}", headers=headers)
        assert (card.json()["waiting_since"] is not None) == (lead_id in waits), name
    inbox = client.get("/api/v1/inbox", headers=headers).json()
    for group in ("escalations", "mine", "unassigned"):
        for row in inbox[group]:
            assert (row["waiting_since"] is not None) == (row["id"] in waits), row["id"]


async def add_message_at(
    sessions: async_sessionmaker[AsyncSession], lead_id: int, when: datetime, text: str
) -> None:
    async with sessions() as session, session.begin():
        talk = await session.scalar(select(Conversation).where(Conversation.lead_id == lead_id))
        if talk is None:
            talk = Conversation(lead_id=lead_id, tg_chat_id=1000 + lead_id)
            session.add(talk)
            await session.flush()
        session.add(Message(conversation_id=talk.id, role="lead", text=text, created_at=when))


def at(value: str | None) -> datetime:
    assert value is not None
    return datetime.fromisoformat(value)


async def test_a_client_who_writes_again_keeps_the_time_of_the_first_unanswered(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, headers = await headers_of(sessions, client)
    mine = {"assigned_user_id": me, "last_human_msg_at": ago(days=4)}
    persistent = await add_lead(sessions, **mine, last_lead_msg_at=ago(minutes=5))
    await add_message_at(sessions, persistent, ago(days=6), "до нашего ответа")
    for when in (ago(days=3), ago(days=1), ago(minutes=5)):
        await add_message_at(sessions, persistent, when, "ещё раз")
    one_day = await add_lead(sessions, **mine, last_lead_msg_at=ago(days=1))
    await add_message_at(sessions, one_day, ago(days=1), "вопрос")
    # a letter is the first unanswered inbound, a chat message follows it
    mailed = await add_lead(sessions, **mine, last_lead_msg_at=ago(hours=1))
    async with sessions() as session, session.begin():
        session.add(
            InboundMail(
                message_id="<wait-1@client.test>",
                mailbox="crm@railtech.test",
                uidvalidity=1,
                uid=1,
                from_email="buyer@client.test",
                received_at=ago(days=2),
                lead_id=mailed,
            )
        )
    await add_message_at(sessions, mailed, ago(hours=1), "получили письмо?")
    answered = await add_lead(sessions, **mine, last_lead_msg_at=ago(days=5))

    got = rows(client, headers, "mine")
    assert got[answered]["waiting_since"] is None
    assert at(got[persistent]["waiting_since"]) == ago(days=3)
    assert at(got[mailed]["waiting_since"]) == ago(days=2)
    assert at(got[one_day]["waiting_since"]) == ago(days=1)

    # the column sorts by the shown value: the longest wait first, who does not wait is last
    def order(direction: str) -> list[int]:
        response = client.get(
            "/api/v1/leads",
            params={"view": "mine", "sort": "waiting", "order": direction},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert order("asc") == [persistent, mailed, one_day, answered]
    assert order("desc") == [one_day, mailed, persistent, answered]


async def test_an_unanswered_site_request_is_where_the_wait_starts(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    _, headers = await headers_of(sessions, client)
    lead_id = post_web(client, live_settings)
    came = ago(days=3)
    async with sessions() as session, session.begin():
        await session.execute(update(Lead).where(Lead.id == lead_id).values(created_at=came))
    post_web(client, live_settings, text="Где ответ?")

    assert at(rows(client, headers, "waiting")[lead_id]["waiting_since"]) == came


@pytest.mark.parametrize("old", [False, True])
async def test_site_request_is_the_first_inbound_item_of_the_conversation(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    old: bool,
) -> None:
    _, headers = await headers_of(sessions, client)
    lead_id = post_web(client, live_settings, text="Нужны крепежные изделия")
    client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=headers)
    if old:  # a lead from before the request was written as a message
        await keep_only_the_summary(sessions, lead_id)

    row = rows(client, headers, "mine")[lead_id]
    assert row["unread"] is True
    assert row["waiting_since"] is not None
    items = conversation(client, headers, lead_id)
    assert [(m["role"], m["channel"], m["text"]) for m in items] == [
        ("lead", "web", "Нужны крепежные изделия")
    ]
    assert (items[0]["id"] == WEB_REQUEST_ITEM_ID) is old
    assert items[0]["meta"]["web_request" if old else "site_request"] is True
    assert WEB_REQUEST_ITEM_ID == MAIL_ITEM_BASE  # never a real message nor a letter
    # «show earlier» from the oldest item brings nothing again
    assert conversation(client, headers, lead_id, before_id=items[0]["id"]) == []

    # a repeat request is a real message: the first request stays above it, once
    post_web(client, live_settings, text="Уточняю количество")
    assert [m["text"] for m in conversation(client, headers, lead_id)] == [
        "Нужны крепежные изделия",
        "Уточняю количество",
    ]
    # a full page holds only newer messages, the request comes with the earlier one
    newest = conversation(client, headers, lead_id, limit=1)
    assert [m["text"] for m in newest] == ["Уточняю количество"]
    earlier = conversation(client, headers, lead_id, limit=1, before_id=newest[0]["id"])
    assert [m["text"] for m in earlier] == ["Нужны крепежные изделия"]


async def add_message(
    sessions: async_sessionmaker[AsyncSession], lead_id: int, text: str, channel: str, **meta: Any
) -> None:
    async with sessions() as session, session.begin():
        chat = 42 + lead_id if channel == "telegram" else None
        talk = Conversation(lead_id=lead_id, channel=channel, tg_chat_id=chat)
        session.add(talk)
        await session.flush()
        session.add(
            Message(
                conversation_id=talk.id,
                role="lead",
                text=text,
                meta={"channel": channel, **meta},
            )
        )


@pytest.mark.parametrize("again", ["Нужны трубы, 40 т, срочно", "Нужны трубы"])
async def test_a_repeat_that_starts_the_same_way_keeps_both_requests(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    again: str,
) -> None:
    _, headers = await headers_of(sessions, client)
    lead_id = post_web(client, live_settings, text="Нужны трубы")
    post_web(client, live_settings, text=again)

    items = conversation(client, headers, lead_id)
    assert [m["text"] for m in items] == ["Нужны трубы", again]
    assert at(items[0]["created_at"]) < at(items[1]["created_at"])


async def keep_only_the_summary(sessions: async_sessionmaker[AsyncSession], lead_id: int) -> None:
    """A lead of the site form created before the request was written as a message."""
    async with sessions() as session, session.begin():
        await session.execute(delete(Conversation).where(Conversation.lead_id == lead_id))


async def test_the_site_request_outlives_the_clients_first_telegram_message(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    _, headers = await headers_of(sessions, client)
    lead_id = post_web(client, live_settings, text="Нужны трубы")
    asked = at(conversation(client, headers, lead_id)[0]["created_at"])
    # a manager took it, the client opened the bot by the link and wrote; the qualifier ran
    await add_message(sessions, lead_id, "Здравствуйте", "telegram")
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.need_summary = "Клиенту нужны трубы"
        session.add(QualifierRun(lead_id=lead_id, score_before=0, score_after=0))

    items = conversation(client, headers, lead_id)

    assert [m["text"] for m in items] == ["Нужны трубы", "Здравствуйте"]
    assert at(items[0]["created_at"]) == asked
    assert items[0]["channel"] == "web"


async def test_an_old_lead_draws_the_request_until_the_summary_is_rewritten(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    _, headers = await headers_of(sessions, client)
    lead_id = post_web(client, live_settings, text="Нужны трубы")
    await keep_only_the_summary(sessions, lead_id)
    async with sessions() as session, session.begin():
        session.add(QualifierRun(lead_id=lead_id, score_before=0, score_after=0, error="timeout"))
    (item,) = conversation(client, headers, lead_id)
    assert (item["id"], item["text"]) == (WEB_REQUEST_ITEM_ID, "Нужны трубы")

    async with sessions() as session, session.begin():
        session.add(QualifierRun(lead_id=lead_id, score_before=0, score_after=0))
    assert conversation(client, headers, lead_id) == []  # no original is left to show


async def test_nothing_is_drawn_when_there_is_no_site_request_to_add(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    _, headers = await headers_of(sessions, client)
    talk = await add_lead(sessions, source="telegram", need_summary="Сводка бота")
    await add_message(sessions, talk, "Здравствуйте", "telegram")
    portal = await add_lead(sessions, source="cabinet", need_summary="Из кабинета")
    manual = await add_lead(sessions, source="phone", need_summary="Записано по звонку")
    # a lead that came to the bot by the site link has no summary; a repeat of the form fills it
    linked = await add_lead(sessions, source="web", need_summary="Повтор формы")
    await add_message(sessions, linked, "Повтор формы", "web")
    # the request saved for the bot already is a message of the conversation
    saved = post_web(client, live_settings, text="Текст запроса")
    await add_message(sessions, saved, "Текст запроса", "web", saved_request=True)

    assert [m["text"] for m in conversation(client, headers, talk)] == ["Здравствуйте"]
    assert conversation(client, headers, portal) == []
    assert conversation(client, headers, manual) == []
    assert [m["text"] for m in conversation(client, headers, linked)] == ["Повтор формы"]
    assert [m["text"] for m in conversation(client, headers, saved)] == ["Текст запроса"]
