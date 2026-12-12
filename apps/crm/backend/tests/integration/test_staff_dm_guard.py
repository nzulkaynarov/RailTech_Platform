"""TG-STAFF-DM-1: личное сообщение сотрудника боту не создаёт лида и не идёт в клиентский путь."""

import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram import Bot
from aiogram.methods import TelegramMethod
from aiogram.types import Update
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot import channel, chat_member, client_handlers, handlers, staff_channel, staff_link
from app.bot import groups as groups_router
from app.bot.runtime import build_dispatcher
from app.models.auth import User
from app.models.clients import Client
from app.models.leads import Conversation, Lead, Message
from app.services.settings import SettingsService
from tests.integration.crm_helpers import make_user

pytestmark = pytest.mark.integration

STAFF_TG = 9100
STRANGER_TG = 9200
_ids = iter(range(5000, 10**6))


class FakeBot(Bot):
    def __init__(self) -> None:
        super().__init__("777:fake-token-for-tests-0000")
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(
        self, method: TelegramMethod[Any], request_timeout: int | None = None
    ) -> Any:
        name = type(method).__name__
        self.calls.append((name, method.model_dump(exclude_none=True)))
        if name == "SendMessage":
            return SimpleNamespace(
                message_id=500 + len(self.calls), chat={"id": 1, "type": "private"}
            )
        return True

    def sent(self) -> list[dict[str, Any]]:
        return [d for n, d in self.calls if n == "SendMessage"]


class Spy:
    """Сервис диалога: любое обращение — клиентский путь (ответ ИИ, лид); для сотрудника — ноль."""

    def __init__(self) -> None:
        self.touched: list[str] = []

    def __getattr__(self, name: str) -> Callable[..., Any]:
        async def call(*_: Any, **__: Any) -> Any:
            self.touched.append(name)
            return []

        return call


class Storage:
    async def put(self, *_: Any, **__: Any) -> None:
        return None


def dispatcher(sessions: async_sessionmaker[AsyncSession], spy: Spy) -> Any:
    for module in (
        channel,
        chat_member,
        client_handlers,
        groups_router,
        handlers,
        staff_link,
        staff_channel,
    ):
        module.router._parent_router = None
    return build_dispatcher(
        sessions,
        spy,  # type: ignore[arg-type]
        SettingsService(sessions, ttl_s=0, platform_url="https://platform.example"),
        Storage(),  # type: ignore[arg-type]
        "attachments",
    )


def _msg(sender: int, **fields: Any) -> dict[str, Any]:
    return {
        "message_id": next(_ids),
        "date": int(time.time()),
        "chat": {"id": sender, "type": "private"},
        "from": {"id": sender, "is_bot": False, "first_name": "A", "language_code": "ru"},
        **fields,
    }


def _text(text: str) -> Callable[[int], dict[str, Any]]:
    return lambda sender: {"message": _msg(sender, text=text)}


def _entities(text: str) -> dict[str, Any]:
    return {"entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]}


def _command(text: str) -> Callable[[int], dict[str, Any]]:
    return lambda sender: {"message": _msg(sender, text=text, **_entities(text))}


def _callback(data: str) -> Callable[[int], dict[str, Any]]:
    return lambda sender: {
        "callback_query": {
            "id": str(next(_ids)),
            "from": {"id": sender, "is_bot": False, "first_name": "A"},
            "chat_instance": "x",
            "data": data,
            "message": _msg(sender, text="menu"),
        }
    }


FILE = {"file_id": "f", "file_unique_id": "u", "file_size": 10}
INPUTS: dict[str, Callable[[int], dict[str, Any]]] = {
    "text": _text("привет"),
    "question": _text("сколько стоит доставка?"),
    "start": _command("/start"),
    "start_deeplink": _command("/start web"),
    "start_deal": _command("/start deal_5"),
    "help": _command("/help"),
    "lang": _command("/lang"),
    "delete": _command("/delete"),
    "human": _command("/human"),
    "docs": _command("/docs"),
    "request": _command("/request"),
    "status": _command("/status"),
    "unknown_command": _command("/whatever"),
    "contact": lambda s: {
        "message": _msg(s, contact={"phone_number": "+10000000", "first_name": "A", "user_id": s})
    },
    "location": lambda s: {"message": _msg(s, location={"latitude": 1.0, "longitude": 2.0})},
    "document": lambda s: {"message": _msg(s, document={**FILE, "file_name": "a.pdf"})},
    "photo": lambda s: {"message": _msg(s, photo=[{**FILE, "width": 5, "height": 5}])},
    "voice": lambda s: {"message": _msg(s, voice={**FILE, "duration": 3})},
    "audio": lambda s: {"message": _msg(s, audio={**FILE, "duration": 3})},
    "video": lambda s: {"message": _msg(s, video={**FILE, "duration": 3, "width": 5, "height": 5})},
    "sticker": lambda s: {
        "message": _msg(
            s,
            sticker={
                **FILE,
                "width": 5,
                "height": 5,
                "type": "regular",
                "is_animated": False,
                "is_video": False,
            },
        )
    },
    "consent_accept": _callback("consent:accept"),
    "consent_decline": _callback("consent:decline"),
    "erase_confirm": _callback("erase:confirm"),
    "offer_human": _callback("offer:human"),
    "language": _callback("lang:uz"),
    "document_button": _callback("doc:1"),
}


async def staff_user(sessions: async_sessionmaker[AsyncSession], **fields: Any) -> int:
    account, _ = await make_user(sessions, "emp@railtech.uz", ["manager"])
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id == account.id).values({"tg_user_id": STAFF_TG} | fields)
        )
    return account.id


async def counts(sessions: async_sessionmaker[AsyncSession]) -> list[int]:
    async with sessions() as session:
        return [
            int(await session.scalar(select(func.count()).select_from(model)) or 0)
            for model in (Lead, Client, Conversation, Message)
        ]


def _menus(bot: FakeBot) -> list[tuple[int, list[str]]]:
    """(chat, commands) of every chat-scoped SetMyCommands call."""
    return [
        (d["scope"]["chat_id"], [c["command"] for c in d["commands"]])
        for n, d in bot.calls
        if n == "SetMyCommands"
    ]


async def feed(dp: Any, bot: FakeBot, **fields: Any) -> None:
    await dp.feed_update(bot, Update.model_validate({"update_id": next(_ids), **fields}))


@pytest.mark.parametrize("name", list(INPUTS))
async def test_employee_input_never_reaches_the_client_path(
    sessions: async_sessionmaker[AsyncSession], name: str
) -> None:
    await staff_user(sessions, language="en")
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    before = await counts(sessions)
    await feed(dp, bot, **INPUTS[name](STAFF_TG))
    assert spy.touched == []
    assert await counts(sessions) == before
    # the chat gets the employee menu (one command), never the client one
    assert _menus(bot) == [(STAFF_TG, ["platform"])]
    sent = bot.sent()
    assert len(sent) == 1
    assert sent[0]["text"] == "Your notifications arrive here. Work happens in the Platform."
    button = sent[0]["reply_markup"]["inline_keyboard"][0][0]
    assert button["url"] == "https://platform.example/dashboard/summary"


async def test_a_batch_of_messages_gets_one_reply(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions, language="uz")
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    for name in ("text", "start", "voice", "help", "consent_accept"):
        await feed(dp, bot, **INPUTS[name](STAFF_TG))
    assert spy.touched == []
    assert [m["text"] for m in bot.sent()] == [
        "Bu yerga sizning bildirişnomalaringiz keladi. Iş — Platformada."
    ]


async def test_many_messages_do_not_hit_rate_limit_or_leave_records(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    before = await counts(sessions)
    for _ in range(40):  # more than any per-minute limit would allow
        await feed(dp, bot, **INPUTS["text"](STAFF_TG))
    assert spy.touched == []
    assert await counts(sessions) == before
    assert len(bot.sent()) == 1


@pytest.mark.parametrize("name", ["text", "start", "help", "voice", "consent_accept"])
async def test_ordinary_sender_still_takes_the_client_path(
    sessions: async_sessionmaker[AsyncSession], name: str
) -> None:
    await staff_user(sessions)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    await feed(dp, bot, **INPUTS[name](STRANGER_TG))
    assert spy.touched or [n for n, _ in bot.calls]  # a handler of the client router ran
    assert "Your notifications arrive here" not in " ".join(m["text"] for m in bot.sent())
    assert not any("Сюда приходят" in m["text"] for m in bot.sent())


@pytest.mark.parametrize("change", [{"is_active": False}, {"tg_user_id": None}])
async def test_disabled_or_unlinked_employee_is_an_ordinary_sender(
    sessions: async_sessionmaker[AsyncSession], change: dict[str, Any]
) -> None:
    await staff_user(sessions, **change)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    await feed(dp, bot, **INPUTS["text"](STAFF_TG))
    assert spy.touched  # the client conversation got it
    assert not any("Сюда приходят" in m["text"] for m in bot.sent())


async def test_service_account_counts_as_employee(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions, is_service=True)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    await feed(dp, bot, **INPUTS["text"](STAFF_TG))
    assert spy.touched == []
    assert len(bot.sent()) == 1


async def test_staff_link_start_still_reaches_the_linking_handler(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    await feed(dp, bot, **_command("/start staff_" + "A" * 16)(STAFF_TG))
    # no linking service in this dispatcher: falls to the client route, not swallowed by the guard
    assert not any("Сюда приходят" in m["text"] for m in bot.sent())


async def _run_menu_task(
    monkeypatch: pytest.MonkeyPatch, sessions: async_sessionmaker[AsyncSession], bot: FakeBot
) -> bool:
    from app.tasks import notify

    container = SimpleNamespace(
        session_factory=sessions,
        settings=SimpleNamespace(telegram_dry_run=False),
        settings_service=SettingsService(sessions, ttl_s=0),
    )

    async def telegram_bot() -> FakeBot:
        return bot

    container.telegram_bot = telegram_bot
    monkeypatch.setattr(notify, "get_container", lambda: container)
    return bool(await notify.refresh_chat_menu(STAFF_TG))


async def test_menu_task_skips_an_active_employee(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await staff_user(sessions)
    bot = FakeBot()
    assert await _run_menu_task(monkeypatch, sessions, bot) is False
    assert "SetMyCommands" not in [n for n, _ in bot.calls]


async def test_menu_task_still_sets_the_menu_for_a_disabled_employee(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await staff_user(sessions, is_active=False)
    bot = FakeBot()
    assert await _run_menu_task(monkeypatch, sessions, bot) is True
    assert "SetMyCommands" in [n for n, _ in bot.calls]


async def test_employee_menu_is_one_command_with_a_short_label_in_his_language(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions, language="uz")
    bot = FakeBot()
    dp = dispatcher(sessions, Spy())
    await feed(dp, bot, **INPUTS["text"](STAFF_TG))
    await feed(dp, bot, **INPUTS["help"](STAFF_TG))
    [(_, data)] = [(n, d) for n, d in bot.calls if n == "SetMyCommands"]  # once per chat
    assert data["commands"] == [{"command": "platform", "description": "Platforma"}]
    assert data["scope"] == {"type": "chat", "chat_id": STAFF_TG}


async def test_menu_command_is_always_answered_even_inside_the_quiet_window(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    before = await counts(sessions)
    await feed(dp, bot, **INPUTS["text"](STAFF_TG))
    for _ in range(2):
        await feed(dp, bot, **_command("/platform")(STAFF_TG))
    assert [m["text"] for m in bot.sent()] == [
        "Сюда приходят ваши уведомления. Работа — в Платформе."
    ] * 3
    assert bot.sent()[-1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "Открыть Платформу"
    assert spy.touched == []
    assert await counts(sessions) == before  # no lead, no conversation


async def test_menu_command_of_a_stranger_is_an_ordinary_client_message(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions)
    spy, bot = Spy(), FakeBot()
    dp = dispatcher(sessions, spy)
    await feed(dp, bot, **_command("/platform")(STRANGER_TG))
    assert not any("Сюда приходят" in m["text"] for m in bot.sent())
    assert _menus(bot) == [] or all(chat == STRANGER_TG for chat, _ in _menus(bot))
    assert all(commands != ["platform"] for _, commands in _menus(bot))


class MenuRefusingBot(FakeBot):
    async def __call__(
        self, method: TelegramMethod[Any], request_timeout: int | None = None
    ) -> Any:
        if type(method).__name__ in ("SetMyCommands", "DeleteMyCommands"):
            raise RuntimeError("Forbidden: bot was blocked by the user")
        return await super().__call__(method, request_timeout)


async def test_menu_telegram_failure_does_not_break_the_update(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await staff_user(sessions)
    bot = MenuRefusingBot()
    dp = dispatcher(sessions, Spy())
    await feed(dp, bot, **INPUTS["text"](STAFF_TG))
    assert len(bot.sent()) == 1  # the notice still goes out


async def _run_removal_task(
    monkeypatch: pytest.MonkeyPatch, sessions: async_sessionmaker[AsyncSession], bot: FakeBot
) -> bool:
    from app.tasks import staff_chat

    container = SimpleNamespace(
        session_factory=sessions,
        settings=SimpleNamespace(telegram_dry_run=False),
        settings_service=SettingsService(sessions, ttl_s=0),
    )

    async def telegram_bot() -> FakeBot:
        return bot

    container.telegram_bot = telegram_bot
    monkeypatch.setattr(staff_chat, "get_container", lambda: container)
    return bool(await staff_chat.staff_menu_removal(STAFF_TG))


async def test_unlinked_chat_returns_to_the_common_menu(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await staff_user(sessions, tg_user_id=None)  # already unlinked when the task runs
    bot = FakeBot()
    assert await _run_removal_task(monkeypatch, sessions, bot) is True
    [(_, data)] = [(n, d) for n, d in bot.calls if n == "DeleteMyCommands"]
    assert data["scope"] == {"type": "chat", "chat_id": STAFF_TG}


async def test_removal_keeps_the_menu_if_the_account_is_linked_again(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await staff_user(sessions)
    bot = FakeBot()
    assert await _run_removal_task(monkeypatch, sessions, bot) is False
    assert "DeleteMyCommands" not in [n for n, _ in bot.calls]


async def test_removal_failure_is_logged_not_raised(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await staff_user(sessions, tg_user_id=None)
    assert await _run_removal_task(monkeypatch, sessions, MenuRefusingBot()) is False


async def test_unlinked_former_client_gets_the_client_menu_back(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.client_bot import ChatStatus, ClientBotService

    async def status(self: Any, tg_user_id: int) -> ChatStatus:
        return ChatStatus("client", "ru", 5, 3, False)

    monkeypatch.setattr(ClientBotService, "status", status)
    await staff_user(sessions, tg_user_id=None)
    bot = FakeBot()
    assert await _run_removal_task(monkeypatch, sessions, bot) is True
    names = [n for n, _ in bot.calls]
    assert "DeleteMyCommands" not in names
    [(chat, commands)] = _menus(bot)
    assert chat == STAFF_TG
    assert commands[:3] == ["docs", "request", "status"]
