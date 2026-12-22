"""RESP-3b: сотрудника отключили в CRM — его работа в EDS переходит принявшему (программа RESPONSIBLE).

CRM называет принявшего в `identity.user.deactivated` (`transfer_to_crm_user_id`): выбрал отключающий или предложила
система
(заместитель). Здесь переходит то, что ведёт человек:

- письма, ждущие резолюции, где он адресат;
- поручения «в работе» (исполнитель и соисполнитель): строка `instructions` — принявшему; если у принявшего уже есть
  поручение по тому же письму, строка отключённого отменяется, а роль ответственного сохраняется у принявшего;
- шаги маршрутов согласования (служебки, визы), назначенные ему лично; подпись и оплата идут по полномочиям (реестр
подписи)
  и сюда не входят.

Без принявшего ничего не меняется: поручения и шаги остаются «без ответственного» (`orphans.py`) — их закрывает и
перепоручает тот, у кого есть право (`instructions.reassign`, `instructions.cancel_orphan`). Повтор события безопасен.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.models import ApprovalRoute, ApprovalStep, Document, Employee, Instruction, Letter
from app.schemas.letters import LetterStatus
from app.security.permissions import EdsPermission as P
from app.services import journal
from app.services.people import holds_permission

IN_WORK = "in_work"
CANCELLED = "cancelled"
OPEN_STEP = ("pending", "current")


@dataclass(frozen=True)
class Handed:
    letters: int = 0
    instructions: int = 0
    steps: int = 0


async def receiver_can_act(session: AsyncSession, crm_user_id: int | None) -> bool:
    """Принявший — действующий сотрудник, не служебная запись."""
    if crm_user_id is None:
        return False
    row = await session.get(Employee, crm_user_id)
    return row is not None and row.is_active and not row.is_service


async def _name(session: AsyncSession, crm_user_id: int) -> str:
    row = await session.get(Employee, crm_user_id)
    return (row.full_name if row is not None else "") or f"#{crm_user_id}"


async def notice_object(session: AsyncSession, route: ApprovalRoute) -> dict[str, Any]:
    """Объект уведомления о шаге: документ EDS (служебка, заявление, отчёт) или маршрут КП/подписи."""
    if route.document_id is not None:
        document = await session.get(Document, route.document_id)
        if document is not None:
            return {"document": document}
    return {"approval": {"eds_approval_id": str(route.id), "template": route.template, "number": route.title[:64]}}


async def hand_over(
    session: AsyncSession,
    leaving: int,
    receiver: int | None,
    bus: AsyncBus | None = None,
    *,
    stale: bool = False,
) -> Handed:
    """`stale` — событие старше текущего состояния сотрудника (его уже включили заново): ничего не передаётся."""
    if stale or receiver is None or receiver == leaving or not await receiver_can_act(session, receiver):
        return Handed()
    now = clock.now()
    who = f"{await _name(session, leaving)} → {await _name(session, receiver)}"

    letters = (
        (
            await session.execute(
                update(Letter)
                .where(Letter.addressee_crm_user_id == leaving, Letter.status == LetterStatus.AWAITING_RESOLUTION.value)
                .values(addressee_crm_user_id=receiver)
                .returning(Letter.id)
            )
        )
        .scalars()
        .all()
    )
    for letter_id in letters:
        await journal.record(
            session, "letter.handed_over", by=None, letter_id=letter_id, comment=f"Адресат отключён: {who}", at=now
        )

    moved = 0
    rows = (
        (
            await session.execute(
                select(Instruction)
                .where(Instruction.crm_user_id == leaving, Instruction.status == IN_WORK)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        twin = (
            await session.execute(
                select(Instruction).where(Instruction.letter_id == row.letter_id, Instruction.crm_user_id == receiver)
            )
        ).scalar_one_or_none()
        if twin is None:
            row.crm_user_id, row.updated_at = receiver, now
        else:
            # у принявшего поручение по этому письму уже есть: строка отключённого снимается; ответственный — принявший
            if row.role == "responsible":
                twin.role = "responsible"
            row.status, row.updated_at = CANCELLED, now
            if twin.status == IN_WORK:
                twin.updated_at = now
        await session.flush()
        await journal.record(
            session,
            "instruction.handed_over",
            by=None,
            letter_id=row.letter_id,
            comment=f"Исполнитель отключён: {who}",
            at=now,
        )
        moved += 1
        if twin is not None and twin.status != IN_WORK and bus is not None:
            # принявший свою часть уже исполнил: открытых поручений могло не остаться — письмо закрывается как обычно
            from app.services import instructions

            letter = await session.get(Letter, row.letter_id)
            if letter is not None:
                await instructions._finish_if_done(session, bus, letter, None)

    steps_moved = 0
    handed_routes: list[uuid.UUID] = []
    can_approve = await holds_permission(session, receiver, P.MEMOS_APPROVE.value)
    candidates = (
        await session.execute(
            select(ApprovalStep, ApprovalRoute)
            .join(ApprovalRoute, ApprovalRoute.id == ApprovalStep.approval_id)
            .where(
                ApprovalStep.assignee_crm_user_id == leaving,
                ApprovalStep.status.in_(OPEN_STEP),
                ApprovalRoute.status == "open",
                ApprovalRoute.template != "signing",  # подпись идёт по полномочиям и не передаётся никогда
            )
            .with_for_update(of=ApprovalStep)
        )
    ).all()
    for step, route in candidates:
        author = None
        if route.document_id is not None:
            document = await session.get(Document, route.document_id)
            author = document.author_crm_user_id if document is not None else None
        # шаг переходит тому, кто вправе решать этот шаг и не автор документа; иначе остаётся на отключённом и виден
        # в «Без ответственного» (`orphans`, `approvals.reassign_step`)
        if not can_approve or receiver == author:
            continue
        step.assignee_crm_user_id = receiver
        steps_moved += 1
        handed_routes.append(route.id)
        await journal.record(
            session,
            "approval.handed_over",
            by=None,
            approval_id=route.id,
            comment=f"Исполнитель шага отключён: {who}",
            at=now,
        )
    if bus is not None and (letters or moved):
        # одно уведомление принявшему на всю передачу (письма, поручения, визы), а не по строке (RESP-3b)
        from app.services import instructions

        anchor_id = letters[0] if letters else rows[0].letter_id
        anchor = await session.get(Letter, anchor_id)
        if anchor is not None:
            await instructions.notify(
                session,
                bus,
                letter=anchor,
                kind="instruction_assigned",
                key=f"handover:{leaving}:{receiver}:{int(now.timestamp() * 1000)}",
                recipients=[receiver],
                title="Вам передали дела отключённого сотрудника",
                subtitle=f"Писем: {len(letters)}, поручений: {moved}, виз: {steps_moved}",
                actor_id=None,
            )
    if bus is not None and steps_moved and not (letters or moved):
        # получил только визы — уведомление тоже одно (письма и поручения идут одним уведомлением выше)
        from app.services import document_notices

        first_route = await session.get(ApprovalRoute, handed_routes[0])
        if first_route is not None:
            await document_notices.publish_notice(
                session,
                bus,
                kind="approve_memo",
                key=f"handover:{leaving}:{receiver}:{int(now.timestamp() * 1000)}",
                recipients=[receiver],
                title="Вам передали шаги согласования отключённого сотрудника",
                subtitle=f"Шагов: {steps_moved}",
                actor_id=None,
                **await notice_object(session, first_route),
            )
    return Handed(len(letters), moved, steps_moved)
