"""Сделки: создание, изменение, итог при закрытии лида, сводка для дашборда (ADR-0019).

Решения о переходах — `domain/deals.py`; здесь — чтение/запись и аудит. Функции принимают
открытую сессию: закрытие лида и его сделки — одна транзакция (данные согласованы).
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import ColumnElement, exists, false, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import test_scope
from app.domain.close_reasons import CloseReason, LostReason, pick_lead_reason
from app.domain.deals import (
    DealStage,
    deal_title,
    erp_owned_changes,
    may_edit,
    may_transition,
    plan_lead_outcome,
)
from app.domain.errors import ConflictError, NotFoundError, Reason, ValidationFailedError
from app.models.auth import User
from app.models.clients import Client
from app.models.deals import Deal
from app.models.kb import Product
from app.models.leads import Lead, Setting
from app.schemas.deals import (
    CurrencySum,
    DealCreate,
    DealDay,
    DealsSummary,
    DealUpdate,
    ReasonCount,
)
from app.schemas.settings_deals import DealsSettings
from app.security import audit
from app.security.principal import Principal

REQUIRED_FIELDS = frozenset({"title", "currency"})


def snapshot(deal: Deal) -> dict[str, Any]:
    return {
        "stage": deal.stage,
        "amount": str(deal.amount) if deal.amount is not None else None,
        "currency": deal.currency,
        "lost_reason": deal.lost_reason,
        "lost_reason_code": deal.lost_reason_code,
        "owner_user_id": deal.owner_user_id,
        "expected_close_date": deal.expected_close_date.isoformat()
        if deal.expected_close_date
        else None,
    }


def _set_stage(deal: Deal, stage: DealStage, reason: LostReason | None, now: datetime) -> None:
    deal.stage = stage.value
    deal.closed_at = None if stage == DealStage.OPEN else now
    lost = reason if stage == DealStage.LOST else None
    deal.lost_reason = lost.text if lost is not None else None
    deal.lost_reason_code = lost.code if lost is not None else None


async def open_deal(session: AsyncSession, lead_id: int) -> Deal | None:
    stmt = (
        select(Deal)
        .where(Deal.lead_id == lead_id, Deal.stage == DealStage.OPEN.value)
        .order_by(Deal.id.desc())
        .limit(1)
    )
    return (await session.scalars(stmt)).first()


async def lead_lost_reasons(session: AsyncSession, leads: Sequence[Lead]) -> dict[int, LostReason]:
    """Причина отказа, выбранная при закрытии лида: у лида в «Отказе», не отброшенного как
    спам, тест или дубль (у них причина системная), — из его последней проигранной сделки.
    Текст — как записан; код — значение справочника ERP или пусто у прежних записей."""
    ids = [lead.id for lead in leads if lead.stage == "lost" and lead.discarded_kind is None]
    if not ids:
        return {}
    stmt = (
        select(Deal.lead_id, Deal.lost_reason, Deal.lost_reason_code)
        .where(Deal.lead_id.in_(ids), Deal.stage == DealStage.LOST.value)
        .order_by(Deal.id)
    )
    rows = (await session.execute(stmt)).all()
    return {
        lead_id: LostReason(code=code, text=reason)
        for lead_id, reason, code in rows
        if lead_id is not None and reason
    }  # последняя сделка — последняя


async def title_for(session: AsyncSession, lead: Lead) -> str:
    """«<Клиент или имя лида> — <продукт>»: имя продукта из `products` (аудит P1-5)."""
    client = await session.get(Client, lead.client_id) if lead.client_id is not None else None
    key = lead.product_interest[0] if lead.product_interest else None
    product = await session.get(Product, key) if key else None
    return deal_title(
        client_name=client.name if client is not None else None,
        lead_name=lead.display_name,
        product_name=product.name if product is not None else key,
        lead_id=lead.id,
    )


async def default_currency(session: AsyncSession) -> str:
    """Валюта новых сделок из настройки `deals` (без кэша сервиса настроек — внутри транзакции)."""
    row = await session.get(Setting, "deals")
    try:
        return DealsSettings.model_validate(row.value if row is not None else {}).currency
    except ValidationError:
        return DealsSettings().currency


async def ensure_open_deal(
    session: AsyncSession, lead: Lead, *, actor: Principal | None = None
) -> Deal:
    """Открытая сделка лида (Q-021): «Квалифицирован» и «Новая сделка». Идемпотентно —
    одна открытая сделка на лида; повторный вызов возвращает существующую."""
    deal = await open_deal(session, lead.id)
    if deal is not None:
        return deal
    deal = Deal(
        lead_id=lead.id,
        client_id=lead.client_id,
        title=await title_for(session, lead),
        product_key=lead.product_interest[0] if lead.product_interest else None,
        currency=await default_currency(session),
        owner_user_id=lead.assigned_user_id,
        stage=DealStage.OPEN.value,
    )
    session.add(deal)
    await session.flush()
    await audit.record(
        session,
        actor.actor if actor is not None else audit.Actor.system(),
        "deal.open",
        "deal",
        deal.id,
        after=snapshot(deal),
    )
    return deal


async def apply_lead_outcome(
    session: AsyncSession,
    who: Principal,
    lead: Lead,
    outcome: str,
    cfg: DealsSettings,
    reasons: Sequence[CloseReason] = (),
    *,
    reason_code: str | None = None,
    amount: Decimal | None = None,
) -> Deal | None:
    """Закрытие лида → сделка (в той же транзакции, что и переход стадии лида)."""
    deal = await open_deal(session, lead.id)
    picked = pick_lead_reason(reason_code, reasons) if outcome == DealStage.LOST else None
    plan = plan_lead_outcome(outcome, deal is not None, picked)
    if plan is None:
        return None
    before = snapshot(deal) if deal is not None else None
    if deal is None:
        deal = Deal(
            lead_id=lead.id,
            client_id=lead.client_id,
            title=await title_for(session, lead),
            product_key=lead.product_interest[0] if lead.product_interest else None,
            currency=cfg.currency,
            owner_user_id=lead.assigned_user_id,
        )
        session.add(deal)
    if amount is not None:
        deal.amount = amount
    _set_stage(deal, plan.stage, picked, datetime.now(UTC))
    await session.flush()
    action = f"deal.{plan.stage.value}"
    await audit.record(
        session, who.actor, action, "deal", deal.id, before=before, after=snapshot(deal)
    )
    return deal


async def close_open_deal_lost(
    session: AsyncSession, who: Principal, lead: Lead, reason: str
) -> Deal | None:
    """Открытая сделка лида закрывается отказом с причиной; сделки нет — новой не заводим
    (спам, тест и дубль не должны попадать в аналитику отказов, LH-1)."""
    deal = await open_deal(session, lead.id)
    if deal is None:
        return None
    before = snapshot(deal)
    _set_stage(deal, DealStage.LOST, LostReason(code=None, text=reason), datetime.now(UTC))
    await session.flush()
    await audit.record(
        session, who.actor, "deal.lost", "deal", deal.id, before=before, after=snapshot(deal)
    )
    return deal


async def create(
    session: AsyncSession, who: Principal, body: DealCreate, cfg: DealsSettings
) -> int:
    client_id = body.client_id
    if body.lead_id is not None:
        lead = await session.get(Lead, body.lead_id)
        if lead is None:
            raise NotFoundError("lead not found")
        if client_id is not None and lead.client_id not in (None, client_id):
            raise ValidationFailedError("lead belongs to another client", field="client_id")
        client_id = client_id or lead.client_id
    if client_id is not None and await session.get(Client, client_id) is None:
        raise NotFoundError("client not found")
    await _check_owner(session, body.owner_user_id)
    deal = Deal(
        title=body.title.strip(),
        client_id=client_id,
        lead_id=body.lead_id,
        product_key=body.product_key,
        amount=body.amount,
        currency=body.currency or cfg.currency,
        expected_close_date=body.expected_close_date,
        owner_user_id=body.owner_user_id or who.user_id,
    )
    session.add(deal)
    await session.flush()
    await audit.record(session, who.actor, "deal.create", "deal", deal.id, after=snapshot(deal))
    return deal.id


async def update(
    session: AsyncSession,
    who: Principal,
    deal_id: int,
    body: DealUpdate,
    cfg: DealsSettings,
    reasons: Sequence[CloseReason] = (),
) -> None:
    deal = await session.get(Deal, deal_id)
    if deal is None:
        raise NotFoundError("deal not found")
    fields = body.model_dump(exclude_unset=True)
    if deal.erp_deal_id is not None:
        # Зеркало заявки ERP: название, сумму, валюту, стадию и причину отказа ведёт бэк-офис
        # (приёмник событий перезапишет правку); в CRM — ответственный, срок и продукт (I-26).
        current = {
            "title": deal.title,
            "amount": deal.amount,
            "currency": deal.currency,
            "stage": deal.stage,
            "lost_reason": deal.lost_reason,
        }
        owned = erp_owned_changes(current, fields)
        if owned:
            raise ConflictError(
                "deal is managed by the back office (ERP)",
                reason=Reason.DEAL_OWNED_BY_ERP,
                fields=owned,
            )
    from app.services import team as team_service
    from app.services.lead_acting import OVERRIDE

    may_override = await team_service.holds(session, who.user_id, *OVERRIDE, by_role=True)
    if not may_edit(DealStage(deal.stage), may_override=may_override):
        # Выигранная сделка — финал: сумму, валюту, владельца меняет держатель возможности
        # «распоряжаться чужими обращениями» (аудит P0-3, RESP-3).
        raise await _won_final(session, who)
    before = snapshot(deal)
    if "owner_user_id" in fields:
        await _check_owner(session, fields["owner_user_id"])
    stage = fields.pop("stage", None)
    reason = fields.pop("lost_reason", None)
    for key, value in fields.items():
        if key in REQUIRED_FIELDS and value is None:
            continue  # обязательные поля нельзя очистить — пустое значение = «не менять»
        setattr(deal, key, value.strip() if key == "title" else value)
    if stage is not None and stage != deal.stage:
        target = DealStage(stage)
        if not may_transition(DealStage(deal.stage), target, may_override=may_override):
            raise await _won_final(session, who)
        _set_stage(deal, target, pick_lead_reason(reason, reasons), datetime.now(UTC))
    elif reason is not None and deal.stage == DealStage.LOST:
        picked = pick_lead_reason(reason, reasons)
        deal.lost_reason, deal.lost_reason_code = picked.text, picked.code
    await session.flush()
    await audit.record(
        session, who.actor, "deal.update", "deal", deal.id, before=before, after=snapshot(deal)
    )


async def _won_final(session: AsyncSession, who: Principal) -> ConflictError:
    """Отказ по выигранной сделке с выходом (WAY-OUT): называет держателей «распоряжаться чужими
    обращениями» (по роли, без служебных и без вызывающего), а не просто «нельзя»."""
    from app.schemas.leads import PersonRefOut
    from app.services import team as team_service
    from app.services.lead_acting import OVERRIDE, WHO_CAN_LIMIT

    people = [
        PersonRefOut(id=m.id, name=m.full_name).model_dump()
        for m in await team_service.by_section(session, *OVERRIDE, skip_service=True)
        if m.id != who.user_id
    ]
    return ConflictError(
        "won deal is final", reason=Reason.DEAL_WON_FINAL, who_can=people[:WHO_CAN_LIMIT]
    )


async def _check_owner(session: AsyncSession, user_id: int | None) -> None:
    if user_id is None:
        return
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise ValidationFailedError(
            "choose an active colleague", reason=Reason.INACTIVE_COLLEAGUE, field="owner_user_id"
        )


def _of_partner_lead() -> ColumnElement[bool]:
    """The deal belongs to a lead handed over as a partner candidate (ЛП-1) or handed to a partner
    (LEAD-CLOSE-2): neither a won nor a lost sale."""
    return exists().where(
        Lead.id == Deal.lead_id, Lead.discarded_kind.in_(("partner", "handed_partner"))
    )


def _of_test_client() -> ColumnElement[bool]:
    """ТЕСТ-1: the deal belongs to a test company (ERP mark): not pipeline, not a result."""
    if test_scope.show_all():  # ТЕСТ-2: у сотрудника включено «Показывать тестовые»
        return false()
    return exists().where(Client.id == Deal.client_id, Client.is_test.is_(True))


def _not_counted() -> ColumnElement[bool]:
    return _of_partner_lead() | _of_test_client()


async def summary(
    session: AsyncSession, days: int, now: datetime, tz: str = "Asia/Tashkent"
) -> DealsSummary:
    since = now - timedelta(days=days)
    # A lead handed over as a partner (ЛП-1) is not a lost sale and its deal is not pipeline.
    closed = (Deal.closed_at >= since, ~_not_counted())
    won = await session.execute(
        select(
            Deal.currency,
            func.count(),
            func.coalesce(func.sum(Deal.amount), 0),
            func.count(Deal.amount),
        )
        .where(Deal.stage == DealStage.WON.value, *closed)
        .group_by(Deal.currency)
        .order_by(Deal.currency)
    )
    won_rows = won.all()
    # Одно выражение в SELECT и GROUP BY: два `coalesce(..., "—")` — два разных параметра,
    # и PostgreSQL считает их разными выражениями (GroupingError).
    reason = func.coalesce(Deal.lost_reason, literal_column("'—'")).label("reason")
    lost = await session.execute(
        select(reason, func.count(), func.coalesce(func.sum(Deal.amount), 0))
        .where(Deal.stage == DealStage.LOST.value, *closed)
        .group_by(reason)
        .order_by(func.count().desc())
    )
    lost_rows = lost.all()
    open_count = await session.scalar(
        select(func.count())
        .select_from(Deal)
        .where(Deal.stage == DealStage.OPEN.value, ~_not_counted())
    )
    return DealsSummary(
        days=days,
        won_count=sum(int(r[1]) for r in won_rows),
        won_amounts=[CurrencySum(currency=r[0], amount=Decimal(r[2] or 0)) for r in won_rows],
        won_without_amount=sum(int(r[1]) - int(r[3]) for r in won_rows),
        lost_count=sum(int(r[1]) for r in lost_rows),
        lost_by_reason=[
            ReasonCount(reason=r[0], count=int(r[1]), amount=Decimal(r[2] or 0)) for r in lost_rows
        ],
        open_count=int(open_count or 0),
        daily=await _daily(session, since, now, tz),
    )


async def _daily(session: AsyncSession, since: datetime, now: datetime, tz: str) -> list[DealDay]:
    day = func.date(func.timezone(tz, Deal.closed_at)).label("day")
    rows = await session.execute(
        select(day, Deal.stage, func.count())
        .where(
            Deal.stage.in_((DealStage.WON.value, DealStage.LOST.value)),
            Deal.closed_at >= since,
            ~_not_counted(),
        )
        .group_by(day, Deal.stage)
    )
    counts = {(r[0], r[1]): int(r[2]) for r in rows.all()}
    return fill_days(
        counts, since.astimezone(ZoneInfo(tz)).date(), now.astimezone(ZoneInfo(tz)).date()
    )


def fill_days(counts: dict[tuple[date, str], int], first: date, last: date) -> list[DealDay]:
    """Ряд по дням без пропусков (график не должен «склеивать» дни без сделок)."""
    out = []
    day = first
    while day <= last:
        out.append(
            DealDay(
                day=day,
                won=counts.get((day, DealStage.WON.value), 0),
                lost=counts.get((day, DealStage.LOST.value), 0),
            )
        )
        day += timedelta(days=1)
    return out
