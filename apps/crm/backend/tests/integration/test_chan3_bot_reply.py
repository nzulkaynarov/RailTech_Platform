"""CHAN-3 (LIST 94): бот отвечает по заявке сразу, номер просит при передаче, защита от перехвата.

Вход — настоящий обработчик `/start` с подменой Telegram (фейковый `Bot`), диалог — записанные
ответы модели; Postgres одноразовый.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from aiogram.filters import CommandObject
from aiogram.types import Message
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import on_start
from app.config import Settings
from app.domain.phone_asks import COUNTER_KEY
from app.domain.start_link import LEAD_LINK_TTL, issue_lead_link
from app.models.auth import AuditLog
from app.models.clients import Client, ClientContact
from app.models.email import EmailLog
from app.models.leads import Lead, TelegramIdentity
from app.models.leads import Message as StoredMessage
from app.models.qualification import Escalation
from app.repositories import lead_contacts
from app.repositories import leads as repo
from app.services.client_bot import PHONE_ASKED, ClientBotService
from app.services.settings import SettingsService
from app.services.start_links import StartLinkService
from tests.integration.test_ch1_reply_channel import connect_smtp
from tests.integration.test_conversation import KEY, USER, Stack, msg, stack, web_request
from tests.integration.test_kan45_phone_request import bot, client, mails, web_lead
from tests.unit.agents.fakes import reply

pytestmark = pytest.mark.integration
__all__ = ["bot", "client", "stack"]  # фикстуры соседних файлов

OTHER = 7002
ANSWER = "Тариф Старт включает одну кассу и облачный учёт."
PHONE = "+998901112233"
OTHER_PHONE = "+998907776655"


class RecordingBot:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    async def send_message(self, chat_id: int, text: str, reply_markup: Any = None) -> None:
        self.sent.append((text, reply_markup))

    @property
    def texts(self) -> list[str]:
        return [text for text, _ in self.sent]


def start_message(user: int) -> Message:
    return Message.model_validate(
        {
            "message_id": 1,
            "date": datetime(2026, 12, 15, tzinfo=UTC),
            "chat": {"id": user, "type": "private"},
            "from": {"id": user, "is_bot": False, "first_name": "Азиз", "language_code": "ru"},
            "text": "/start",
        }
    )


def bot_service(sessions: async_sessionmaker[AsyncSession]) -> ClientBotService:
    return ClientBotService(sessions, SettingsService(sessions, ttl_s=0))


async def enter(stack: Stack, args: str, user: int = USER) -> RecordingBot:
    """`/start <args>` настоящим обработчиком; ответы бота собирает фейковый Telegram."""
    fake = RecordingBot()
    await on_start(
        start_message(user),
        fake,
        stack.service,
        SettingsService(stack.sessions, ttl_s=0),
        CommandObject(prefix="/", command="start", args=args),
        StartLinkService(stack.sessions, KEY),
    )
    return fake


async def consented_request(stack: Stack, **fields: object) -> int:
    """Заявка с сайта у человека, чьё согласие бота уже действует (текущая версия текста)."""
    web_id = await web_request(stack, **fields)
    version = (await SettingsService(stack.sessions, ttl_s=0).get()).texts.consent_version
    async with stack.sessions() as session, session.begin():
        lead = await session.get(Lead, web_id)
        assert lead is not None
        lead.consent_version = version
    return web_id


def link_of(lead_id: int, *, age: timedelta = timedelta(0)) -> str:
    return issue_lead_link(KEY, lead_id, datetime.now(UTC) - age)


async def identity_lead(sessions: async_sessionmaker[AsyncSession], user: int = USER) -> int | None:
    async with sessions() as session:
        identity = await repo.get_identity(session, user)
        return identity.lead_id if identity else None


async def count(sessions: async_sessionmaker[AsyncSession], table: Any) -> int:
    async with sessions() as session:
        return int(await session.scalar(select(func.count()).select_from(table)) or 0)


async def audit_actions(sessions: async_sessionmaker[AsyncSession]) -> list[str]:
    async with sessions() as session:
        return list((await session.scalars(select(AuditLog.action).order_by(AuditLog.id))).all())


# ── вход по действительной ссылке ──────────────────────────────────────────────────────────────


async def test_valid_link_binds_the_chat_answers_at_once_and_shows_no_gate(stack: Stack) -> None:
    """Realistic path: the web request has only the form's consent, one press answers it."""
    web_id = await web_request(stack, reply_to="telegram")

    fake = await enter(stack, link_of(web_id))

    assert await identity_lead(stack.sessions) == web_id
    assert len(fake.sent) == 2, fake.texts
    assert "Заявка получена" in fake.texts[0]
    assert "персональных данных" in fake.texts[1], "the full consent text, not a reminder"
    assert fake.sent[0][1] is None
    assert fake.sent[1][1] is not None  # the single consent button; no phone button, no picker
    assert stack.model.requests == []
    stack.model.responses.append(reply(ANSWER))
    out = await stack.service.accept_consent(USER)
    assert ANSWER in out[-1].text
    status = await bot_service(stack.sessions).status(USER)
    assert not status.ask_phone, "the phone is asked at the handoff, not at the entry"
    assert await count(stack.sessions, Lead) == 1
    async with stack.sessions() as session:
        logged = (await session.scalars(select(StoredMessage.text))).all()
    assert any("Заявка получена" in text for text in logged), "the manager sees the first reply"
    assert any("персональных данных" in text for text in logged)


async def test_consented_chat_gets_the_answer_without_any_button(stack: Stack) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    stack.model.responses.append(reply(ANSWER))

    fake = await enter(stack, link_of(web_id))

    assert len(fake.sent) == 2
    assert ANSWER in fake.texts[1]
    assert all(markup is None for _, markup in fake.sent)


async def test_two_chats_entering_the_same_link_at_once_only_one_gets_the_request(
    stack: Stack,
) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    stack.model.responses.extend([reply(ANSWER), reply(ANSWER)])
    link = link_of(web_id)

    first, second = await asyncio.gather(enter(stack, link, USER), enter(stack, link, OTHER))

    async with stack.sessions() as session:
        bound = (
            await session.scalars(
                select(TelegramIdentity.tg_user_id).where(TelegramIdentity.lead_id == web_id)
            )
        ).all()
    assert len(bound) == 1, f"the one-time link bound {bound}"
    loser = second if bound == [USER] else first
    assert "использована" in " ".join(loser.texts)
    assert ANSWER not in " ".join(loser.texts)


async def test_handoff_is_not_held_beyond_the_automatic_limit(stack: Stack) -> None:
    """Three requests for a manager from a Telegram lead without a number: two asks, then the
    manager is called without waiting."""
    await stack.service.start(msg("/start", language_code="ru"))
    await stack.service.accept_consent(USER)
    bot = bot_service(stack.sessions)
    held = []
    for _ in range(3):
        held.append(await bot.hold_handoff_for_phone(USER))
        await bot.take_pending_handoff(USER)  # «Не сейчас»
    assert [h is not None for h in held] == [True, True, False]


@pytest.mark.parametrize("reply_to", ["telegram", None])
async def test_a_request_the_manager_already_took_does_not_ask_the_phone_at_entry(
    stack: Stack, reply_to: str | None
) -> None:
    """Owner mode `human` is the old reason of the entry gate: the signed link never opens it."""
    web_id = await consented_request(stack, owner_mode="human", reply_to=reply_to)

    fake = await enter(stack, link_of(web_id))

    assert len(fake.sent) == 1
    assert all(markup is None for _, markup in fake.sent)
    assert not (await bot_service(stack.sessions).status(USER)).ask_phone


async def test_the_same_chat_coming_again_gets_the_chat_without_questions(stack: Stack) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(web_id))
    before = len(stack.model.requests)

    again = await enter(stack, link_of(web_id))

    assert len(again.sent) == 1
    assert "Заявка получена" in again.texts[0]
    assert all(markup is None for _, markup in again.sent)
    assert len(stack.model.requests) == before, "the saved request is answered once"
    assert await identity_lead(stack.sessions) == web_id


async def test_a_used_link_from_another_chat_is_refused_without_the_request_data(
    stack: Stack,
) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(web_id))

    stranger = await enter(stack, link_of(web_id), user=OTHER)

    assert await identity_lead(stack.sessions, OTHER) != web_id
    shown = " ".join(stranger.texts)
    assert "использована" in shown
    assert ANSWER not in shown
    assert "Тариф" not in shown
    assert "RT-POS" not in shown
    assert await identity_lead(stack.sessions) == web_id, "the owner of the link keeps the request"


@pytest.mark.parametrize("age", [LEAD_LINK_TTL + timedelta(hours=1), LEAD_LINK_TTL * 3])
async def test_expired_link_is_the_ordinary_entry(stack: Stack, age: timedelta) -> None:
    web_id = await consented_request(stack, reply_to="telegram")

    fake = await enter(stack, link_of(web_id, age=age))

    assert await identity_lead(stack.sessions) != web_id
    assert len(fake.sent) == 2, fake.texts  # the ordinary welcome (language picker) + the notice
    assert fake.sent[0][1] is not None, "the ordinary entry offers the language buttons"
    assert "использована" in fake.texts[1]
    assert stack.model.requests == []


async def test_forged_link_is_the_ordinary_entry(stack: Stack) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    forged = issue_lead_link(b"another-key-another-key-another-key", web_id, datetime.now(UTC))

    fake = await enter(stack, forged)

    assert await identity_lead(stack.sessions) != web_id
    assert "использована" in fake.texts[-1]


# ── номер при передаче ─────────────────────────────────────────────────────────────────────────


async def handoff(stack: Stack) -> None:
    await stack.service.handle_message(msg("Позовите менеджера", human_requested=True))


async def test_handoff_asks_the_phone_once_and_a_refusal_blocks_nothing(stack: Stack) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(web_id))
    bot = bot_service(stack.sessions)

    assert await bot.hold_handoff_for_phone(USER) is None, "no waiting for the number"
    await handoff(stack)

    async with stack.sessions() as session:
        escalations = (await session.scalars(select(Escalation))).all()
    assert len(escalations) == 1, "the handoff took place without the number"
    status = await bot.status(USER)
    assert status.ask_phone, "one request with the two buttons right after the handoff"
    await bot.mark_phone_asked(USER)  # what the status middleware does before sending it
    # «Не сейчас» changes nothing: the handoff stands and nobody asks again by itself
    assert not (await bot.status(USER)).ask_phone
    assert await bot.take_pending_handoff(USER) is False
    async with stack.sessions() as session:
        assert len((await session.scalars(select(Escalation))).all()) == 1
        lead = await session.get(Lead, web_id)
        assert lead is not None
        assert lead.qualification[COUNTER_KEY] == 1
        assert PHONE_ASKED in lead.qualification


async def test_shared_number_is_saved_as_telegram_confirmed_and_goes_to_the_history(
    stack: Stack,
) -> None:
    web_id = await consented_request(stack, reply_to="telegram")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(web_id))
    await handoff(stack)

    await bot_service(stack.sessions).save_phone(USER, PHONE)

    async with stack.sessions() as session:
        identity = await repo.get_identity(session, USER)
        assert identity is not None
        assert identity.phone_e164 == PHONE
        row = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "lead.phone_shared"))
        ).one()
    assert (row.entity_id, row.after) == (str(web_id), {"source": "telegram", "merged": False})
    assert PHONE not in str(row.after), "the number itself is not copied into the journal"


# ── защита от перехвата ────────────────────────────────────────────────────────────────────────


async def existing_lead(stack: Stack, *, email: str, phone: str | None, stage: str = "lost") -> int:
    async with stack.sessions() as session, session.begin():
        lead = Lead(
            display_name="Прежний", language="ru", source="web", email=email, phone_e164=phone
        )
        lead.stage = stage
        session.add(lead)
        await session.flush()
        return lead.id


async def request_with_email(stack: Stack, email: str) -> int:
    web_id = await consented_request(stack, reply_to="telegram")
    async with stack.sessions() as session, session.begin():
        lead = await session.get(Lead, web_id)
        assert lead is not None
        lead.email = email
    return web_id


async def duplicates_of(stack: Stack, lead_id: int, email: str) -> list[tuple[str, int]]:
    async with stack.sessions() as session:
        found = await lead_contacts.duplicates(session, lead_id, None, email)
    return [(item.kind, item.id) for item in found]


async def test_foreign_mail_and_own_number_does_not_bind_the_chat_to_the_record(
    stack: Stack,
) -> None:
    """Attempt to take over: the form carries somebody's e-mail, the chat shares its own number."""
    victim = await existing_lead(stack, email="victim@rail.test", phone=PHONE)
    request = await request_with_email(stack, "victim@rail.test")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(request))

    await bot_service(stack.sessions).save_phone(USER, OTHER_PHONE)

    assert await identity_lead(stack.sessions) == request, "stays a separate lead"
    assert await count(stack.sessions, Lead) == 2
    assert ("lead", victim) in await duplicates_of(stack, request, "victim@rail.test")


async def test_the_chat_binds_to_the_record_only_by_the_equal_number(stack: Stack) -> None:
    record = await existing_lead(stack, email="same@rail.test", phone=PHONE)
    request = await request_with_email(stack, "same@rail.test")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(request))

    await bot_service(stack.sessions).save_phone(USER, PHONE)

    assert await count(stack.sessions, Lead) == 1, "one card"
    survivor = await identity_lead(stack.sessions)
    assert survivor in (record, request)


async def test_no_number_shared_keeps_the_new_lead_and_shows_the_match(stack: Stack) -> None:
    victim = await existing_lead(stack, email="nonum@rail.test", phone=PHONE)
    request = await request_with_email(stack, "nonum@rail.test")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(request))

    assert await identity_lead(stack.sessions) == request
    assert await count(stack.sessions, Lead) == 2
    assert ("lead", victim) in await duplicates_of(stack, request, "nonum@rail.test")


async def test_a_client_with_the_same_mail_is_shown_but_never_bound_by_a_foreign_number(
    stack: Stack,
) -> None:
    async with stack.sessions() as session, session.begin():
        client = Client(name="ООО Пример")
        session.add(client)
        await session.flush()
        session.add(
            ClientContact(
                client_id=client.id, full_name="Контакт", email="boss@rail.test", phone_e164=PHONE
            )
        )
        client_id = client.id
    request = await request_with_email(stack, "boss@rail.test")
    stack.model.responses.append(reply(ANSWER))
    await enter(stack, link_of(request))

    await bot_service(stack.sessions).save_phone(USER, OTHER_PHONE)

    async with stack.sessions() as session:
        identity = await repo.get_identity(session, USER)
        assert identity is not None
        assert identity.client_id is None, "the chat did not become the client's chat"
    assert ("client", client_id) in await duplicates_of(stack, request, "boss@rail.test")


# ── лимит автоматических просьб ────────────────────────────────────────────────────────────────


async def set_counter(sessions: async_sessionmaker[AsyncSession], lead_id: int, value: int) -> None:
    async with sessions.begin() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.qualification = {**(lead.qualification or {}), COUNTER_KEY: value}


async def test_take_asks_automatically_only_while_the_limit_allows_and_the_button_always_does(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
) -> None:
    await connect_smtp(sessions, client)
    spent, me = await web_lead(sessions, client, live_settings, "chan3-spent", reply_to="email")
    fresh, me2 = await web_lead(
        sessions, client, live_settings, "chan3-fresh", reply_to="email", email="b@rail.uz"
    )
    await set_counter(sessions, spent, 2)  # handoff + take already asked
    await set_counter(sessions, fresh, 1)  # only the handoff asked

    assert client.post(f"/api/v1/leads/{spent}/actions/take", headers=me).status_code == 200
    assert client.post(f"/api/v1/leads/{fresh}/actions/take", headers=me2).status_code == 200
    for _ in range(50):
        if await mails(sessions):
            break
        await asyncio.sleep(0.1)
    await asyncio.sleep(0.3)

    assert [m.to_email for m in await mails(sessions)] == ["b@rail.uz"], "only the fresh one"
    async with sessions() as session:
        counters = {
            lead_id: (await session.get(Lead, lead_id)).qualification[COUNTER_KEY]  # type: ignore[union-attr]
            for lead_id in (spent, fresh)
        }
    assert counters == {spent: 2, fresh: 2}
    # the manager's button is not limited by the automatic counter
    forced = client.post(f"/api/v1/leads/{spent}/actions/request_phone", headers=me)
    assert forced.json()["sent"] is True
    assert len(await mails(sessions)) == 2
    _ = EmailLog
