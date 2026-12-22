"""Передача работы уходящего сотрудника коллеге (ADR-0015), вынесена из `services/users.py`."""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import events as bus_events
from app.domain.errors import ActiveLeadsError, Reason, ValidationFailedError
from app.models.clients import Client
from app.models.deals import Deal
from app.models.inbound_mail import InboundMail
from app.models.leads import Lead
from app.repositories import users as users_repo
from app.security import audit
from app.security.audit import Actor
from app.services import team


async def proposed_receiver(session: AsyncSession, user_id: int) -> int | None:
    """Кого система предлагает вместо отключаемого (RESP-3b): заместителя, если он действует сегодня
    и может вести лиды. Решает тот, кто отключает; без выбора берётся предложение, нет его — объекты
    остаются свободными."""
    from app.services.staff_deputy import acts_for  # staff_deputy → staff_profile → users → здесь

    user = await users_repo.get(session, user_id)
    deputy = None if user is None else user.deputy_user_id
    if deputy is None or not await acts_for(session, deputy, user_id):
        return None
    return deputy if await team.works_leads(session, deputy) else None


async def hand_over_work(
    session: AsyncSession, actor: Actor, user_id: int, to_user_id: int | None
) -> int | None:
    """Всё, что ведёт уходящий, — коллеге (RESP-3b): лиды в работе, клиенты, открытые сделки,
    письма «в работе».
    Коллега — выбранный или предложенный системой (заместитель); без него деактивация с лидами в
    работе запрещена, а
    остальное остаётся свободным и попадает в список «без ответственного». Возвращает принявшего
    (для ERP и EDS) или `None`.
    """
    if to_user_id is None:
        to_user_id = await proposed_receiver(session, user_id)
    leads = list(
        await session.scalars(
            select(Lead.id).where(
                Lead.assigned_user_id == user_id,
                Lead.owner_mode == "human",
                Lead.erased_at.is_(None),
            )
        )
    )
    if to_user_id is None:
        if leads:
            raise ActiveLeadsError("hand over the leads first", count=len(leads))
        # лиды у бота и сделки — в общую очередь
        await _publish(session, actor, await reassign(session, user_id, None), [])
        await hand_over_mail(session, user_id, None)
        return None
    # One target rule for hand over, assign and this transfer: an active person with
    # `crm.leads: full`, never a service account (RESP-1).
    if to_user_id == user_id or not await team.works_leads(session, to_user_id):
        raise ValidationFailedError(
            "choose an active colleague",
            reason=Reason.INACTIVE_COLLEAGUE,
            field="transfer_to_user_id",
        )
    changed_leads = await reassign(session, user_id, to_user_id)
    clients = await session.scalars(
        update(Client)
        .where(Client.owner_user_id == user_id)
        .values(owner_user_id=to_user_id)
        .returning(Client.id)
    )
    await _publish(session, actor, changed_leads, list(clients.all()))
    mail = await hand_over_mail(session, user_id, to_user_id)
    await audit.record(
        session,
        actor,
        "user.hand_over",
        "user",
        user_id,
        after={"to_user_id": to_user_id, "active_leads": leads, "mail": mail},
    )
    return to_user_id


async def hand_over_mail(session: AsyncSession, user_id: int, to_user_id: int | None) -> list[int]:
    """Входящие письма уходящего: «в работе» — коллеге, без коллеги — обратно в «Новые»;
    «регистрируется» (ждёт EDS) —
    коллеге или без исполнителя, статус не меняется. Разобранные письма остаются как есть."""
    held = InboundMail.assignee_id == user_id
    open_states = InboundMail.status.in_(("in_work", "registering"))
    if to_user_id is not None:
        rows = await session.scalars(
            update(InboundMail)
            .where(held, open_states)
            .values(assignee_id=to_user_id, assigned_at=func.now())
            .returning(InboundMail.id)
        )
        return list(rows)
    queued = await session.scalars(
        update(InboundMail)
        .where(held, InboundMail.status == "in_work")
        .values(assignee_id=None, assigned_at=None, status="new")
        .returning(InboundMail.id)
    )
    freed = await session.scalars(
        update(InboundMail)
        .where(held, InboundMail.status == "registering")
        .values(assignee_id=None, assigned_at=None)
        .returning(InboundMail.id)
    )
    return [*queued, *freed]


async def _publish(
    session: AsyncSession, actor: Actor, lead_ids: list[int], client_ids: list[int]
) -> None:
    """Массовая передача меняет ответственного у многих строк одним UPDATE: событие на каждую
    (подписчики применяют снимки; строки перечитываются — массовый UPDATE объекты не обновляет).
    """
    for lead_id in lead_ids:
        lead = await session.get(Lead, lead_id, populate_existing=True)
        if lead is not None:
            await bus_events.lead_updated(session, lead, actor, ["assigned_user"])
    for client_id in client_ids:
        client = await session.get(Client, client_id, populate_existing=True)
        if client is not None:
            await bus_events.client_updated(session, client, actor, ["owner"])


async def reassign(session: AsyncSession, user_id: int, to_user_id: int | None) -> list[int]:
    """Все лиды с ответственным (и у бота — клиенты после сделки) и открытые сделки.

    Возвращает id переданных лидов — по ним вызывающий публикует события.
    """
    moved = await session.scalars(
        update(Lead)
        .where(Lead.assigned_user_id == user_id, Lead.erased_at.is_(None))
        .values(assigned_user_id=to_user_id)
        .returning(Lead.id)
    )
    lead_ids = list(moved.all())
    await session.execute(
        update(Deal)
        .where(Deal.owner_user_id == user_id, Deal.stage == "open")
        .values(owner_user_id=to_user_id)
    )
    return lead_ids
