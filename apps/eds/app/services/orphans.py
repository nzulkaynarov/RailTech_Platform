"""RESP-3b: работа EDS «без ответственного» — поручения «в работе», чей исполнитель не может действовать.

Видит и перепоручает тот, кто вправе (`instructions.may_manage_orphan`): автор резолюции письма и держатель
`letters.resolve`. Исполнитель не может действовать: отключён, служебная запись или нет в проекции."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Employee, Instruction, Letter
from app.schemas.common import PersonRef
from app.schemas.letters import OrphanItem, OrphanList
from app.security.permissions import EdsPermission as P
from app.services import instructions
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
    return OrphanList(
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
        ]
    )
