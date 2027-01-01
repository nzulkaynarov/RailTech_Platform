"""Монитор (SPEC §13): алерты с дедупликацией, итоги дня, BudgetGuard на реальной БД."""

import random
from datetime import UTC, datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli.sample_dialogs import sample
from app.models.leads import Conversation, Lead, Message
from app.models.system import LlmUsage, SystemAlert
from app.services.budget import BudgetGuard
from app.services.monitoring import MonitorService
from app.services.settings import SettingsService
from tests.integration.crm_helpers import FakeSender

pytestmark = pytest.mark.integration
CHANNEL = -100500
COMPANY_TZ = ZoneInfo("Asia/Tashkent")  # бюджет и итоги дня считаются по суткам компании
# «Сейчас» для границ суток: обычные часы и самое неудобное время (23:45 по Ташкенту)
CLOCKS = [
    pytest.param(None, id="real-clock"),
    pytest.param(datetime(2026, 11, 4, 18, 45, tzinfo=UTC), id="18:45-utc"),
]


def company_noon(clock: datetime | None = None) -> datetime:
    """Полдень текущих суток компании: сдвиг на часы не выводит проверку в соседние сутки."""
    local = (clock or datetime.now(UTC)).astimezone(COMPANY_TZ)
    return local.replace(hour=12, minute=0, second=0, microsecond=0).astimezone(UTC)


async def configure(sessions: async_sessionmaker[AsyncSession], daily_usd: float) -> None:
    svc = SettingsService(sessions, ttl_s=0)
    await svc.update("notifications", {"channel_id": CHANNEL, "duty_user_ids": []}, None)
    await svc.update("budget", {"daily_usd": daily_usd, "fallback_model_enabled": True}, None)


async def spend(
    sessions: async_sessionmaker[AsyncSession], usd: float, at: datetime | None = None
) -> None:
    async with sessions() as session, session.begin():
        lead = Lead(display_name="Тест", language="ru")
        session.add(lead)
        await session.flush()
        conversation = Conversation(lead_id=lead.id, tg_chat_id=1)
        session.add(conversation)
        await session.flush()
        session.add(
            Message(
                conversation_id=conversation.id,
                role="bot",
                text="ok",
                meta={"action": "answer", "cost_usd": usd},
            )
        )
        session.add(
            LlmUsage(
                purpose="dialog",
                alias="dialog-model",
                provider="anthropic",
                model="anthropic/test",
                input_tokens=1,
                output_tokens=1,
                cost_usd=usd,
                lead_id=lead.id,
                kind="work",
                **({"at": at} if at else {}),
            )
        )


async def fail_job(
    sessions: async_sessionmaker[AsyncSession], task: str, at: datetime | None = None
) -> None:
    async with sessions() as session, session.begin():
        job = await session.execute(
            text(
                "INSERT INTO procrastinate_jobs (queue_name, task_name, status) "
                "VALUES ('q', :task, 'failed') RETURNING id"
            ),
            {"task": task},
        )
        await session.execute(
            text(
                "INSERT INTO procrastinate_events (job_id, type, at) "
                "VALUES (:id, 'failed', coalesce(:at, now()))"
            ),
            {"id": job.scalar_one(), "at": at},
        )


def monitor(
    sessions: async_sessionmaker[AsyncSession],
    bot: FakeSender,
    ok: list[bool],
    platform_url: str | None = None,
) -> MonitorService:
    async def probe() -> bool:
        return ok[0]

    settings = SettingsService(sessions, ttl_s=0, platform_url=platform_url)
    return MonitorService(sessions, settings, cast(Bot, bot), probe)


@pytest.mark.parametrize("clock", CLOCKS)
async def test_alerts_fire_once_repeat_and_resolve(
    sessions: async_sessionmaker[AsyncSession], clock: datetime | None
) -> None:
    now = company_noon(
        clock
    )  # проверки идут в пределах одних суток компании: +30 мин не за полночь
    await configure(sessions, daily_usd=1.0)
    await spend(sessions, 0.9, at=now)
    await fail_job(sessions, "ingest_kb_document", at=now)
    bot, litellm = FakeSender(), [False]
    svc = monitor(sessions, bot, litellm)

    first = await svc.check(now)
    assert sorted(first) == [
        "⚠️ Бюджет моделей: $0.90 из $1.00 за сегодня (90%)",
        "⚠️ Задача «Загрузка документа в базу знаний»: упала после всех попыток: "
        "1 за последний час\nЧто делать: откройте документ в «Базе знаний» и загрузите заново",
    ]
    assert await svc.check(now + timedelta(minutes=1)) == []  # дедупликация
    # шлюз моделей — строка центра внешних сервисов, у монитора своего «Сбоя сразу» нет
    assert await svc.check(now + timedelta(minutes=2)) == []
    assert await svc.check(now + timedelta(minutes=30)) == []
    async with sessions() as session:
        assert await session.get(SystemAlert, "litellm_down") is None
    assert all(chat == CHANNEL for chat, _ in bot.sent)


async def test_daily_report_and_budget_guard(sessions: async_sessionmaker[AsyncSession]) -> None:
    await configure(sessions, daily_usd=0.5)
    now = company_noon()
    await spend(sessions, 0.75, at=now)
    bot = FakeSender()
    report = await monitor(sessions, bot, [True]).daily_report(now)
    assert report is not None
    assert "новых лидов: 1" in report
    assert "$" not in report  # стоимость — только админам в личку
    assert "просрочен срок реакции: 0" in report
    guard = BudgetGuard(sessions, SettingsService(sessions, ttl_s=0))
    assert await guard.fallback_required() is True
    await SettingsService(sessions, ttl_s=0).update(
        "budget", {"daily_usd": 0.5, "fallback_model_enabled": False}, None
    )
    assert (
        await BudgetGuard(sessions, SettingsService(sessions, ttl_s=0)).fallback_required() is False
    )


async def test_daily_report_dashboard_link_follows_the_platform_address(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await configure(sessions, daily_usd=0.5)
    now = company_noon()
    await spend(sessions, 0.01, at=now)
    on_platform = await monitor(
        sessions, FakeSender(), [True], "https://platform.example.com"
    ).daily_report(now)
    assert on_platform is not None
    assert 'href="https://platform.example.com/"' in on_platform
    # адреса Платформы нет — ссылка на главную по адресу CRM, без раздела, доступного не всем
    old = await monitor(sessions, FakeSender(), [True]).daily_report(now)
    assert old is not None
    assert '/">Открыть Платформу</a>' in old
    assert "/dashboard" not in old
    assert "platform.example.com" not in old


async def test_sample_dialogs_masks_pii(sessions: async_sessionmaker[AsyncSession]) -> None:
    await spend(sessions, 0.01)
    async with sessions() as session, session.begin():
        conversation = (await session.scalars(select(Conversation))).one()
        session.add(
            Message(conversation_id=conversation.id, role="lead", text="Мой +998 90 123 45 67")
        )
    async with sessions() as session:
        rng = random.Random(1)  # noqa: S311
        items = await sample(session, datetime.now(UTC) - timedelta(days=7), 20, rng, "http://crm")
    assert len(items) == 1
    item = items[0]
    assert item["crm_url"] == f"http://crm/leads/{item['lead_id']}"
    assert [t["role"] for t in item["dialog"]] == ["bot", "lead"]
    assert item["dialog"][1]["text"] == "Мой [number]"
    assert item["label"]["golden"] is False


async def test_model_without_credits_is_state_only_and_resolves_only_on_probe(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await configure(sessions, daily_usd=0.0)
    problems: dict[str, str | None] = {
        "dialog-model": "закончились кредиты",
        "fallback-model": None,
    }

    async def litellm_ok() -> bool:
        return True

    async def models() -> dict[str, str | None]:
        return dict(problems)

    bot = FakeSender()
    svc = MonitorService(
        sessions, SettingsService(sessions, ttl_s=0), cast(Bot, bot), litellm_ok, models
    )
    hour = company_noon()  # +60 мин остаются в тех же сутках компании

    # Письмо о проблеме пробы — причина провайдера в центре сервисов; монитор хранит состояние
    assert await svc.check(hour) == []
    async with sessions() as session:
        row = await session.get(SystemAlert, "model:dialog-model")
    assert row is not None
    assert row.active is True
    assert await svc.check(hour + timedelta(minutes=1)) == []  # не время пробы — без изменений
    problems["dialog-model"] = None
    await svc.check(hour + timedelta(minutes=15))  # «в норме» только после пробы
    async with sessions() as session:
        row = await session.get(SystemAlert, "model:dialog-model")
    assert row is not None
    assert row.active is True
    assert await svc.check(hour + timedelta(minutes=60)) == []
    async with sessions() as session:
        row = await session.get(SystemAlert, "model:dialog-model")
    assert row is not None
    assert row.active is False
    assert bot.sent == []
