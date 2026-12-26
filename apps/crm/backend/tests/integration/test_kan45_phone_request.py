"""КАН-4/КАН-5: «Запросить номер» и ссылка на бота для существующего лида.

Просьба идёт каналом, который выбрал клиент, не блокирует лид и не повторяется чаще раза в час;
ссылка на бота — подписанная, выдаётся сотруднику с правом работы, в журнал пишется без ссылки.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.start_link import link_key, verify_lead_link
from app.main import create_app
from app.models.auth import AuditLog
from app.models.email import EmailLog
from app.models.leads import Conversation, Lead, TelegramIdentity
from app.security.secrets_store import SecretCipher
from app.services.client_notices import ClientNoticeService
from app.services.mail import MailService
from app.services.phone_request import PhoneRequestService
from tests.integration.crm_helpers import login, make_user
from tests.integration.test_ch1_reply_channel import SECRETS_KEY, FakeTransport, connect_smtp
from tests.integration.test_lead_intake import web_body

pytestmark = pytest.mark.integration

BOT = "railtech_test_bot"


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str, Any]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> Any:
        self.sent.append((chat_id, text, kwargs.get("reply_markup")))
        return SimpleNamespace(message_id=77)


@pytest.fixture
def bot() -> FakeBot:
    return FakeBot()


@pytest.fixture
def client(live_settings: Settings, bot: FakeBot) -> Iterator[TestClient]:
    settings = live_settings.model_copy(update={"secrets_key": SecretStr(SECRETS_KEY)})
    with TestClient(create_app(settings)) as test_client:
        container = test_client.app.state.container  # type: ignore[attr-defined]

        async def enqueue(email_log_id: int) -> int:
            return email_log_id

        mail = MailService(
            container.session_factory,
            container.secrets_store,
            SecretCipher(SECRETS_KEY),
            settings,
            container.settings_service,
            FakeTransport(),
            enqueue,
        )
        container.__dict__["mail_service"] = mail

        async def provider() -> Any:
            return bot

        async def username() -> str:
            return BOT

        notices = ClientNoticeService(
            container.session_factory,
            container.settings_service,
            mail,
            provider,
            username,
            link_key(settings.jwt_secret.get_secret_value().encode("utf-8")),
            settings,
        )
        container.__dict__["client_notice_service"] = notices
        container.__dict__["phone_request_service"] = PhoneRequestService(
            container.session_factory,
            container.settings_service,
            mail,
            notices,
            provider,
            False,
        )
        container.telegram_bot = provider  # the card asks the container what the button can send
        yield test_client


async def web_lead(
    sessions: async_sessionmaker[AsyncSession],
    client: TestClient,
    live_settings: Settings,
    name: str,
    **patch: Any,
) -> tuple[int, dict[str, str]]:
    body = web_body(live_settings, phone=None, **patch)
    response = client.post("/api/v1/leads/web", json=body)
    assert response.status_code == 202, response.text
    manager, password = await make_user(sessions, f"{name}@railtech.uz", ["manager"])
    return int(response.json()["lead_id"]), login(client, manager.email, password)


async def mails(sessions: async_sessionmaker[AsyncSession]) -> list[EmailLog]:
    async with sessions() as session:
        rows = await session.scalars(select(EmailLog).where(EmailLog.template == "phone_request"))
        return list(rows.all())


async def audit(sessions: async_sessionmaker[AsyncSession], action: str) -> list[AuditLog]:
    async with sessions() as session:
        rows = await session.scalars(select(AuditLog).where(AuditLog.action == action))
        return list(rows.all())


async def test_email_lead_gets_one_letter_and_a_repeat_within_the_hour_sends_no_second(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-mail", reply_to="email")

    first = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)
    again = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)

    assert first.json() == {"sent": True, "channel": "email", "reason": None}
    assert again.json() == {"sent": False, "channel": None, "reason": "recent"}
    letters = await mails(sessions)
    assert [m.to_email for m in letters] == ["a@rail.uz"]
    assert len(await audit(sessions, "lead.phone_request")) == 1
    card = client.get(f"/api/v1/leads/{lead_id}", headers=me).json()
    assert card["reply_to"] == "email"
    assert card["phone_requested_at"] is not None


async def test_telegram_lead_gets_the_bot_message_with_the_share_button(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    bot: FakeBot,
) -> None:
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-tg", reply_to="telegram")
    async with sessions.begin() as session:
        session.add(TelegramIdentity(tg_user_id=555, lead_id=lead_id, tg_first_name="A"))
        session.add(Conversation(lead_id=lead_id, tg_chat_id=555))

    sent = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)

    assert sent.json()["channel"] == "telegram", sent.text
    assert [(chat, markup is not None) for chat, _, markup in bot.sent] == [(555, True)]
    assert await mails(sessions) == []


async def test_phone_known_sends_nothing(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-known")
    async with sessions.begin() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.phone_e164 = "+998901234567"

    result = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)

    assert result.json() == {"sent": False, "channel": None, "reason": "phone_known"}
    assert await mails(sessions) == []


async def test_no_channel_is_a_refusal_with_the_reason(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-none")
    async with sessions.begin() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.email = None

    result = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)

    assert result.status_code == 409, result.text
    assert result.json()["details"]["reason"] == "no_reply_channel"


async def test_take_sends_no_phone_request_by_any_channel(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    bot: FakeBot,
) -> None:
    """OUT-TIMER-1: the request goes only by the employee's button, never as a side effect."""
    await connect_smtp(sessions, client)
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-take", reply_to="email")
    chat, me2 = await web_lead(
        sessions, client, live_settings, "kan4-take2", reply_to="telegram", email="b@rail.uz"
    )
    async with sessions.begin() as session:
        session.add(TelegramIdentity(tg_user_id=557, lead_id=chat, tg_first_name="A"))
        session.add(Conversation(lead_id=chat, tg_chat_id=557))
    card = client.get(f"/api/v1/leads/{chat}", headers=me2).json()["my_access"]
    assert card["request_phone_notice"], "the button shows what the client will get"

    assert client.post(f"/api/v1/leads/{lead_id}/actions/take", headers=me).status_code == 200
    assert client.post(f"/api/v1/leads/{chat}/actions/take", headers=me2).status_code == 200
    await asyncio.sleep(0.5)

    assert await mails(sessions) == []
    assert bot.sent == []
    assert await audit(sessions, "lead.phone_request") == []

    client.post(f"/api/v1/leads/{chat}/actions/request_phone", headers=me2)
    assert [text for _, text, _ in bot.sent] == [card["request_phone_notice"]]
    after = client.get(f"/api/v1/leads/{chat}", headers=me2).json()["my_access"]
    assert after["request_phone_notice"] is None, "asked just now: the button sends nothing"


async def test_bot_link_is_signed_for_that_lead_and_the_journal_has_no_link(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await web_lead(sessions, client, live_settings, "kan5-link")

    response = client.post(f"/api/v1/leads/{lead_id}/bot_link", headers=me)

    url = response.json()["url"]
    assert url.startswith(f"https://t.me/{BOT}?start=lead_")
    key = link_key(live_settings.jwt_secret.get_secret_value().encode("utf-8"))
    assert verify_lead_link(key, url.split("?start=")[1], datetime.now(UTC)) == lead_id
    rows = await audit(sessions, "lead.bot_link")
    assert len(rows) == 1
    assert url not in str(rows[0].after) + str(rows[0].before)


async def test_bot_link_needs_a_signed_in_employee_and_an_existing_lead(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    lead_id, me = await web_lead(sessions, client, live_settings, "kan5-auth")

    assert client.post(f"/api/v1/leads/{lead_id}/bot_link").status_code == 401
    assert client.post("/api/v1/leads/999999/bot_link", headers=me).status_code == 404


async def no_consent_lead(
    sessions: async_sessionmaker[AsyncSession], lead_id: int, *, telegram: bool
) -> None:
    """Лид без согласия: источник не «web», `consent_given_at` пуст, адрес почты есть."""
    async with sessions.begin() as session:
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        lead.source = "referral"
        lead.consent_given_at = None
        if telegram:
            session.add(TelegramIdentity(tg_user_id=556, lead_id=lead_id, tg_first_name="A"))
            session.add(Conversation(lead_id=lead_id, tg_chat_id=556))


async def test_lead_without_email_consent_gets_no_letter_and_409(
    client: TestClient, sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-noconsent")
    await no_consent_lead(sessions, lead_id, telegram=False)
    card = client.get(f"/api/v1/leads/{lead_id}", headers=me).json()
    assert (card["reply_via"], card["reply_blocked"]) == (None, "no_email_consent")

    result = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)

    assert result.status_code == 409, result.text
    assert result.json()["details"]["reason"] == "no_reply_channel"
    assert await mails(sessions) == []
    assert await audit(sessions, "lead.phone_request") == []


async def test_telegram_lead_without_consent_gets_neither_bot_message_nor_letter(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    live_settings: Settings,
    bot: FakeBot,
) -> None:
    await connect_smtp(sessions, client)
    lead_id, me = await web_lead(sessions, client, live_settings, "kan4-tgnoc")
    await no_consent_lead(sessions, lead_id, telegram=True)
    card = client.get(f"/api/v1/leads/{lead_id}", headers=me).json()
    assert (card["reply_via"], card["reply_blocked"]) == (None, "no_consent")

    result = client.post(f"/api/v1/leads/{lead_id}/actions/request_phone", headers=me)

    assert result.status_code == 409, result.text
    assert result.json()["details"]["reason"] == "no_reply_channel"
    assert await mails(sessions) == []
    assert bot.sent == []
