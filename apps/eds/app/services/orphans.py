"""RESP-3b: работа EDS «без ответственного» — поручения «в работе», чей исполнитель не может действовать.

Видит и перепоручает тот, кто вправе (`instructions.may_manage_orphan`): автор резолюции письма и держатель
`letters.resolve`. Исполнитель не может действовать: отключён, служебная запись или нет в проекции."""

import uuid

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.errors import forbidden_reason, invalid_fields
from app.models import ApprovalRoute, ApprovalStep, Document, Employee, Instruction, Letter
from app.schemas.common import PersonRef
from app.schemas.letters import OrphanItem, OrphanList, OrphanStepItem
from app.security.permissions import EdsPermission as P
from app.services import access, document_notices, instructions, journal, user_handover
from app.services.people import holds_permission

LIMIT = 200


async def list_for(session: AsyncSession, employee: Employee) -> OrphanList:
    holder = await holds_permission(session, employee.crm_user_id, P.LETTERS_RESOLVE.value)
    gone = (
        select(Employee.crm_user_id)
        .where(Employee.is_active.is_(True), Employee.is_service.is_(False))
        .scalar_subquery()
    )
    stmt = (
        select(Instruction, Letter, Employee.full_name)
        .join(Letter, Letter.id == Instruction.letter_id)
        .outerjoin(Employee, Employee.crm_user_id == Instruction.crm_user_id)
        .where(Instruction.status == instructions.IN_WORK, Instruction.crm_user_id.not_in(gone))
        .order_by(Instruction.due, Instruction.created_at)
        .limit(LIMIT)
    )
    if not holder:
        stmt = stmt.where(Letter.resolution_decided_by == employee.crm_user_id)
    rows = (await session.execute(stmt)).all()
    steps = await _steps_for(session, employee)
    return OrphanList(
        steps=steps,
        items=[
            OrphanItem(
                id=ins.id,
                letter_id=letter.id,
                letter_number=letter.number,
                subject=letter.subject,
                due=ins.due,
                text=ins.text,
                role=ins.role,
                person=PersonRef(crm_user_id=ins.crm_user_id, full_name=name or ""),
            )
            for ins, letter, name in rows
        ],
    )


async def _may_manage_step(session: AsyncSession, actor: int, route: ApprovalRoute) -> bool:
    author = None
    if route.document_id is not None:
        document = await session.get(Document, route.document_id)
        author = document.author_crm_user_id if document is not None else None
    return author == actor or await holds_permission(session, actor, P.APPROVALS_DECIDE.value)


async def _steps_for(session: AsyncSession, employee: Employee) -> list[OrphanStepItem]:
    """Шаги согласования, назначенные лично отключённому (подпись не в счёт: идёт по полномочиям)."""
    gone = (
        select(Employee.crm_user_id)
        .where(Employee.is_active.is_(True), Employee.is_service.is_(False))
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(ApprovalRoute, ApprovalStep, Employee.full_name, Document.author_crm_user_id, Document.number)
            .join(ApprovalStep, ApprovalStep.approval_id == ApprovalRoute.id)
            .outerjoin(Employee, Employee.crm_user_id == ApprovalStep.assignee_crm_user_id)
            .outerjoin(Document, Document.id == ApprovalRoute.document_id)
            .where(
                ApprovalRoute.status == "open",
                ApprovalRoute.template != "signing",
                ApprovalStep.status.in_(("pending", "current")),
                ApprovalStep.assignee_crm_user_id.is_not(None),
                ApprovalStep.assignee_crm_user_id.not_in(gone),
            )
            .order_by(ApprovalRoute.created_at)
            .limit(LIMIT)
        )
    ).all()
    holder = await holds_permission(session, employee.crm_user_id, P.APPROVALS_DECIDE.value)
    mine = [row for row in rows if holder or row[3] == employee.crm_user_id]
    # the rule of the route card itself; a separate query so its subqueries are not correlated to this join
    openable = set(
        await session.scalars(
            select(ApprovalRoute.id).where(
                ApprovalRoute.id.in_([route.id for route, *_ in mine]), access.route_visible(employee)
            )
        )
    )
    # the document is visible wider than its route (registry readers), again by the rule of its own card
    readable = set(
        await session.scalars(
            select(Document.id).where(
                Document.id.in_([route.document_id for route, *_ in mine if route.document_id]),
                access.document_visible(employee),
            )
        )
    )
    return [
        OrphanStepItem(
            id=route.id,
            document_id=route.document_id,
            can_open=route.id in openable,
            document_visible=route.document_id in readable,
            # the route title carries the subject: only for those to whom the document is open
            title=route.title if route.document_id is None or route.document_id in readable else number or "",
            label=step.label,
            person=PersonRef(crm_user_id=step.assignee_crm_user_id or 0, full_name=name or ""),
        )
        for route, step, name, _, number in mine
    ]


async def reassign_step(
    session: AsyncSession, bus: AsyncBus, *, actor_id: int, approval_id: uuid.UUID, crm_user_id: int
) -> None:
    """Передать шаг отключённого: тому, кто вправе согласовывать (`memos.approve`), действует и не автор документа."""
    route = await session.get(ApprovalRoute, approval_id, with_for_update=True)
    if route is None or route.status != "open" or route.template == "signing":
        raise invalid_fields("Шаг нельзя передать.", approval_id="not_reassignable")
    if not await _may_manage_step(session, actor_id, route):
        raise forbidden_reason(
            "not_orphan_manager",
            "Передать шаг отключённого может автор документа или держатель «Решений по согласованию».",
        )
    step = (
        (
            await session.execute(
                select(ApprovalStep)
                .where(ApprovalStep.approval_id == route.id, ApprovalStep.status.in_(("pending", "current")))
                .where(ApprovalStep.assignee_crm_user_id.is_not(None))
                # только шаг отключённого, служебной записи или того, кого нет в проекции: действующий свой не теряет
                .where(
                    ApprovalStep.assignee_crm_user_id.not_in(
                        select(Employee.crm_user_id).where(Employee.is_active.is_(True), Employee.is_service.is_(False))
                    )
                )
                .order_by(ApprovalStep.index)
                .with_for_update()
            )
        )
        .scalars()
        .first()
    )
    if step is None or step.assignee_crm_user_id is None:
        # шаги есть, но все — у действующих: передавать нечего
        raise invalid_fields("Исполнитель шага действует.", approval_id="executor_active")
    before = step.assignee_crm_user_id
    holder = await session.get(Employee, before)
    receiver = await session.get(Employee, crm_user_id)
    if receiver is None or not receiver.is_active or receiver.is_service:
        raise invalid_fields("Сотрудник не найден или отключён.", crm_user_id="not_active_employee")
    author = None
    if route.document_id is not None:
        document = await session.get(Document, route.document_id)
        author = document.author_crm_user_id if document is not None else None
    if crm_user_id == author or not await holds_permission(session, crm_user_id, P.MEMOS_APPROVE.value):
        raise invalid_fields("Сотрудник не может согласовывать этот шаг.", crm_user_id="cannot_approve")
    step.assignee_crm_user_id = crm_user_id
    await journal.record(
        session,
        "approval.reassigned",
        by=actor_id,
        approval_id=route.id,
        comment=f"{holder.full_name if holder else before} → {receiver.full_name}",
    )
    await document_notices.publish_notice(
        session,
        bus,
        kind="approve_memo",
        key=f"handover-step:{route.id}:{crm_user_id}:{int(clock.now().timestamp() * 1000)}",
        recipients=[crm_user_id],
        title="Вам передали шаг согласования",
        subtitle=route.title,
        actor_id=actor_id,
        **await user_handover.notice_object(session, route),
    )
