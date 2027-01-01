"""Движок маршрутов согласования (runbook волны 12 §2.5; eds.yaml, тег `approvals`).

Маршрут — один круг: упорядоченные шаги «кто решает» (конкретный сотрудник или любой с правом). Шаблоны v1:
служебная записка — директор (`memos.approve`), затем бухгалтер (`payments.confirm`), если указана сумма;
КП — директор (`approvals.decide`) с чек-листом; заявление и отчёт — директор. Решения `approve`, `return`
(автор правит и отправляет снова — новый круг и новая версия документа), `reject`. Каждое решение — строка журнала и
событие `approval.decided`; открытие — `approval.requested`. Маршрут не знает коммерческого содержания: данные КП —
снимок из события, только для показа.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.errors import conflict, forbidden_reason, not_found, replacement_ended
from app.models import ApprovalRoute, ApprovalStep, Document, Employee
from app.schemas.approvals import ApprovalTemplate, Decision, DecisionIn, RouteStatus
from app.security.permissions import EdsPermission as P
from app.services import access, checklist, document_notices, document_state, events, journal, numbering, task_notices
from app.services.people import load_directory

DIRECTOR = "Директор"
ACCOUNTANT = "Бухгалтер"
_STEP_STATUS = {Decision.APPROVE: "approved", Decision.RETURN: "returned", Decision.REJECT: "rejected"}
_ROUTE_STATUS = {
    Decision.APPROVE: RouteStatus.APPROVED,
    Decision.RETURN: RouteStatus.RETURNED,
    Decision.REJECT: RouteStatus.REJECTED,
}


@dataclass(frozen=True)
class StepSpec:
    """Шаг шаблона: ровно одно из `crm_user_id` и `permission`."""

    label: str
    crm_user_id: int | None = None
    permission: str | None = None


def steps_for(template: ApprovalTemplate, *, addressee: int | None = None, with_amount: bool = False) -> list[StepSpec]:
    """Шаги шаблона v1. `addressee` — конкретный адресат вместо «любого с правом» первого шага."""
    if template is ApprovalTemplate.QUOTE:
        return [StepSpec(DIRECTOR, permission=P.APPROVALS_DECIDE.value)]
    director = (
        StepSpec(DIRECTOR, crm_user_id=addressee) if addressee else StepSpec(DIRECTOR, permission=P.MEMOS_APPROVE.value)
    )
    if template is ApprovalTemplate.MEMO and with_amount:
        return [director, StepSpec(ACCOUNTANT, permission=P.PAYMENTS_CONFIRM.value)]
    return [director]


def assignee_dict(step: ApprovalStep | StepSpec) -> dict[str, Any]:
    if isinstance(step, ApprovalStep):
        return {"crm_user_id": step.assignee_crm_user_id, "permission": step.assignee_permission}
    return {"crm_user_id": step.crm_user_id, "permission": step.permission}


async def may_decide(session: AsyncSession, employee: Employee, route_id: uuid.UUID, step_index: int) -> bool:
    """Шаг ждёт сотрудника и разделение обязанностей не мешает (`access.step_open_to`)."""
    found = await session.execute(
        select(ApprovalStep.index)
        .join(ApprovalRoute, ApprovalRoute.id == ApprovalStep.approval_id)
        .where(ApprovalStep.approval_id == route_id, ApprovalStep.index == step_index, access.step_open_to(employee))
    )
    return found.scalar_one_or_none() is not None


async def load_steps(session: AsyncSession, route_id: uuid.UUID) -> list[ApprovalStep]:
    rows = await session.execute(
        select(ApprovalStep).where(ApprovalStep.approval_id == route_id).order_by(ApprovalStep.index)
    )
    return list(rows.scalars().all())


def object_ref(route: ApprovalRoute, document: Document | None) -> dict[str, Any]:
    """`ApprovalObject` события: документ EDS или КП ERP (коммерческое содержание остаётся в ERP)."""
    if route.template == ApprovalTemplate.QUOTE.value:
        return {
            "kind": "quote",
            "erp_quote_id": route.erp_quote_id,
            "quote_number": route.quote_number,
            "quote_version": route.quote_version,
            "erp_deal_id": route.erp_deal_id,
            "deal_number": route.deal_number,
        }
    if document is None or document.number is None:
        raise RuntimeError("маршрут документа открывается только для документа с номером реестра")
    return {"kind": route.template, "eds_document_id": str(document.id), "number": document.number}


def approval_ref(route: ApprovalRoute, document: Document | None) -> dict[str, Any]:
    return {
        "eds_approval_id": str(route.id),
        "template": route.template,
        "object": object_ref(route, document),
        "title": route.title,
    }


def _subject(route: ApprovalRoute, document: Document | None) -> str:
    return (route.quote_number if document is None else document.number) or str(route.id)


async def open_route(
    session: AsyncSession,
    bus: AsyncBus,
    *,
    template: ApprovalTemplate,
    title: str,
    steps: list[StepSpec],
    actor_id: int | None,
    round_no: int = 1,
    document: Document | None = None,
    fields: dict[str, Any] | None = None,
) -> ApprovalRoute:
    """Открыть круг: маршрут, шаги (первый — текущий), журнал и `approval.requested` — в транзакции вызывающего."""
    route = ApprovalRoute(
        id=uuid.uuid4(),
        template=template.value,
        title=title[:300],
        status=RouteStatus.OPEN.value,
        round=round_no,
        current_step=1,
        document_id=document.id if document else None,
        created_at=clock.now(),
        **(fields or {}),
    )
    session.add(route)
    await session.flush()
    for index, spec in enumerate(steps, start=1):
        session.add(
            ApprovalStep(
                approval_id=route.id,
                index=index,
                label=spec.label,
                assignee_crm_user_id=spec.crm_user_id,
                assignee_permission=spec.permission,
                status="current" if index == 1 else "pending",
            )
        )
    await session.flush()
    await journal.record(
        session,
        "approval.requested",
        by=actor_id,
        approval_id=route.id,
        document_id=route.document_id,
        version=round_no,
    )
    first = await session.scalar(
        select(ApprovalStep).where(ApprovalStep.approval_id == route.id, ApprovalStep.index == 1)
    )
    if first is not None:  # ГЛ-2: первый шаг пришёл к сотруднику — сигнал в колокольчик и Telegram
        await task_notices.step_arrived(session, bus, route, document, first, actor_id=actor_id)
    if template is ApprovalTemplate.SIGNING:  # итог подписи — событие `signing.decided`, не `approval.*`
        return route
    data = {
        "approval": approval_ref(route, document),
        "step": {"index": 1, "assignee": assignee_dict(steps[0])},
        "actor": events.actor(actor_id),
    }
    await events.publish(bus, session, "approval.requested", data, subject=_subject(route, document))
    return route


async def get_for_decision(session: AsyncSession, route_id: uuid.UUID) -> ApprovalRoute:
    stmt = select(ApprovalRoute).where(ApprovalRoute.id == route_id).with_for_update()
    route = (await session.execute(stmt)).scalar_one_or_none()
    if route is None:
        raise not_found("Маршрут не найден.")
    return route


async def decide(
    session: AsyncSession, bus: AsyncBus, *, employee: Employee, route_id: uuid.UUID, body: DecisionIn
) -> ApprovalRoute:
    """Решение на текущем шаге. Порядок отказов: не виден → 404; закрыт → 409 `route_closed`; не ваш шаг → 403
    `not_your_step`; красная блокирующая строка чек-листа КП (визы, маржа) → 409 `checklist_not_green` (проверка на
    сервере). Красная строка «срок» — предупреждение: одобрение проходит с отметкой `approved_late` (C1-G-1)."""
    route = await get_for_decision(session, route_id)
    if (holder := await access.ended_replacement(session, employee, route.id)) is not None:
        raise replacement_ended(holder.full_name)
    from app.services import (
        commercial_signing,  # взаимная зависимость: шаг подписи закрывается через `complete_step`
    )

    # SIGN-DEPUTY-3: the replaced signer takes the signature that sits with their deputy
    handed = await commercial_signing.held_by(session, route, employee)
    if handed is None and not await access.can_view_route(session, employee, route.id):
        raise not_found("Маршрут не найден.")
    if route.status != RouteStatus.OPEN.value:
        words = "Маршрут уже завершён."
        if route.template == ApprovalTemplate.SIGNING.value and route.status == RouteStatus.APPROVED.value:
            signed = next(s for s in await load_steps(session, route.id) if s.assignee_permission is None)
            directory = await load_directory(session, [signed.decided_by])
            words = f"Документ уже подписал {directory.name(signed.decided_by or 0)}."
        raise conflict("route_closed", words, status=route.status)
    steps = await load_steps(session, route.id)
    current = next(s for s in steps if s.index == route.current_step)
    taken = handed is not None and current.assignee_permission is None
    if not taken and not await may_decide(session, employee, route.id, current.index):
        raise forbidden_reason("not_your_step", "Сейчас решение за другим сотрудником.")
    acting = await access.acting_on_behalf(
        session,
        employee,
        owner=current.assignee_crm_user_id,
        permission=current.assignee_permission,
        template=route.template,
    )
    on_behalf = acting.on_behalf_of.crm_user_id if acting.on_behalf_of else None
    if is_payment_step(route, current) and body.decision is Decision.APPROVE:
        # Деньги записывает «Оплачено» (дата, сумма, платёжка), а не голое «согласовано» (D2-4, SPEC-v3 §3.2 п. 5).
        raise conflict(
            "payment_required",
            "Оплату записки фиксирует действие «Оплачено»: дата, сумма и платёжка.",
        )
    late: str | None = None
    if route.template == ApprovalTemplate.QUOTE.value and body.decision is Decision.APPROVE:
        late = await _require_green(session, route)
    if route.template == ApprovalTemplate.SIGNING.value:
        return await commercial_signing.decide(session, bus, employee, route, steps, current, body)
    return await _apply(session, bus, employee, route, steps, current, body, late=late, on_behalf=on_behalf)


def is_payment_step(route: ApprovalRoute, step: ApprovalStep) -> bool:
    """Шаг «Бухгалтер» служебной записки с суммой: его закрывает `services.payments.pay`, не обычное решение."""
    return route.template == ApprovalTemplate.MEMO.value and step.assignee_permission == P.PAYMENTS_CONFIRM.value


async def complete_step(
    session: AsyncSession,
    bus: AsyncBus,
    employee: Employee,
    route: ApprovalRoute,
    steps: list[ApprovalStep],
    current: ApprovalStep,
    body: DecisionIn,
    *,
    on_behalf: int | None = None,
) -> ApprovalRoute:
    """Закрыть текущий шаг решением другой операции (оплата записки, виза): журнал, события, статус — как у решения."""
    return await _apply(session, bus, employee, route, steps, current, body, on_behalf=on_behalf)


async def _require_green(session: AsyncSession, route: ApprovalRoute) -> str | None:
    """Блокирующие строки зелёные, иначе 409; возвращает значение красной строки «срок» (одобрение с опозданием)."""
    items = checklist.build(route.quote_snapshot or {}, await checklist.resolution_threshold(session, route))
    failed = checklist.failed_blocking(items)
    if failed:
        raise conflict("checklist_not_green", "Чек-лист КП не выполнен: одобрение недоступно.", failed=failed)
    overdue = checklist.late(items)
    return None if overdue is None else overdue.value or ""


async def _apply(
    session: AsyncSession,
    bus: AsyncBus,
    employee: Employee,
    route: ApprovalRoute,
    steps: list[ApprovalStep],
    current: ApprovalStep,
    body: DecisionIn,
    *,
    late: str | None = None,
    on_behalf: int | None = None,
) -> ApprovalRoute:
    """`late` — значение красной строки «срок», если КП одобряется с опозданием (только для `approve` КП);
    `on_behalf` — замещаемый (СЦ-9 P11): в журнале решение заместителя «за» него."""
    now = clock.now()
    decision = body.decision
    current.status, current.decided_by, current.decided_at, current.comment = (
        _STEP_STATUS[decision],
        employee.crm_user_id,
        now,
        body.comment,
    )
    following = next((s for s in steps if s.index > current.index), None)
    if decision is Decision.APPROVE and following is not None:
        following.status, route.current_step = "current", following.index
        route_status = RouteStatus.OPEN
    else:
        route_status = _ROUTE_STATUS[decision]
        route.status, route.current_step, route.closed_at = route_status.value, None, now
    channels = [c.value for c in body.channels] if body.channels is not None else None
    if route.template == ApprovalTemplate.QUOTE.value and route_status is RouteStatus.APPROVED:
        route.outgoing_number = await numbering.allocate(session, numbering.NumberKind.OUTGOING, now)
        route.channels = channels
        route.approved_late = late is not None
    document = None
    if route.document_id is not None:
        document = (
            await session.execute(select(Document).where(Document.id == route.document_id).with_for_update())
        ).scalar_one()
    await journal.record(
        session,
        "approval.decided",
        by=employee.crm_user_id,
        approval_id=route.id,
        document_id=route.document_id,
        comment=body.comment,
        version=route.round,
        on_behalf_of=on_behalf,
    )
    if route.approved_late:
        await journal.record(
            session,
            "approval.approved_late",
            by=employee.crm_user_id,
            approval_id=route.id,
            comment=f"Одобрено с опозданием: {late}",
            version=route.round,
        )
    await task_notices.step_resolved(
        session, bus, route, steps, current, closed=route_status is not RouteStatus.OPEN, actor_id=employee.crm_user_id
    )
    if route.template != ApprovalTemplate.SIGNING.value:
        await _publish_decided(session, bus, employee, route, document, current, body, route_status, now)
    if route_status is RouteStatus.OPEN and following is not None:  # ГЛ-2: следующий шаг пришёл к сотруднику
        await task_notices.step_arrived(session, bus, route, document, following, actor_id=employee.crm_user_id)
    if route_status is RouteStatus.OPEN and following is not None and route.template != ApprovalTemplate.SIGNING.value:
        # Маршрут подписи (ADR-0025: визы, затем «Подписать») `approval.*` не публикует: итог — `signing.decided`.
        await _publish_step_requested(session, bus, employee, route, document, following)
    if document is not None:  # статус документа и архив — после решения: события идут в порядке причин
        await document_state.apply_decision(
            session,
            bus,
            document,
            decision=decision,
            last_step=following is None,
            payment_step=current.assignee_permission == P.PAYMENTS_CONFIRM.value,
            next_is_payment=following is not None and following.assignee_permission == P.PAYMENTS_CONFIRM.value,
            actor_id=employee.crm_user_id,
        )
        await document_notices.memo_decided(
            session, bus, document, round_=route.round, comment=body.comment, actor_id=employee.crm_user_id
        )
        if decision is Decision.RETURN:  # ГЛ-2: автору — «Доработать» (строка очереди остаётся, сигнал — в колокольчик)
            await task_notices.returned_to_author(
                session, bus, route, document, comment=body.comment, actor_id=employee.crm_user_id
            )
    return route


async def _publish_step_requested(
    session: AsyncSession,
    bus: AsyncBus,
    employee: Employee,
    route: ApprovalRoute,
    document: Document | None,
    step: ApprovalStep,
) -> None:
    """Следующий шаг стал текущим: `approval.requested` с номером этого шага (бухгалтер после директора)."""
    await journal.record(
        session,
        "approval.requested",
        by=employee.crm_user_id,
        approval_id=route.id,
        document_id=route.document_id,
        comment=f"шаг {step.index}: {step.label}",
        version=route.round,
    )
    data = {
        "approval": approval_ref(route, document),
        "step": {"index": step.index, "assignee": assignee_dict(step)},
        "actor": events.actor(employee.crm_user_id),
    }
    await events.publish(bus, session, "approval.requested", data, subject=_subject(route, document))


async def _publish_decided(
    session: AsyncSession,
    bus: AsyncBus,
    employee: Employee,
    route: ApprovalRoute,
    document: Document | None,
    step: ApprovalStep,
    body: DecisionIn,
    route_status: RouteStatus,
    decided_at: datetime,
) -> None:
    directory = await load_directory(session, [employee.crm_user_id])
    data: dict[str, Any] = {
        "approval": approval_ref(route, document),
        "step": {"index": step.index, "assignee": assignee_dict(step)},
        "decision": body.decision.value,
        "comment": body.comment,
        "decided_by": directory.person(employee.crm_user_id).model_dump(),
        "decided_at": decided_at.isoformat(),
        "route_status": route_status.value,
        "outgoing_number": route.outgoing_number,
        "actor": events.actor(employee.crm_user_id),
    }
    if route.channels is not None and route.outgoing_number is not None:
        data["channels"] = route.channels
    if route.approved_late:
        data["approved_late"] = True
    await events.publish(bus, session, "approval.decided", data, subject=_subject(route, document))
