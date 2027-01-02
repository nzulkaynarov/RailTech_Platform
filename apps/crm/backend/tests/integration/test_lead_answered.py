"""LEADS-WAIT-1: what counts as an answer to the client - one rule for «Ждут ответа», the counter
of the menu and the column «Ждёт»."""

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.bounce import Bounce
from app.domain.triggers import Priority, TriggerCode, TriggerHit
from app.models.email import EmailLog
from app.models.leads import Conversation, Lead, Message
from app.schemas.settings import AppSettings
from app.security.principal import Principal
from app.services import bounces, escalation
from app.services.conversation import ConversationService, Incoming
from app.services.lead_messenger import LeadMessenger
from app.services.settings import SettingsService
from tests.integration.crm_helpers import FakeSender, login, make_user
from tests.integration.test_client_requests import _body as request_body
from tests.integration.test_client_requests import _lead as request_lead
from tests.integration.test_client_requests import _service as request_service
from tests.integration.test_lead_waiting import add_lead, ago, at, headers_of, post_web, rows
from tests.integration.test_send_true1 import (
    FakeTransport,
    client,
    letter_id,
    mail_of,
    refused,
    replied_lead,
    transport,
)

pytestmark = pytest.mark.integration

__all__ = ["client", "transport"]  # fixtures of the mail flow


async def talk(
    sessions: async_sessionmaker[AsyncSession],
    lead_id: int,
    *lines: tuple[str, datetime, dict[str, Any]],
) -> None:
    """Messages `(role, time, meta)` in the lead's Telegram chat."""
    async with sessions() as session, session.begin():
        chat = await session.scalar(select(Conversation).where(Conversation.lead_id == lead_id))
        if chat is None:
            chat = Conversation(lead_id=lead_id, tg_chat_id=1000 + lead_id)
            session.add(chat)
            await session.flush()
        for role, when, meta in lines:
            session.add(
                Message(conversation_id=chat.id, role=role, text=role, meta=meta, created_at=when)
            )


def waiting(http: TestClient, headers: dict[str, str]) -> dict[int, datetime]:
    """The «Ждут ответа» view as `{lead: since}`; the menu number is the number of its rows."""
    found = rows(http, headers, "waiting")
    counts = http.get("/api/v1/leads/view-counts", headers=headers)
    assert counts.status_code == 200, counts.text
    assert counts.json()["waiting"] == len(found)
    return {lead_id: at(row["waiting_since"]) for lead_id, row in found.items()}


def use_sender(http: TestClient, sessions: async_sessionmaker[AsyncSession], sender: Any) -> None:
    container = http.app.state.container  # type: ignore[attr-defined]
    container.__dict__["lead_messenger"] = LeadMessenger(sessions, sender)
    container.__dict__.pop("lead_service", None)


class DeadSender(FakeSender):
    async def send_message(self, chat_id: int, text: str, **_: Any) -> Any:
        raise RuntimeError("telegram is down")


async def asking_lead(sessions: async_sessionmaker[AsyncSession], **fields: Any) -> int:
    lead_id = await add_lead(sessions, last_lead_msg_at=ago(hours=2), **fields)
    await talk(sessions, lead_id, ("lead", ago(hours=2), {}))
    return lead_id


@pytest.mark.parametrize(("sender", "answers"), [(FakeSender(), True), (DeadSender(), False)])
async def test_a_telegram_reply_answers_only_when_it_is_delivered(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    sender: FakeSender,
    answers: bool,
) -> None:
    me, headers = await headers_of(sessions, client)
    use_sender(client, sessions, sender)
    lead_id = await asking_lead(sessions, assigned_user_id=me, consent_given_at=ago(days=1))
    assert lead_id in waiting(client, headers)

    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Добрый день"}, headers=headers
    )

    assert (sent.status_code == 200) is answers, sent.text
    assert waiting(client, headers).get(lead_id) == (None if answers else ago(hours=2))


async def test_a_reply_refused_before_sending_is_not_an_answer(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, headers = await headers_of(sessions, client)
    lead_id = await add_lead(
        sessions, assigned_user_id=me, phone_e164="+998900000001", last_lead_msg_at=ago(hours=2)
    )

    sent = client.post(
        f"/api/v1/leads/{lead_id}/messages", json={"text": "Добрый день"}, headers=headers
    )

    assert sent.status_code == 409, sent.text
    assert waiting(client, headers)[lead_id] == ago(hours=2)


async def test_a_letter_that_did_not_go_out_returns_the_lead_to_waiting_with_its_old_time(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    # `replied_lead`: a site request, taken, answered by e-mail - the letter is only queued
    lead_id, _, me, _ = await replied_lead(sessions, client, live_settings)
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        asked = lead.created_at
    assert lead_id not in waiting(client, me)

    transport.error = refused()
    queued = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(queued)

    assert waiting(client, me)[lead_id] == asked

    # «Отправить ещё раз»: on its way again, then refused again
    mail = mail_of(client)
    again = await mail.resend(queued, None)
    assert lead_id not in waiting(client, me)
    await mail.deliver(again.id)
    assert waiting(client, me)[lead_id] == asked


async def test_while_the_bot_leads_its_reply_answers(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, headers = await headers_of(sessions, client)
    lead_id = await add_lead(
        sessions,
        owner_mode="bot",
        assigned_user_id=me,
        last_lead_msg_at=ago(hours=2),
        last_bot_msg_at=ago(hours=1),
    )
    assert lead_id not in waiting(client, headers)


@pytest.mark.parametrize("owner_mode", ["paused", "human"])
async def test_what_the_bot_answered_before_the_hand_over_stays_answered(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], owner_mode: str
) -> None:
    me, headers = await headers_of(sessions, client)
    handed = ago(minutes=10)
    lead_id = await add_lead(
        sessions,
        owner_mode=owner_mode,
        assigned_user_id=me if owner_mode == "human" else None,
        last_lead_msg_at=handed,
        handoff_notice_sent_at=handed,
    )
    await talk(
        sessions,
        lead_id,
        ("lead", ago(days=7), {}),
        ("bot", ago(days=7, minutes=-1), {"action": "answer"}),
        ("lead", ago(days=6), {}),
        ("bot", ago(days=6, minutes=-1), {"action": "answer"}),
        ("lead", handed, {}),
        # the turn that hands over, then what is said while the client waits
        ("bot", handed, {"action": "handoff"}),
        ("bot", ago(minutes=5), {"notice": "waiting_for_manager"}),
        ("system", ago(minutes=4), {}),
    )
    note = client.post(
        f"/api/v1/leads/{lead_id}/actions/note", json={"text": "позвоню"}, headers=headers
    )
    assert note.status_code in (200, 201), note.text

    assert waiting(client, headers)[lead_id] == handed


async def test_the_bot_does_not_answer_a_site_request_for_the_manager(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    me, headers = await headers_of(sessions, client)
    lead_id = post_web(client, live_settings)
    asked = waiting(client, headers)[lead_id]
    await talk(sessions, lead_id, ("bot", datetime.now(asked.tzinfo), {"action": "answer"}))
    # the bot came to talk in Telegram while the manager's clock runs, then a manager took it
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.owner_mode, lead.assigned_user_id = "human", me
        lead.first_response_due_at = None

    assert waiting(client, headers)[lead_id] == asked


async def test_the_hand_over_moment_is_the_moment_of_the_turn_that_hands_over(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await add_lead(sessions, owner_mode="bot", stage="engaged")
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        hit = TriggerHit(TriggerCode.HUMAN_REQUESTED, Priority.HOT)
        await escalation.apply(session, lead, [hit], AppSettings(), ago(minutes=0))
        chat = Conversation(lead_id=lead_id, tg_chat_id=1000 + lead_id)
        session.add(chat)
        await session.flush()
        reply = Message(conversation_id=chat.id, role="bot", text="Передаю")
        session.add(reply)
        await session.flush()
        await session.refresh(reply)
        await session.refresh(lead)

        assert lead.handoff_notice_sent_at == reply.created_at


async def test_the_manager_who_took_a_bot_lead_sees_the_first_unanswered_after_the_bot(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    # taken without a hand-over by the bot: every reply of the bot was an answer
    me, headers = await headers_of(sessions, client)
    post_web(client, live_settings)  # another lead of the site form changes nothing here
    lead_id = await add_lead(sessions, assigned_user_id=me, last_lead_msg_at=ago(minutes=5))
    await talk(
        sessions,
        lead_id,
        ("lead", ago(days=7), {}),
        ("bot", ago(days=7, minutes=-1), {"action": "answer"}),
        ("lead", ago(hours=1), {}),
        ("lead", ago(minutes=5), {}),
    )

    assert waiting(client, headers)[lead_id] == ago(hours=1)
    user, password = await make_user(sessions, "answered-other@railtech.uz", ["manager"])
    assert waiting(client, login(client, user.email, password))[lead_id] == ago(hours=1)


async def test_a_reply_returned_by_a_delivery_report_returns_the_lead_to_waiting(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    transport: FakeTransport,
) -> None:
    lead_id, _, me, _ = await replied_lead(sessions, client, live_settings)
    async with sessions() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        asked = lead.created_at
    queued = await letter_id(sessions, "lead_reply")
    await mail_of(client).deliver(queued)
    assert lead_id not in waiting(client, me)  # the server took the letter

    async with sessions() as session, session.begin():
        letter = await session.get(EmailLog, queued)
        assert letter is not None
        report = Bounce(
            recipients=(letter.to_email,),
            severity="permanent",
            reason="mailbox_not_found",
            status="5.1.1",
            diagnostic="user unknown",
            original_message_id=letter.message_id,
            reply_ids=(),
        )
        await bounces.apply(session, report, "report-1@relay.test")

    assert waiting(client, me)[lead_id] == asked


async def test_a_web_lead_answered_by_bot_and_person_waits_from_the_first_unanswered_message(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    me, headers = await headers_of(sessions, client)
    use_sender(client, sessions, FakeSender())
    lead_id = post_web(client, live_settings)
    await talk(sessions, lead_id, ("bot", datetime.now(UTC), {"action": "answer"}))
    # a person answered: the moment of the reply is what the list counts from
    answered = datetime.now(UTC)
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.owner_mode, lead.assigned_user_id = "human", me
        lead.first_response_due_at, lead.last_human_msg_at = None, answered
    first, second = answered + timedelta(seconds=1), answered + timedelta(seconds=2)
    await talk(sessions, lead_id, ("lead", first, {}), ("lead", second, {}))
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.last_lead_msg_at = second

    assert waiting(client, headers)[lead_id] == first


async def test_a_lead_returned_to_the_bot_forgets_the_old_hand_over(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, headers = await headers_of(sessions, client)
    lead_id = await add_lead(
        sessions,
        assigned_user_id=me,
        last_lead_msg_at=ago(days=7),
        handoff_notice_sent_at=ago(days=7),
        consent_given_at=ago(days=8),
    )
    await talk(sessions, lead_id, ("lead", ago(days=7), {}))

    back = client.post(f"/api/v1/leads/{lead_id}/actions/return_to_bot", json={}, headers=headers)
    assert back.status_code == 200, back.text
    await talk(
        sessions,
        lead_id,
        ("bot", ago(days=6), {"action": "answer"}),
        ("lead", ago(minutes=5), {}),
    )
    # taken again without a new hand-over
    taken = client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=headers)
    assert taken.status_code == 200, taken.text

    assert waiting(client, headers)[lead_id] == ago(minutes=5)


@pytest.mark.parametrize("repeat", [False, True])
async def test_a_long_site_request_is_kept_whole(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    repeat: bool,
) -> None:
    text = "a" * 2990 + " the very end"
    if repeat:
        post_web(client, live_settings)
    lead_id = post_web(client, live_settings, text=text)
    async with sessions() as session:
        stored = await session.scalars(
            select(Message.text)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.lead_id == lead_id, Message.role == "lead")
        )
        assert text in stored.all()


async def handed_over_lead(sessions: async_sessionmaker[AsyncSession], owner: int) -> int:
    """A Telegram lead the bot handed over 7 days ago, waiting for a person since."""
    lead_id = await request_lead(sessions, stage="handoff", owner=owner)
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.handoff_notice_sent_at = lead.last_lead_msg_at = ago(days=7)
    await talk(sessions, lead_id, ("lead", ago(days=7), {}))
    return lead_id


async def test_a_request_created_from_the_lead_forgets_the_old_hand_over(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    me, headers = await headers_of(sessions, client)
    lead_id = await handed_over_lead(sessions, me)
    who = Principal(me, "Менеджер", ("manager",))
    await request_service(sessions).create_from_lead(who, lead_id, request_body())
    asked = ago(minutes=5)
    await talk(
        sessions,
        lead_id,
        ("bot", ago(days=6), {"action": "answer"}),
        ("lead", asked, {}),
    )
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.last_lead_msg_at = asked

    taken = client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=headers)
    assert taken.status_code == 200, taken.text

    assert waiting(client, headers)[lead_id] == asked


async def test_a_lost_lead_that_writes_again_forgets_the_old_hand_over(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    me, headers = await headers_of(sessions, client)
    lead_id = await handed_over_lead(sessions, me)
    taken = client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=headers)
    assert taken.status_code == 200, taken.text
    lost = client.post(
        f"/api/v1/leads/{lead_id}/actions/close_lost",
        json={"lost_reason": "PRICE", "reason": "дорого"},
        headers=headers,
    )
    assert lost.status_code == 200, lost.text
    await talk(sessions, lead_id, ("bot", ago(days=6), {"action": "answer"}))
    # the client writes again: the real path of an incoming message, which reopens the lead
    service = ConversationService(
        sessions,
        SettingsService(sessions, ttl_s=0),
        cast(Any, None),  # the agent's turn is not run here
        live_settings.agent_context_key_bytes,
    )
    await service._receive(
        Incoming(tg_user_id=88001, chat_id=1000 + lead_id, text="Ещё вопрос"),
        await SettingsService(sessions, ttl_s=0).get(),
    )
    async with sessions() as session:
        written = await session.scalar(
            select(Message.created_at).where(Message.text == "Ещё вопрос")
        )
    again = client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=headers)
    assert again.status_code == 200, again.text

    assert waiting(client, headers)[lead_id] == written
