"""TG-SIGNAL-FALLBACK: сигнал о запросе с сайта, не дошедший в Telegram, уходит письмом и в
колокольчик; любой отказ Telegram ставит сотруднику метку «не доходит» с причиной; состояние
для администратора и «Проверить ещё раз»."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramUnauthorizedError,
)
from aiogram.methods import SendMessage
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.domain.errors import ConflictError, Reason
from app.domain.platform_links import LinkBase
from app.main import create_app
from app.models.auth import AuditLog, User, UserRole
from app.models.email import EmailLog
from app.models.leads import Conversation, Lead, Message
from app.models.staff_tickets import StaffNotification
from app.services import mail_templates
from app.services.staff_notifier import StaffNotifier
from app.services.web_lead_fallback import WebLeadFallback
from tests.integration.crm_helpers import login, make_user, seat_zone

pytestmark = pytest.mark.integration

LINKS = LinkBase(platform="https://platform.example.com", crm="https://crm.example.com")
METHOD = SendMessage(chat_id=1, text="x")
NOT_STARTED = TelegramBadRequest(METHOD, "Bad Request: chat not found")
BLOCKED = TelegramForbiddenError(METHOD, "Forbidden: bot was blocked by the user")
DEACTIVATED = TelegramForbiddenError(METHOD, "Forbidden: user is deactivated")
NETWORK = TelegramNetworkError(METHOD, "Request timeout error")
DECODE = ClientDecodeError("Failed to decode object", ValueError("not json"), "<html>502</html>")
BOT_TOKEN_REVOKED = TelegramUnauthorizedError(METHOD, "Unauthorized")
BOT_WRONG_URL = TelegramNotFound(METHOD, "Not Found")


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

    def __init__(
        self,
        configured: bool = True,
        sessions: async_sessionmaker[AsyncSession] | None = None,
        fail_for: set[str] | None = None,
    ) -> None:
        self.configured = configured
        self.sessions = sessions
        self.fail_for = fail_for or set()
        self.sent: list[tuple[str, mail_templates.RenderedEmail]] = []

    async def ensure_configured(self) -> None:
        if not self.configured:
            raise ConflictError("no smtp", reason=Reason.SMTP_NOT_CONFIGURED)

    async def send_rendered(
        self,
        template: str,
        to: str,
        rendered: mail_templates.RenderedEmail,
        *,
        user_id: int | None = None,
        ref: tuple[str, str] | None = None,
        **_: Any,
    ) -> None:
        if to in self.fail_for:
            raise RuntimeError("smtp is down")
        assert "\n" not in rendered.subject
        assert "\r" not in rendered.subject
        self.sent.append((to, rendered))
        if self.sessions is not None:  # как настоящая почта: строка журнала со связью
            async with self.sessions() as session, session.begin():
                session.add(
                    EmailLog(
                        to_email=to,
                        subject=rendered.subject,
                        template=template,
                        lang=rendered.lang,
                        status="queued",
                        user_id=user_id,
                        ref_kind=ref[0] if ref else None,
                        ref_id=ref[1] if ref else None,
                    )
                )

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
    other = await manager(sessions, "ok", 9001)
    not_linked = await manager(sessions, "nolink", None)
    refused = await manager(sessions, "refused", 9002)
    network = await manager(sessions, "network", 9003)
    bot = Bot({9002: NOT_STARTED, 9003: NETWORK})
    mail = Mail()
    service = notifier(sessions, bot, mail)

    await seat_zone(sessions, not_linked, refused)
    assert await service.web_lead(lead_id, LINKS, 15, overdue=True) == 0
    await seat_zone(sessions, network)
    assert await service.web_lead(lead_id, LINKS, 15, overdue=True) == 0
    assert bot.sent == []

    assert await bell_of(sessions, other) == [], "не на месте ответственного — не получает"
    assert sorted(to for to, _ in mail.sent) == [
        "network@example.com",
        "nolink@example.com",
        "refused@example.com",
    ]
    for user_id in (not_linked, refused, network):
        [row] = await bell_of(sessions, user_id)
        assert (row.kind, row.tab, row.object_kind, row.object_id) == (
            "web_lead_overdue",
            "decisions",
            "lead",
            str(lead_id),
        )
        assert row.title == f"Запрос с сайта L-{lead_id:04d} ждёт ответа"
        assert row.subtitle == "ООО «Пример» · Насосы центробежные, 4 шт."
        assert row.read_at is None

    # Повторная обработка того же события: ни второго письма, ни второй строки.
    await service.web_lead(lead_id, LINKS, 15, overdue=True)
    assert len(mail.sent) == 3
    for user_id in (not_linked, refused, network):
        assert len(await bell_of(sessions, user_id)) == 1


async def test_delivered_signal_has_no_mail_and_no_bell(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "ok", 9001)
    await seat_zone(sessions, user_id)
    mail = Mail()

    assert await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15) == 1

    assert mail.sent == []
    assert await bell_of(sessions, user_id) == []


async def test_mail_follows_the_board_and_the_employee_language(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    mail = Mail()
    for language in ("ru", "uz", "en"):
        user_id = await manager(sessions, language, None, language=language)
        await seat_zone(sessions, user_id)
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
    await seat_zone(sessions, user_id)
    mail = Mail(configured=False)

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15)

    assert mail.sent == []
    assert len(await bell_of(sessions, user_id)) == 1


async def test_without_a_bot_the_responsible_gets_the_fallback(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "linked", 9001)
    await seat_zone(sessions, user_id)
    mail = Mail()

    assert await notifier(sessions, None, mail).web_lead(lead_id, LINKS, 15) == 0

    assert len(mail.sent) == 1
    assert len(await bell_of(sessions, user_id)) == 1


async def test_overdue_reminder_has_its_own_fallback_and_is_idempotent(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "nolink", None)
    await seat_zone(sessions, user_id)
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


async def _take(sessions: async_sessionmaker[AsyncSession], lead_id: int, owner: int) -> None:
    async with sessions() as session, session.begin():
        await session.execute(
            update(Lead)
            .where(Lead.id == lead_id)
            .values(assigned_user_id=owner, owner_mode="human")
        )


async def test_repeat_request_on_an_untaken_lead_goes_to_the_first_contact_only(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    responsible = await manager(sessions, "notg", None)
    other = await manager(sessions, "other", 9001)
    await seat_zone(sessions, responsible)
    bot = Bot()
    mail = Mail()
    service = notifier(sessions, bot, mail)

    await _repeat_request(sessions, lead_id, "Ещё вопрос")
    assert await service.web_lead(lead_id, LINKS, 15, repeat=True) == 0

    assert bot.sent == []
    assert await bell_of(sessions, other) == []
    [row] = await bell_of(sessions, responsible)
    assert row.title == f"Новое сообщение по запросу с сайта L-{lead_id:04d}"
    assert row.subtitle == "ООО «Пример» · Ещё вопрос"
    [(to, letter)] = mail.sent
    assert to == "notg@example.com"
    assert letter.subject.startswith("Новое сообщение по запросу с сайта")
    assert "Ещё вопрос" in letter.body


async def test_repeat_request_on_a_taken_lead_goes_only_to_the_owner_with_its_own_subject(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    owner = await manager(sessions, "owner", None, language="en")
    other = await manager(sessions, "other", None)
    await _take(sessions, lead_id, owner)
    mail = Mail()

    await _repeat_request(sessions, lead_id, "More")
    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15, repeat=True)

    assert await bell_of(sessions, other) == []
    [row] = await bell_of(sessions, owner)
    assert row.title == f"New message on web request L-{lead_id:04d}"
    [(to, letter)] = mail.sent
    assert to == "owner@example.com"
    assert letter.subject == f"New message on web request L-{lead_id:04d} · ООО «Пример»"


async def test_repeat_signal_on_an_untaken_lead_is_once_per_message_and_recipient(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "first", None)
    await seat_zone(sessions, user_id)
    mail = Mail()
    service = notifier(sessions, Bot(), mail)

    await _repeat_request(sessions, lead_id, "Первое")
    await service.web_lead(lead_id, LINKS, 15, repeat=True)
    await service.web_lead(lead_id, LINKS, 15, repeat=True)  # повторная обработка того же
    assert len(await bell_of(sessions, user_id)) == 1
    assert len(mail.sent) == 1

    await _repeat_request(sessions, lead_id, "Второе")
    await service.web_lead(lead_id, LINKS, 15, repeat=True)
    assert len(await bell_of(sessions, user_id)) == 2
    assert len(mail.sent) == 2


@pytest.mark.parametrize(
    ("lang", "title", "subject"),
    [
        ("ru", "Новое сообщение по запросу с сайта {n}", "Новое сообщение по запросу с сайта {n}"),
        ("uz", "Saytdan sörov {n} böyiça yangi xabar", "Saytdan sörov {n} böyiça yangi xabar"),
        ("en", "New message on web request {n}", "New message on web request {n}"),
    ],
)
async def test_repeat_mail_and_bell_exist_in_every_language(
    sessions: async_sessionmaker[AsyncSession], lang: str, title: str, subject: str
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", None, language=lang)
    await seat_zone(sessions, user_id)
    mail = Mail()
    number = f"L-{lead_id:04d}"

    await _repeat_request(sessions, lead_id, "Текст")
    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15, repeat=True)

    [(_, letter)] = mail.sent
    [row] = await bell_of(sessions, user_id)
    assert letter.lang == lang
    assert letter.subject == f"{subject.format(n=number)} · ООО «Пример»"
    assert row.title == title.format(n=number)


async def test_service_account_gets_no_signal_and_is_not_counted(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    person = await manager(sessions, "person", 9001)
    service_tg = await manager(sessions, "svctg", 9002)
    service_plain = await manager(sessions, "svcplain", None)
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id.in_([service_tg, service_plain])).values(is_service=True)
        )
    await seat_zone(sessions, service_tg, person, service_plain)
    bot = Bot()
    mail = Mail()
    service = notifier(sessions, bot, mail)

    assert await service.web_lead(lead_id, LINKS, 15) == 1
    await _repeat_request(sessions, lead_id, "Ещё")
    await service.web_lead(lead_id, LINKS, 15, repeat=True)
    await service.web_lead(lead_id, LINKS, 15, overdue=True)

    assert {chat for chat, _ in bot.sent} == {9001}
    assert mail.sent == []
    for user_id in (service_tg, service_plain):
        assert await bell_of(sessions, user_id) == []
    assert await bell_of(sessions, person) == []
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (1, 1, False)


async def test_only_service_accounts_means_the_signal_reaches_nobody(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await manager(sessions, "svc", 9001)
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == user_id).values(is_service=True))

    state = await notifier(sessions, Bot()).web_lead_signal_state()

    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (0, 0, True)


async def test_two_repeat_requests_in_a_row_give_two_different_signals(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Оба сообщения записаны раньше первой задачи: каждая задача сигналит о своём."""
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "intg", 9001)
    await seat_zone(sessions, user_id)
    bot = Bot()
    service = notifier(sessions, bot, Mail())

    first = await _repeat_request(sessions, lead_id, "Первое")
    second = await _repeat_request(sessions, lead_id, "Второе")
    await service.web_lead(lead_id, LINKS, 15, repeat=True, request_id=first)
    await service.web_lead(lead_id, LINKS, 15, repeat=True, request_id=second)

    texts = [text for _, text in bot.sent]
    assert len(texts) == 2
    assert "Первое" in texts[0]
    assert "Второе" not in texts[0]
    assert "Второе" in texts[1]
    assert "Первое" not in texts[1]
    assert await bell_of(sessions, user_id) == []


async def test_a_task_without_request_id_falls_back_to_the_last_message(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    await seat_zone(sessions, await manager(sessions, "intg", 9001))
    bot = Bot()
    await _repeat_request(sessions, lead_id, "Первое")
    await _repeat_request(sessions, lead_id, "Второе")

    await notifier(sessions, bot).web_lead(lead_id, LINKS, 15, repeat=True)

    assert "Второе" in bot.sent[0][1]


async def _without_leads(session: AsyncSession, user_id: int) -> None:
    """Сотрудник больше не ведёт лиды: базовой роли `manager` нет, ролей Платформы нет."""
    await session.execute(delete(UserRole).where(UserRole.user_id == user_id))


@pytest.mark.parametrize("state", ["inactive", "no_leads", "bell_off", "active"])
async def test_repeat_request_owner_counts_only_if_he_can_receive_it(
    sessions: async_sessionmaker[AsyncSession], state: str
) -> None:
    lead_id = await new_lead(sessions)
    owner = await manager(sessions, "owner", None)
    other = await manager(sessions, "other", None)
    await _take(sessions, lead_id, owner)
    await seat_zone(sessions, other)
    async with sessions() as session, session.begin():
        if state == "inactive":
            await session.execute(update(User).where(User.id == owner).values(is_active=False))
        elif state == "bell_off":
            await session.execute(update(User).where(User.id == owner).values(notify_leads=False))
        elif state == "no_leads":
            await _without_leads(session, owner)
    mail = Mail()

    await _repeat_request(sessions, lead_id, "Ещё")
    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15, repeat=True)

    if state == "active":
        assert [to for to, _ in mail.sent] == ["owner@example.com"]
        assert await bell_of(sessions, other) == []
    else:  # лид для сигнала невзят: идёт ответственному за первый контакт
        assert [to for to, _ in mail.sent] == ["other@example.com"]
        assert len(await bell_of(sessions, other)) == 1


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
    await seat_zone(sessions, user_id)

    await notifier(sessions, Bot({9001: error})).web_lead(lead_id, LINKS, 15)

    failed_at, code = await user_mark(sessions, user_id)
    assert failed_at is not None
    assert code == reason


async def test_a_network_failure_is_not_a_refusal(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001)
    await seat_zone(sessions, user_id)

    await notifier(sessions, Bot({9001: NETWORK})).web_lead(lead_id, LINKS, 15)

    assert await user_mark(sessions, user_id) == (None, None)


async def test_a_network_failure_keeps_an_existing_mark(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001, failed=True)
    await seat_zone(sessions, user_id)

    await notifier(sessions, Bot({9001: NETWORK})).web_lead(lead_id, LINKS, 15)

    failed_at, code = await user_mark(sessions, user_id)
    assert failed_at is not None
    assert code == "blocked"


async def test_successful_delivery_clears_the_mark_and_the_reason(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001, failed=True)
    await seat_zone(sessions, user_id)

    assert await notifier(sessions, Bot()).web_lead(lead_id, LINKS, 15, overdue=True) == 1

    assert await user_mark(sessions, user_id) == (None, None)


async def test_overdue_reminder_marks_a_refusal_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001)
    await seat_zone(sessions, user_id)

    await notifier(sessions, Bot({9001: NOT_STARTED})).web_lead(lead_id, LINKS, 15, overdue=True)

    assert (await user_mark(sessions, user_id))[1] == "not_started"


# ── 3. Состояние для администратора и «Проверить ещё раз» ─────────────────────────────────────


async def test_state_follows_the_one_responsible_person(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    service = notifier(sessions, Bot())
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (0, 0, True)
    assert state.no_responsible is True

    await seat_zone(sessions, await manager(sessions, "alpha", 9001, failed=True))
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (1, 0, True)
    assert state.no_responsible is False

    await seat_zone(sessions, await manager(sessions, "charlie", 9003))
    state = await service.web_lead_signal_state()
    assert (state.recipients, state.in_telegram, state.reaches_nobody) == (1, 1, False)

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
    await seat_zone(sessions, user_id)

    users = {u["id"]: u for u in http.get("/api/v1/users", headers=auth).json()}
    assert users[user_id]["tg_dm_failed_reason"] == "blocked"
    assert users[admin.id]["tg_dm_failed_reason"] is None

    state = http.get("/api/v1/users/telegram-signal", headers=auth).json()
    assert state == {
        "web_lead_reaches_nobody": True,
        "recipients": 1,
        "in_telegram": 0,
        "no_responsible": False,
        "responsible_invited": False,
    }

    result = http.post(f"/api/v1/users/{user_id}/telegram-check", headers=auth).json()
    assert (result["delivered"], result["reason"]) == (False, "blocked")

    bot.errors.clear()
    result = http.post(f"/api/v1/users/{user_id}/telegram-check", headers=auth).json()
    assert (result["delivered"], result["reason"]) == (True, None)
    assert http.get(f"/api/v1/users/{user_id}", headers=auth).json()["tg_dm_failed_reason"] is None
    state = http.get("/api/v1/users/telegram-signal", headers=auth).json()
    assert state["web_lead_reaches_nobody"] is False

    assert http.post("/api/v1/users/9999/telegram-check", headers=auth).status_code == 404


# ── 4. Сбой одного получателя не отменяет запасной путь остальным ───────────────────────────────


async def test_a_failure_of_one_recipient_does_not_cancel_the_others(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    garbled = await manager(sessions, "garbled", 9001)  # ответ не JSON (502 посредника)
    broken = await manager(sessions, "broken", 9002)  # произвольный сбой клиента
    fine = await manager(sessions, "fine", 9003)
    bot = Bot({9001: DECODE, 9002: RuntimeError("boom")})
    mail = Mail()
    service = notifier(sessions, bot, mail)

    for failing in (garbled, broken):
        lead_id = await new_lead(sessions)
        await seat_zone(sessions, failing, fine)
        assert await service.web_lead(lead_id, LINKS, 15, overdue=True) == 1

    assert [chat for chat, _ in bot.sent] == [9003, 9003]
    for user_id in (garbled, broken):
        assert len(await bell_of(sessions, user_id)) == 1
        assert await user_mark(sessions, user_id) == (None, None), "сбой клиента — не отказ"
    assert await bell_of(sessions, fine) == []
    assert len(mail.sent) == 2


async def test_the_unlinked_get_the_fallback_before_any_telegram_call(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    unlinked = await manager(sessions, "nolink", None)
    await seat_zone(sessions, unlinked, await manager(sessions, "linked", 9001))
    seen: list[int] = []

    class Watching(Bot):
        async def send_message(self, chat_id: int, text: str, **kw: Any) -> Any:
            seen.append(len(await bell_of(sessions, unlinked)))
            return await super().send_message(chat_id, text, **kw)

    await notifier(sessions, Watching(), Mail()).web_lead(lead_id, LINKS, 15, overdue=True)

    assert seen == [1], "к моменту первой отправки в Telegram непривязанный уже уведомлён"


async def test_a_failed_mark_does_not_change_the_outcome(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    lead_id = await new_lead(sessions)
    refused = await manager(sessions, "refused", 9001)
    delivered = await manager(sessions, "fine", 9002)
    await seat_zone(sessions, refused, delivered)
    mail = Mail()
    service = notifier(sessions, Bot({9001: NOT_STARTED}), mail)

    async def broken_mark(*_: Any, **__: Any) -> None:
        raise RuntimeError("db is down")

    monkeypatch.setattr(service, "_mark_dm", broken_mark)

    assert await service.web_lead(lead_id, LINKS, 15, overdue=True) == 1

    assert len(await bell_of(sessions, refused)) == 1
    assert await bell_of(sessions, delivered) == []
    assert [to for to, _ in mail.sent] == ["refused@example.com"]


async def test_a_mail_failure_for_one_recipient_does_not_stop_the_others(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    first = await manager(sessions, "first", None)
    second = await manager(sessions, "second", None)
    await seat_zone(sessions, first, second)
    mail = Mail(fail_for={"first@example.com"})

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15, overdue=True)

    assert [to for to, _ in mail.sent] == ["second@example.com"]
    assert len(await bell_of(sessions, first)) == 1, (
        "колокольчик остаётся и у того, кому письмо не ушло"
    )
    assert len(await bell_of(sessions, second)) == 1


async def test_a_failing_fallback_does_not_break_the_signal_job(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    lead_id = await new_lead(sessions)
    unlinked = await manager(sessions, "nolink", None)
    await seat_zone(sessions, unlinked, await manager(sessions, "fine", 9001))
    fallback = WebLeadFallback(sessions, Mail())  # type: ignore[arg-type]

    async def explode(*_: Any, **__: Any) -> int:
        raise RuntimeError("fallback is down")

    monkeypatch.setattr(fallback, "deliver", explode)

    assert (
        await StaffNotifier(sessions, Bot(), fallback).web_lead(lead_id, LINKS, 15, overdue=True)
        == 1
    )


async def test_overdue_reminder_survives_a_client_failure_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions)
    garbled = await manager(sessions, "garbled", 9001)
    unlinked = await manager(sessions, "nolink", None)
    await seat_zone(sessions, garbled, unlinked)
    mail = Mail()

    await notifier(sessions, Bot({9001: DECODE}), mail).web_lead(lead_id, LINKS, 15, overdue=True)

    for user_id in (garbled, unlinked):
        [row] = await bell_of(sessions, user_id)
        assert row.kind == "web_lead_overdue"
    assert len(mail.sent) == 2


# ── 5. Ошибка бота — не отказ человека ───────────────────────────────────────────────────────


@pytest.mark.parametrize("error", [BOT_TOKEN_REVOKED, BOT_WRONG_URL])
async def test_a_bot_fault_marks_nobody_and_falls_back(
    sessions: async_sessionmaker[AsyncSession], error: Exception
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "member", 9001)
    await seat_zone(sessions, user_id)
    mail = Mail()

    await notifier(sessions, Bot({9001: error}), mail).web_lead(lead_id, LINKS, 15)

    assert await user_mark(sessions, user_id) == (None, None)
    assert len(await bell_of(sessions, user_id)) == 1
    assert len(mail.sent) == 1
    check = await notifier(sessions, Bot({9001: error})).check_delivery(user_id)
    assert (check.delivered, check.reason) == (False, "bot_off")
    assert await user_mark(sessions, user_id) == (None, None)


# ── 6. Письмо ──────────────────────────────────────────────────────────────────────────────────


async def test_line_breaks_in_the_company_name_do_not_break_the_letter(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await new_lead(sessions, company="ACME\r\nBcc: x@example.org")
    await seat_zone(sessions, await manager(sessions, "nolink", None))
    mail = Mail()

    await notifier(sessions, Bot(), mail).web_lead(lead_id, LINKS, 15)

    [(_, letter)] = mail.sent
    assert letter.subject == f"Новый запрос с сайта L-{lead_id:04d} · ACME Bcc: x@example.org"
    assert "От кого: ACME Bcc: x@example.org" in letter.body.splitlines()


async def test_a_bell_write_failure_sends_the_mail_once_and_never_again(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    lead_id = await new_lead(sessions)
    user_id = await manager(sessions, "nolink", None)
    await seat_zone(sessions, user_id)
    mail = Mail(sessions=sessions)
    fallback = WebLeadFallback(sessions, mail)  # type: ignore[arg-type]

    async def broken_bell(*_: Any, **__: Any) -> bool:
        raise RuntimeError("write failed")

    monkeypatch.setattr(fallback, "_bell", broken_bell)
    service = StaffNotifier(sessions, Bot(), fallback)

    await service.web_lead(lead_id, LINKS, 15)
    await service.web_lead(lead_id, LINKS, 15)  # повторная обработка того же события

    assert len(mail.sent) == 1, "письмо одно: путь не потерян и не продублирован"
    assert await bell_of(sessions, user_id) == []


# ── 7. Права и проверка отключённого ─────────────────────────────────────────────────────────


async def test_check_delivery_of_a_disabled_employee_sends_nothing(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await manager(sessions, "gone", 9001)
    async with sessions() as session, session.begin():
        await session.execute(update(User).where(User.id == user_id).values(is_active=False))
    bot = Bot()

    check = await notifier(sessions, bot).check_delivery(user_id)

    assert (check.delivered, check.reason) == (False, "inactive")
    assert bot.sent == []


async def test_only_an_admin_reads_the_state_and_rechecks(
    client: tuple[TestClient, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:
    http, container = client
    bot = Bot()

    async def provider() -> Any:
        return bot

    container.__dict__["telegram_bot"] = provider
    target = await manager(sessions, "target", 9001)
    for role in ("manager", "viewer"):
        account, password = await make_user(sessions, f"{role}-user@example.com", [role])
        auth = login(http, account.email, password)
        assert http.get("/api/v1/users/telegram-signal", headers=auth).status_code == 403
        assert http.post(f"/api/v1/users/{target}/telegram-check", headers=auth).status_code == 403
    assert bot.sent == [], "без права проверочное сообщение не уходит"

    admin, password = await make_user(sessions, "adm@example.com", ["admin"])
    auth = login(http, admin.email, password)
    assert http.post(f"/api/v1/users/{target}/telegram-check", headers=auth).json()["delivered"]
    async with sessions() as session:
        [entry] = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "user.telegram_check"))
        ).all()
    assert (entry.actor_user_id, entry.entity_id) == (admin.id, str(target))
