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

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.models import ApprovalRoute, ApprovalStep, Employee, Instruction, Letter
from app.schemas.letters import LetterStatus
from app.services import journal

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


async def hand_over(session: AsyncSession, leaving: int, receiver: int | None) -> Handed:
    if receiver is None or receiver == leaving or not await receiver_can_act(session, receiver):
        return Handed()
    now = clock.now()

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
            session, "letter.handed_over", by=None, letter_id=letter_id, comment="Адресат отключён", at=now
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
        else:  # у принявшего поручение по этому письму уже есть: строка отключённого отменяется, ответственный — он
            if row.role == "responsible":
                twin.role = "responsible"
            row.status, row.updated_at = CANCELLED, now
            twin.updated_at = now
        await session.flush()
        await journal.record(
            session, "instruction.handed_over", by=None, letter_id=row.letter_id, comment="Исполнитель отключён", at=now
        )
        moved += 1

    steps = (
        (
            await session.execute(
                update(ApprovalStep)
                .where(
                    ApprovalStep.assignee_crm_user_id == leaving,
                    ApprovalStep.status.in_(OPEN_STEP),
                    ApprovalStep.approval_id.in_(
                        select(ApprovalRoute.id).where(
                            ApprovalRoute.status == "open", ApprovalRoute.template != "signing"
                        )
                    ),
                )
                .values(assignee_crm_user_id=receiver)
                .returning(ApprovalStep.approval_id)
            )
        )
        .scalars()
        .all()
    )
    for approval_id in set(steps):
        await journal.record(
            session,
            "approval.handed_over",
            by=None,
            approval_id=approval_id,
            comment="Исполнитель шага отключён",
            at=now,
        )
    return Handed(len(letters), moved, len(steps))
