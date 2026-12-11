"""TG-SIGNAL-FALLBACK: сигнал о запросе с сайта, не дошедший в Telegram, уходит письмом и в
колокольчик; любой отказ Telegram ставит сотруднику метку «не доходит» с причиной; состояние
для администратора и «Проверить ещё раз»."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
)
from aiogram.methods import SendMessage
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import ConflictError, Reason
from app.domain.platform_links import LinkBase
from app.main import create_app
from app.models.auth import User
from app.models.leads import Conversation, Lead, Message
from app.models.staff_tickets import StaffNotification
from app.services import mail_templates
from app.services.staff_notifier import StaffNotifier
from app.services.web_lead_fallback import WebLeadFallback
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration

LINKS = LinkBase(platform="https://platform.example.com", crm="https://crm.example.com")
METHOD = SendMessage(chat_id=1, text="x")
NOT_STARTED = TelegramBadRequest(METHOD, "Bad Request: chat not found")
BLOCKED = TelegramForbiddenError(METHOD, "Forbidden: bot was blocked by the user")
DEACTIVATED = TelegramForbiddenError(METHOD, "Forbidden: user is deactivated")
NETWORK = TelegramNetworkError(METHOD, "Request timeout error")


class Bot:
    """Фейковый бот: `errors[chat_id]` — что бросить вместо доставки."""

    def __init__(self, errors: dict[int, Exception] | None = None) -> None:
        self.errors = errors or {}
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str, **_: Any) -> Any:
        if chat_id in self.errors:
            raise self.errors[chat_id]
        self.sent.append((chat_id, text))
        return object()


class Mail:
    """Почта: рендерит настоящий шаблон (плейсхолдеры должны сойтись) и запоминает письмо."""

    def __init__(self, configured: bool = True) -> None:
        self.configured = configured
        self.sent: list[tuple[str, mail_templates.RenderedEmail]] = []

    async def ensure_configured(self) -> None:
        if not self.configured:
            raise ConflictError("no smtp", reason=Reason.SMTP_NOT_CONFIGURED)

    async def send(
        self, template: str, to: str, context: Any, *, lang: str | None = None, **_: Any
    ) -> None:
        self.sent.append((to, mail_templates.render(template, lang, **context)))


def notifier(
    sessions: async_sessionmaker[AsyncSession], bot: Bot | None, mail: Mail | None = None
) -> StaffNotifier:
    fallback = WebLeadFallback(sessions, mail) if mail is not None else None  # type: ignore[arg-type]
    return StaffNotifier(sessions, bot, fallback)


async def new_lead(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company: str | None = "ООО «Пример»",
    need: str | None = "Насосы центробежные, 4 шт.",
) -> int:
    async with sessions() as session, session.begin():
        lead = Lead(display_name="Алишер", language="ru", company_name=company, need_summary=need)
        session.add(lead)
        await session.flush()
        lead.created_at = datetime(2026, 12, 11, 9, 5, tzinfo=UTC)
        return lead.id


async def manager(
    sessions: async_sessionmaker[AsyncSession],
    name: str,
    tg: int | None,
    *,
    language: str = "ru",
    failed: bool = False,
) -> int:
    account, _ = await make_user(sessions, f"{name}@example.com", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.id == account.id)
            .values(
                tg_user_id=tg,
                language=language,
                tg_dm_failed_at=datetime.now(UTC) if failed else None,
                tg_dm_failed_reason="blocked" if failed else None,
            )
        )
    return account.id


async def bell_of(sessions: async_sessionmaker[AsyncSession], user_id: int) -> list[Any]:
    async with sessions() as session:
        return list(
            (
                await session.scalars(
                    select(StaffNotification).where(StaffNotification.user_id == user_id)
                )
            ).all()
        )


async def user_mark(
    sessions: async_sessionmaker[AsyncSession], user_id: int
) -> tuple[datetime | None, str | None]:
    async with sessions() as session:
        user = await session.get(User, user_id)
        assert user is not None
        return user.tg_dm_failed_at, user.tg_dm_failed_reason


# ── 1. Запасной путь ──────────────────────────────────────────────────────────────────────────


async def test_undelivered_signal_goes_by_mail_and_bell_exactly_once(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    delivered = await manager(sessions, "ok", 9001)
    not_linked = await manager(sessions, "nolink", None)
    refused = await manager(sessions, "refused", 9002)
    network = await manager(sessions, "network", 9003)
    bot = Bot({9002: NOT_STARTED, 9003: NETWORK})
    mail = Mail()
    service = notifier(sessions, bot, mail)

    assert await service.web_lead(lead_id, LINKS, 15) == 1
    assert [chat for chat, _ in bot.sent] == [9001]

    assert await bell_of(sessions, delivered) == []
    assert sorted(to for to, _ in mail.sent) == [
        "network@example.com",
        "nolink@example.com",
        "refused@example.com",
    ]
    for user_id in (not_linked, refused, network):
        [row] = await bell_of(sessions, user_id)
        assert (row.kind, row.tab, row.object_kind, row.object_id) == (
            "web_lead",
            "decisions",
            "lead",
            str(lead_id),
        )
        assert row.title == f"Новый запрос с сайта L-{lead_id:04d}"
        assert row.subtitle == "ООО «Пример» · Насосы центробежные, 4 шт."
        assert row.read_at is None

    # Повторная обработка того же события: ни второго письма, ни второй строки.
    await service.web_lead(lead_id, LINKS, 15)
    assert len(mail.sent) == 3
    for user_id in (not_linked, refused, network):
        assert len(await bell_of(sessions, user_id)) == 1


async def test_delivered_signal_has_no_mail_and_no_bell(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "ok", 9001)
    mail = Mail()

    assert await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15) == 1

    assert mail.sent == []
    assert await bell_of(sessions, user_id) == []


async def test_mail_follows_the_board_and_the_employee_language(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    await manager(sessions, "ru", None)
    await manager(sessions, "uz", None, language="uz")
    await manager(sessions, "en", None, language="en")
    mail = Mail()

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15)

    by_to = dict(mail.sent)
    number, url = f"L-{lead_id:04d}", LINKS.lead(lead_id)
    ru = by_to["ru@example.com"]
    assert ru.subject == f"Новый запрос с сайта {number} · ООО «Пример»"
    assert ru.body.splitlines()[:3] == [
        "От кого: ООО «Пример»",
        "Запрос: Насосы центробежные, 4 шт.",
        "Получен: 11.12.2026, 14:05 · сайт",  # 09:05 UTC в часовом поясе сотрудника (Ташкент)
    ]
    assert ru.body.rstrip().endswith(f"Открыть запрос: {url}")
    assert by_to["uz@example.com"].subject.startswith(f"Saytdan yangi sörov {number}")
    assert "Qabul qilindi: 11.12.2026, 14:05 · sayt" in by_to["uz@example.com"].body
    assert by_to["en@example.com"].subject.startswith(f"New web request {number}")
    assert "Received: 11.12.2026, 14:05 · website" in by_to["en@example.com"].body


async def test_without_the_mail_connector_the_bell_still_carries_the_signal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "nolink", None)
    mail = Mail(configured=False)

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15)

    assert mail.sent == []
    assert len(await bell_of(sessions, user_id)) == 1


async def test_without_a_bot_everyone_gets_the_fallback(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "linked", 9001)
    mail = Mail()

    assert await notifier(sessions, None, mail).web_lead(lead_id, LINKS, 15) == 0

    assert len(mail.sent) == 1
    assert len(await bell_of(sessions, user_id)) == 1


async def test_overdue_reminder_has_its_own_fallback_and_is_idempotent(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "nolink", None)
    mail = Mail()
    service = notifier(sessions, Bot(), mail)

    await service.web_lead(lead_id, LINKS, 15)  # новый запрос
    await service.web_lead(lead_id, LINKS, 15, overdue=True)  # «не взят в срок»
    await service.web_lead(lead_id, LINKS, 15, overdue=True)  # повторная обработка

    rows = await bell_of(sessions, user_id)
    assert sorted(r.kind for r in rows) == ["web_lead", "web_lead_overdue"]
    overdue = next(r for r in rows if r.kind == "web_lead_overdue")
    assert overdue.title == f"Запрос с сайта L-{lead_id:04d} ждёт ответа"
    assert [letter.subject for _, letter in mail.sent][1] == (
        f"Запрос с сайта L-{lead_id:04d} ждёт ответа · ООО «Пример»"
    )
    assert len(mail.sent) == 2


async def test_overdue_reminder_delivered_in_telegram_has_no_fallback(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "ok", 9001)
    mail = Mail()

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15, overdue=True)

    assert mail.sent == []
    assert await bell_of(sessions, user_id) == []


async def _repeat_request(
    sessions: async_sessionmaker[AsyncSession], lead_id: int, text: str
) -> int:
    async with sessions() as session, session.begin():
        conversation = (
            await session.scalars(
                select(Conversation).where(
                    Conversation.lead_id == lead_id, Conversation.channel == "web"
                )
            )
        ).first()
        if conversation is None:
            conversation = Conversation(lead_id=lead_id, channel="web")
            session.add(conversation)
            await session.flush()
        message = Message(conversation_id=conversation.id, role="lead", text=text)
        session.add(message)
        await session.flush()
        return message.id


async def test_each_repeat_request_is_its_own_event_for_the_owner(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    owner = await manager(sessions, "owner", None)
    other = await manager(sessions, "other", None)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id == lead_id)
            .values(assigned_user_id=owner, owner_mode="human")
        )
    mail = Mail()
    service = notifier(sessions, Bot(), mail)

    await _repeat_request(sessions, lead_id, "Ещё вопрос")
    await service.web_lead(lead_id, LINKS, 15, repeat=True)
    await service.web_lead(lead_id, LINKS, 15, repeat=True)  # повторная обработка
    await _repeat_request(sessions, lead_id, "И ещё один")
    await service.web_lead(lead_id, LINKS, 15, repeat=True)

    rows = await bell_of(sessions, owner)
    assert sorted(r.subtitle or "" for r in rows) == [
        "ООО «Пример» · Ещё вопрос",
        "ООО «Пример» · И ещё один",
    ]
    assert await bell_of(sessions, other) == [], "повторный запрос — только ответственному"
    assert len(mail.sent) == 2


# ── 2. Видимый отказ ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("error", "reason"),
    [(NOT_STARTED, "not_started"), (BLOCKED, "blocked"), (DEACTIVATED, "other")],
)
async def test_every_telegram_refusal_marks_the_employee_with_the_reason(
    sessions: async_sessionmaker[AsyncSession], error: Exception, reason: str
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001)

    await notifier(sessions, Bot({9001: error})).web_lead(lead_id, LINKS, 15)

    failed_at, code = await user_mark(sessions, user_id)
    assert failed_at is not None
    assert code == reason


async def test_a_network_failure_is_not_a_refusal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001)

    await notifier(sessions, Bot({9001: NETWORK})).web_lead(lead_id, LINKS, 15)

    assert await user_mark(sessions, user_id) == (None, None)


async def test_a_network_failure_keeps_an_existing_mark(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001, failed=True)

    await notifier(sessions, Bot({9001: NETWORK})).web_lead(lead_id, LINKS, 15)

    failed_at, code = await user_mark(sessions, user_id)
    assert failed_at is not None
    assert code == "blocked"


async def test_successful_delivery_clears_the_mark_and_the_reason(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001, failed=True)

    assert await notifier(sessions, Bot()).web_lead(lead_id, LINKS, 15, overdue=True) == 1

    assert await user_mark(sessions, user_id) == (None, None)


async def test_overdue_reminder_marks_a_refusal_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001)

    await notifier(sessions, Bot({9001: NOT_STARTED})).web_lead(lead_id, LINKS, 15, overdue=True)

    assert (await user_mark(sessions, user_id))[1] == "not_started"


# ── 3. Состояние для администратора и «Проверить ещё раз» ─────────────────────────────────────


async def test_state_reaches_nobody_in_three_cases(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = notifier(sessions, Bot())
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (0, 0, True)

    await manager(sessions, "alpha", 9001, failed=True)
    await manager(sessions, "bravo", None)
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (2, 0, True)

    await manager(sessions, "charlie", 9003)
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (3, 1, False)

    state = await notifier(sessions, None).web_lead_signal_state()
    assert state.reaches_nobody is True, "бот не подключён — не доходит никому"


async def test_check_delivery_reports_and_updates_the_mark(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await manager(sessions, "member", 9001, failed=True)
    not_linked = await manager(sessions, "nolinked", None)

    refused = await notifier(sessions, Bot({9001: NOT_STARTED})).check_delivery(user_id)
    assert (refused.delivered, refused.reason) == (False, "not_started")
    assert (await user_mark(sessions, user_id))[1] == "not_started"

    flaky = await notifier(sessions, Bot({9001: NETWORK})).check_delivery(user_id)
    assert (flaky.delivered, flaky.reason) == (False, "temporary")
    assert (await user_mark(sessions, user_id))[1] == "not_started", "сбой связи метку не трогает"

    ok = await notifier(sessions, Bot()).check_delivery(user_id)
    assert (ok.delivered, ok.reason) == (True, None)
    assert await user_mark(sessions, user_id) == (None, None)

    assert (await notifier(sessions, Bot()).check_delivery(not_linked)).reason == "not_linked"
    assert (await notifier(sessions, None).check_delivery(user_id)).reason == "bot_off"


@pytest.fixture
def client(live_settings: Settings, sessions: async_sessionmaker[AsyncSession]) -> Iterator[Any]:
    app = create_app(live_settings)
    with TestClient(app) as test_client:
        yield test_client, app.state.container


async def test_admin_api_shows_the_reason_the_state_and_the_recheck(
    client: tuple[TestClient, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, container = client
    bot = Bot({9001: BLOCKED})

    async def provider() -> Any:
        return bot

    container.__dict__["telegram_bot"] = provider
    admin, password = await make_user(sessions, "adm@example.com", ["admin"])
    auth = login(http, admin.email, password)
    user_id = await manager(sessions, "member", 9001, failed=True)

    users = {u["id"]: u for u in http.get("/api/v1/users", headers=auth).json()}
    assert users[user_id]["tg_dm_failed_reason"] == "blocked"
    assert users[admin.id]["tg_dm_failed_reason"] is None

    state = http.get("/api/v1/users/telegram-signal", headers=auth).json()
    assert state == {"web_lead_reaches_nobody": True, "recipients": 1, "in_telegram": 0}

    result = http.post(f"/api/v1/users/{user_id}/telegram-check", headers=auth).json()
    assert (result["delivered"], result["reason"]) == (False, "blocked")

    bot.errors.clear()
    result = http.post(f"/api/v1/users/{user_id}/telegram-check", headers=auth).json()
    assert (result["delivered"], result["reason"]) == (True, None)
    assert http.get(f"/api/v1/users/{user_id}", headers=auth).json()["tg_dm_failed_reason"] is None
    state = http.get("/api/v1/users/telegram-signal", headers=auth).json()
    assert state["web_lead_reaches_nobody"] is False

    assert http.post("/api/v1/users/9999/telegram-check", headers=auth).status_code == 404
