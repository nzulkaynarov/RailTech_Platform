"""Личные сообщения сотрудника боту не идут в клиентский разговор (TG-STAFF-DM-1)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.types import CallbackQuery, Chat, Message, User

from app.bot.staff_guard import LOOKED_UP, StaffSenderGuard
from app.domain import staff_telegram as rules
from app.domain.platform_links import LinkBase
from app.services.staff_senders import StaffSender

STAFF_ID = 41
CODE = "A" * 16


class Staff:
    def __init__(self, known: dict[int, StaffSender]) -> None:
        self.known = known

    async def find(self, tg_user_id: int) -> StaffSender | None:
        return self.known.get(tg_user_id)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Settings:
    async def links(self) -> LinkBase:
        return LinkBase("https://platform.example", "https://crm.example")


class Bot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str, Any]] = []
        self.fail = False
        self.username = "our_bot"
        self.menus: list[tuple[list[str], int]] = []

    async def me(self) -> Any:
        return SimpleNamespace(username=self.username)

    async def set_my_commands(self, commands: list[Any], scope: Any = None) -> bool:
        self.menus.append(([c.command for c in commands], scope.chat_id))
        return True

    async def send_message(self, chat_id: int, text: str, reply_markup: Any = None) -> None:
        if self.fail:
            raise TelegramNetworkError(method=None, message="down")  # type: ignore[arg-type]
        self.sent.append((chat_id, text, reply_markup))


class Reached:
    def __init__(self) -> None:
        self.count = 0

    async def __call__(self, event: Any, data: dict[str, Any]) -> str:
        self.count += 1
        return "handled"


def message(
    text: str | None = "hello", *, user_id: int = STAFF_ID, chat_type: str = "private"
) -> Message:
    return Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=user_id, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="A"),
        text=text,
    )


def make(language: str = "ru") -> tuple[StaffSenderGuard, Bot, Clock, dict[str, Any]]:
    clock = Clock()
    guard = StaffSenderGuard(Staff({STAFF_ID: StaffSender(1, language)}), clock)  # type: ignore[arg-type]
    bot = Bot()
    return guard, bot, clock, {"bot": bot, "settings": Settings()}


@pytest.mark.parametrize(
    "text", ["hello", "/start", "/start web", "/start deal_5", "/help", "/human", "/delete", None]
)
async def test_staff_message_never_reaches_the_client_path(text: str | None) -> None:
    guard, bot, _, data = make()
    reached = Reached()
    assert await guard(reached, message(text), data) is None
    assert reached.count == 0
    assert len(bot.sent) == 1


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("ru", "Сюда приходят ваши уведомления. Работа — в Платформе."),
        ("uz", "Bu yerga sizning bildirişnomalaringiz keladi. Iş — Platformada."),
        ("en", "Your notifications arrive here. Work happens in the Platform."),
    ],
)
async def test_reply_is_in_the_interface_language_with_a_platform_button(
    language: str, expected: str
) -> None:
    guard, bot, _, data = make(language)
    await guard(Reached(), message(), data)
    _, text, markup = bot.sent[0]
    assert text == expected
    button = markup.inline_keyboard[0][0]
    assert button.text == rules.DM_BUTTON[language]
    assert button.url == "https://platform.example/dashboard/summary"


async def test_reply_is_not_repeated_inside_the_window() -> None:
    guard, bot, clock, data = make()
    reached = Reached()
    for _ in range(5):
        await guard(reached, message(), data)
    assert len(bot.sent) == 1
    clock.now += rules.DM_NOTICE_WINDOW.total_seconds() + 1
    await guard(reached, message(), data)
    assert len(bot.sent) == 2
    assert reached.count == 0


async def test_staff_link_start_passes_to_the_staff_router() -> None:
    guard, bot, _, data = make()
    reached = Reached()
    assert await guard(reached, message(f"/start staff_{CODE}"), data) == "handled"
    assert reached.count == 1
    assert bot.sent == []


async def test_other_staff_prefixed_start_is_still_blocked() -> None:
    guard, _, _, data = make()
    reached = Reached()
    await guard(reached, message("/start staff_short"), data)
    assert reached.count == 0


async def test_ordinary_sender_goes_the_client_way() -> None:
    guard, bot, _, data = make()
    reached = Reached()
    assert await guard(reached, message(user_id=999), data) == "handled"
    assert reached.count == 1
    assert bot.sent == []


async def test_group_message_of_staff_is_not_touched() -> None:
    guard, bot, _, data = make()
    reached = Reached()
    await guard(reached, message(chat_type="supergroup"), data)
    assert reached.count == 1
    assert bot.sent == []


async def test_callback_of_staff_is_answered_without_the_client_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answered: list[bool] = []

    async def answer(self: CallbackQuery, *_: Any, **__: Any) -> None:
        answered.append(True)

    monkeypatch.setattr(CallbackQuery, "answer", answer)
    guard, bot, _, data = make()
    query = CallbackQuery(
        id="1",
        from_user=User(id=STAFF_ID, is_bot=False, first_name="A"),
        chat_instance="x",
        message=message(),
        data="consent:accept",
    )
    reached = Reached()
    assert await guard(reached, query, data) is None
    assert reached.count == 0
    assert answered == [True]
    assert len(bot.sent) == 1


async def test_failed_notice_does_not_start_the_quiet_window() -> None:
    guard, bot, _, data = make()
    bot.fail = True
    await guard(Reached(), message(), data)
    assert bot.sent == []
    bot.fail = False
    await guard(Reached(), message(), data)
    assert len(bot.sent) == 1


async def test_late_callback_answer_does_not_break_the_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def answer(self: CallbackQuery, *_: Any, **__: Any) -> None:
        raise TelegramBadRequest(method=None, message="query is too old")  # type: ignore[arg-type]

    monkeypatch.setattr(CallbackQuery, "answer", answer)
    guard, bot, _, data = make()
    query = CallbackQuery(
        id="1",
        from_user=User(id=STAFF_ID, is_bot=False, first_name="A"),
        chat_instance="x",
        message=message(),
        data="consent:accept",
    )
    assert await guard(Reached(), query, data) is None
    assert len(bot.sent) == 1


@pytest.mark.parametrize(
    ("mention", "passes"), [("our_bot", True), ("Our_Bot", True), ("other_bot", False)]
)
async def test_start_mention_must_name_our_bot(mention: str, passes: bool) -> None:
    guard, bot, _, data = make()
    reached = Reached()
    await guard(reached, message(f"/start@{mention} staff_{CODE}"), data)
    assert (reached.count == 1) is passes
    assert len(bot.sent) == (0 if passes else 1)


async def test_lookup_result_is_passed_on_for_the_status_middleware() -> None:
    guard, _, _, data = make()
    await guard(Reached(), message(user_id=999), data)
    assert data[LOOKED_UP] is None
    await guard(Reached(), message(), data)
    assert data[LOOKED_UP] == StaffSender(1, "ru")


async def test_first_message_sets_the_employee_menu_once_per_chat() -> None:
    guard, bot, _, data = make()
    for _ in range(3):
        await guard(Reached(), message(), data)
    assert bot.menus == [(["platform"], STAFF_ID)]


async def test_ordinary_sender_gets_no_employee_menu() -> None:
    guard, bot, _, data = make()
    await guard(Reached(), message(user_id=999), data)
    assert bot.menus == []


@pytest.mark.parametrize("text", ["/platform", "/platform@our_bot"])
async def test_menu_command_is_answered_every_time(text: str) -> None:
    guard, bot, _, data = make()
    reached = Reached()
    for _ in range(3):
        assert await guard(reached, message(text), data) is None
    assert reached.count == 0
    assert len(bot.sent) == 3


async def test_menu_command_of_another_bot_is_not_a_menu_command() -> None:
    guard, bot, _, data = make()
    for _ in range(3):
        await guard(Reached(), message("/platform@other_bot"), data)
    assert len(bot.sent) == 1


async def test_menu_command_of_an_ordinary_sender_is_a_client_message() -> None:
    guard, bot, _, data = make()
    reached = Reached()
    assert await guard(reached, message("/platform", user_id=999), data) == "handled"
    assert bot.sent == []


async def test_menu_is_set_again_after_unlink_and_relink() -> None:
    guard, bot, _, data = make()
    staff = guard._staff
    sender = staff.known[STAFF_ID]  # type: ignore[attr-defined]
    await guard(Reached(), message(), data)
    assert len(bot.menus) == 1
    staff.known.clear()  # type: ignore[attr-defined]  # unlinked: a message goes the client way
    await guard(Reached(), message(), data)
    staff.known[STAFF_ID] = sender  # type: ignore[attr-defined]  # linked again
    await guard(Reached(), message(), data)
    assert len(bot.menus) == 2


async def test_menu_is_not_trusted_beyond_the_window() -> None:
    guard, bot, clock, data = make()
    await guard(Reached(), message(), data)
    clock.now += rules.DM_NOTICE_WINDOW.total_seconds() - 1
    await guard(Reached(), message(), data)
    assert len(bot.menus) == 1
    clock.now += 2
    await guard(Reached(), message(), data)
    assert len(bot.menus) == 2


async def test_failed_menu_is_not_retried_on_every_message() -> None:
    guard, bot, clock, data = make()
    calls: list[int] = []

    async def failing(commands: list[Any], scope: Any = None) -> bool:
        calls.append(scope.chat_id)
        raise RuntimeError("Too Many Requests")

    bot.set_my_commands = failing  # type: ignore[method-assign]
    for _ in range(4):
        await guard(Reached(), message(), data)
    assert len(calls) == 1
    clock.now += rules.DM_NOTICE_WINDOW.total_seconds() + 1
    await guard(Reached(), message(), data)
    assert len(calls) == 2
