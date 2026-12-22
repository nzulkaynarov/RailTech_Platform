"""Сделка закрывается вместе с лидом в одной транзакции; выигранная — финал (ADR-0019)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.deals import deal_rows, filtered
from app.domain.close_reasons import CloseReason
from app.domain.errors import ConflictError
from app.models.auth import User
from app.models.deals import Deal
from app.models.leads import Lead
from app.schemas.deals import DealCreate, DealUpdate
from app.schemas.settings_deals import DealsSettings
from app.security.principal import Principal
from app.services import deals
from app.services.conversation import ConversationService
from tests.integration.crm_helpers import ERP_CLOSE_REASONS
from tests.integration.test_customer import service
from tests.integration.test_lifecycle import escalated_prospect, manager
from tests.unit.agents.fakes import ReplayModel

pytestmark = pytest.mark.integration
__all__ = ["service"]
CFG = DealsSettings()


async def all_deals(sessions: async_sessionmaker[AsyncSession]) -> list[Deal]:
    async with sessions() as session:
        return list((await session.scalars(select(Deal))).all())


async def test_won_lead_creates_won_deal_with_amount(
    service: tuple[ConversationService, ReplayModel, list[str]],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await escalated_prospect(sessions, service[0])
    who, leads = await manager(sessions)
    await leads.take(who, lead_id)
    await leads.close(who, lead_id, "won", None, amount=Decimal("1500000"))

    [deal] = await all_deals(sessions)
    assert (deal.stage, deal.lead_id, deal.amount, deal.currency) == (
        "won",
        lead_id,
        Decimal("1500000.00"),
        "UZS",
    )
    assert deal.closed_at is not None
    async with sessions() as session:
        mine = await deal_rows(session, filtered(None, None, None, None, None, lead_id))
        other = await deal_rows(session, filtered(None, None, None, None, None, lead_id + 1))
    assert [d.id for d in mine] == [deal.id]
    assert other == []


@pytest.mark.parametrize(
    ("closed_at", "day", "found"),
    [
        # 20:00 UTC 11.10 — уже 01:00 12.10 по Ташкенту (UTC+5): сделка дня 12.10, не 11.10.
        (datetime(2026, 10, 11, 20, 0, tzinfo=UTC), "2026-10-12", True),
        (datetime(2026, 10, 11, 20, 0, tzinfo=UTC), "2026-10-11", False),
        # 18:59 UTC 11.10 — 23:59 11.10 по Ташкенту.
        (datetime(2026, 10, 11, 18, 59, tzinfo=UTC), "2026-10-11", True),
    ],
)
async def test_closed_period_uses_team_timezone(
    sessions: async_sessionmaker[AsyncSession], closed_at: datetime, day: str, found: bool
) -> None:
    async with sessions() as session, session.begin():
        await session.execute(delete(Deal))
        session.add(Deal(title="Граница суток", stage="won", closed_at=closed_at))
    when = date.fromisoformat(day)
    async with sessions() as session:
        rows = await deal_rows(
            session, filtered(None, None, None, when, when, None, "Asia/Tashkent")
        )
    assert bool(rows) is found


async def test_lost_lead_marks_open_deal_lost_with_reason(
    service: tuple[ConversationService, ReplayModel, list[str]],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    lead_id = await escalated_prospect(sessions, service[0])
    who, leads = await manager(sessions)
    async with sessions() as session, session.begin():
        lead = await session.get(Lead, lead_id)
        assert lead is not None
        await deals.ensure_open_deal(session, lead)  # Q-021: идемпотентно, одна открытая
        await deals.ensure_open_deal(session, lead)
    await leads.take(who, lead_id)
    await leads.close(who, lead_id, "lost", "клиент передумал", lost_reason="PRICE")

    [deal] = await all_deals(sessions)
    assert (deal.stage, deal.lost_reason, deal.lost_reason_code) == ("lost", "Дорого", "PRICE")
    # сводка дашборда группирует отказы по причине (регрессия: GroupingError в PostgreSQL)
    async with sessions() as session:
        report = await deals.summary(session, 30, datetime.now(UTC))
    assert report.lost_count == 1
    assert [r.reason for r in report.lost_by_reason] == ["Дорого"]
    # ряд по дням без пропусков: отказ — в последнем дне (сегодня по Ташкенту)
    assert len(report.daily) in (30, 31)
    assert (report.daily[-1].won, report.daily[-1].lost) == (0, 1)
    assert sum(d.lost for d in report.daily) == 1


@pytest.mark.parametrize("reasons", [ERP_CLOSE_REASONS, []])
async def test_patch_stage_lost_without_a_reason_is_code_other(
    sessions: async_sessionmaker[AsyncSession], reasons: list[CloseReason]
) -> None:
    who, _ = await manager(sessions)
    async with sessions() as session, session.begin():
        deal_id = await deals.create(session, who, DealCreate(title="Ремонт"), CFG)
        await deals.update(session, who, deal_id, DealUpdate(stage="lost"), CFG, reasons)
    [deal] = await all_deals(sessions)
    assert (deal.stage, deal.lost_reason_code) == ("lost", "OTHER")
    assert deal.lost_reason == ("Другое — комментарий" if reasons else "OTHER")


def _ids(error: ConflictError) -> list[int]:
    people: Any = error.details["who_can"]
    return [p["id"] for p in people]


async def test_won_deal_is_final_for_manager_but_not_for_the_override_holder(
    service: tuple[ConversationService, ReplayModel, list[str]],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    from app.repositories import platform_roles as prepo
    from app.security.audit import Actor
    from app.services.user_views import UserPatch
    from app.services.users import UserService
    from tests.integration.crm_helpers import make_user

    who, _ = await manager(sessions)
    # RESP-3: выигранную сделку правит держатель «чужих обращений», а не роль «админ»
    boss, _ = await make_user(sessions, "boss-deal@railtech.uz", ["viewer"])
    async with sessions() as session:
        ids = [r.id for r in await prepo.by_codes(session, ["DIRECTOR"])]
    await UserService(sessions).update(Actor.system(), boss.id, UserPatch(platform_role_ids=ids))
    admin = Principal(boss.id, "Директор", ("viewer",), platform_role_ids=tuple(ids))
    base_admin, _ = await make_user(sessions, "base-admin-deal@railtech.uz", ["admin"])
    nobody = Principal(base_admin.id, "Админ", ("admin",))
    async with sessions() as session, session.begin():
        deal_id = await deals.create(session, who, DealCreate(title="Ремонт"), CFG)
        await deals.update(session, who, deal_id, DealUpdate(stage="won"), CFG)
    # выигрыш без суммы считается отдельно: дашборд не выдаёт частичную сумму за полную
    async with sessions() as session:
        report = await deals.summary(session, 30, datetime.now(UTC))
    assert (report.won_count, report.won_without_amount) == (1, 1)
    with pytest.raises(ConflictError) as manager_refusal:
        async with sessions() as session, session.begin():
            await deals.update(session, who, deal_id, DealUpdate(stage="open"), CFG)
    # отказ с выходом (WAY-OUT): называет держателя возможности, а не только «нельзя»
    assert _ids(manager_refusal.value) == [boss.id]
    with pytest.raises(
        ConflictError
    ) as base_refusal:  # базовая роль «админ» без возможности — не держатель
        async with sessions() as session, session.begin():
            await deals.update(session, nobody, deal_id, DealUpdate(stage="open"), CFG)
    assert _ids(base_refusal.value) == [boss.id]
    # владелец без набора директора — обычный человек: пометка прав не даёт (решение 2026-12-21)
    async with sessions() as session, session.begin():
        await session.execute(
            update(User).where(User.id == base_admin.id).values(is_platform_owner=True)
        )
    with pytest.raises(ConflictError) as owner_refusal:
        async with sessions() as session, session.begin():
            await deals.update(session, nobody, deal_id, DealUpdate(stage="open"), CFG)
    assert owner_refusal.value.details["reason"] == "deal_won_final"
    assert _ids(owner_refusal.value) == [boss.id]
    async with sessions() as session, session.begin():
        await deals.update(session, admin, deal_id, DealUpdate(stage="open"), CFG)
    [deal] = await all_deals(sessions)
    assert (deal.stage, deal.closed_at) == ("open", None)


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "1"},
        {"currency": "USD"},
        {"title": "Другое название"},
        {"expected_close_date": None},
    ],
)
async def test_any_edit_of_won_deal_by_manager_is_409(
    service: tuple[ConversationService, ReplayModel, list[str]],
    sessions: async_sessionmaker[AsyncSession],
    change: dict[str, object],
) -> None:
    """Аудит P0-3: не только смена стадии — любая правка выигранной сделки менеджером."""
    who, _ = await manager(sessions)
    async with sessions() as session, session.begin():
        deal_id = await deals.create(session, who, DealCreate(title="Ремонт"), CFG)
        await deals.update(session, who, deal_id, DealUpdate(stage="won"), CFG)
    with pytest.raises(ConflictError) as caught:
        async with sessions() as session, session.begin():
            await deals.update(session, who, deal_id, DealUpdate.model_validate(change), CFG)
    assert caught.value.details["reason"] == "deal_won_final"


async def test_lost_lead_without_open_deal_creates_lost_deal(
    service: tuple[ConversationService, ReplayModel, list[str]],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """Q-021: отказ без открытой сделки — проигранная сделка с причиной (аналитика отказов)."""
    lead_id = await escalated_prospect(sessions, service[0])
    who, leads = await manager(sessions)
    await leads.take(who, lead_id)
    async with sessions() as session, session.begin():
        await session.execute(delete(Deal))  # квалификация могла открыть сделку
    await leads.close(who, lead_id, "lost", None, lost_reason="NO_BUDGET")
    [deal] = await all_deals(sessions)
    assert (deal.stage, deal.lost_reason, deal.lost_reason_code, deal.lead_id) == (
        "lost",
        "Нет бюджета",
        "NO_BUDGET",
        lead_id,
    )
