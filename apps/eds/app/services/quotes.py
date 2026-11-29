"""КП на одобрение директором (EDS-03): `erp.quote.ready_for_approval` → маршрут «КП» с чек-листом.

Идемпотентно по (КП, версия): повтор события не открывает второй маршрут. Новая версия после возврата — новое событие
ERP с `version + 1` и новый круг маршрута. Снимок КП хранится в маршруте только для показа и чек-листа; коммерческого
содержания сверх снимка у EDS нет.
"""

from datetime import datetime

import structlog
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.bus.erp_snapshots import QuoteReady
from app.models import ApprovalRoute
from app.schemas.approvals import ApprovalTemplate, RouteStatus
from app.services import approvals, journal, task_notices

log = structlog.get_logger(__name__)


async def _supersede_open(session: AsyncSession, bus: AsyncBus | None, erp_quote_id: int, new_version: int) -> None:
    """Новая версия КП закрывает открытые круги прежних версий: решение по ним — 409 `route_closed`.

    Это не решение директора: события нет, только строка журнала. Круг получает статус `returned` (в контракте нет
    отдельного), текущий шаг — `skipped`, комментарий журнала называет новую версию.
    """
    stale = (
        await session.execute(
            select(ApprovalRoute)
            .where(
                ApprovalRoute.erp_quote_id == erp_quote_id,
                ApprovalRoute.quote_version < new_version,
                ApprovalRoute.status == RouteStatus.OPEN.value,
            )
            .with_for_update()
        )
    ).scalars()
    for route in stale:
        steps = await approvals.load_steps(session, route.id)
        for step in steps:
            if step.status in ("current", "pending"):
                step.status = "skipped"
        route.status, route.current_step, route.closed_at = RouteStatus.RETURNED.value, None, clock.now()
        await task_notices.route_closed(session, bus, route)
        await journal.record(
            session,
            "approval.superseded",
            by=None,
            approval_id=route.id,
            comment=f"заменён версией {new_version}",
            version=route.round,
        )
        log.info(
            "quote_route_superseded", quote=route.quote_number, version=route.quote_version, by_version=new_version
        )


async def open_for_quote(session: AsyncSession, bus: AsyncBus, data: QuoteReady) -> ApprovalRoute | None:
    """Открыть маршрут одобрения КП. При повторе — существующий; `None` — событие устарело (есть версия новее)."""
    quote = data.payload
    same_quote = ApprovalRoute.erp_quote_id == quote.erp_quote_id
    existing = (
        await session.execute(select(ApprovalRoute).where(same_quote, ApprovalRoute.quote_version == quote.version))
    ).scalar_one_or_none()
    if existing is not None:
        log.info("quote_route_exists", quote=quote.number, version=quote.version)
        return existing
    newest = (await session.execute(select(func.max(ApprovalRoute.quote_version)).where(same_quote))).scalar_one()
    if newest is not None and newest > quote.version:
        log.warning("quote_event_stale", quote=quote.number, version=quote.version, newest=newest)
        return None
    await _supersede_open(session, bus, quote.erp_quote_id, quote.version)
    rounds = (await session.execute(select(func.count()).select_from(ApprovalRoute).where(same_quote))).scalar_one()
    fields = {
        "erp_quote_id": quote.erp_quote_id,
        "quote_number": quote.number,
        "quote_version": quote.version,
        "erp_deal_id": data.deal.erp_deal_id,
        "deal_number": data.deal.number,
        "crm_client_id": data.crm_client_id,
        "erp_company_id": data.erp_company_id,
        "eds_letter_id": quote.eds_letter_id,
        "quote_snapshot": quote.model_dump(mode="json", exclude={"eds_letter_id"}),
    }
    return await approvals.open_route(
        session,
        bus,
        template=ApprovalTemplate.QUOTE,
        title=f"{quote.number} v{quote.version} · {data.deal.number}",
        steps=approvals.steps_for(ApprovalTemplate.QUOTE),
        actor_id=None,
        round_no=int(rounds) + 1,
        fields=fields,
    )


async def close_for_lost_deal(
    session: AsyncSession, erp_deal_id: int, *, lost_at: datetime, bus: AsyncBus | None = None
) -> int:
    """Заявка закрыта в ERP (`erp.deal.lost`, ЛХ-2): открытые круги КП по ней снимаются — директору решать нечего.

    Не решение директора: события нет, одна строка журнала на круг; статус `returned`, шаг — `skipped`, как у круга,
    замещённого новой версией. Возвращает число снятых кругов; повтор события ничего не меняет.

    Круг, открытый ПОСЛЕ события (`lost_at` — время события ERP; запоздавшая или переставленная доставка, заявку могли
    вернуть в расчёт и отправить КП заново), не трогается: событие закрыло только то, что было открыто к его моменту.
    """
    open_routes = (
        (
            await session.execute(
                select(ApprovalRoute)
                .where(
                    ApprovalRoute.template == ApprovalTemplate.QUOTE.value,
                    ApprovalRoute.erp_deal_id == erp_deal_id,
                    ApprovalRoute.status == RouteStatus.OPEN.value,
                    ApprovalRoute.created_at <= lost_at,
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for route in open_routes:
        for step in await approvals.load_steps(session, route.id):
            if step.status in ("current", "pending"):
                step.status = "skipped"
        route.status, route.current_step, route.closed_at = RouteStatus.RETURNED.value, None, clock.now()
        await task_notices.route_closed(session, bus, route)
        await journal.record(
            session,
            "approval.withdrawn",
            by=None,
            approval_id=route.id,
            comment="заявка закрыта",
            version=route.round,
        )
        log.info("quote_route_withdrawn", quote=route.quote_number, version=route.quote_version, deal=erp_deal_id)
    return len(open_routes)
