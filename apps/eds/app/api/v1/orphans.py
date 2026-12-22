"""RESP-3b: работа EDS «без ответственного» — поручения отключённых исполнителей, которые вправе перепоручить
вызывающий."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_bus, get_session, require_permission
from app.models import Employee
from app.schemas.letters import OrphanList, StepReassignIn
from app.services import orphans

router = APIRouter(prefix="/api/v1", tags=["letters"])
Session = Annotated[AsyncSession, Depends(get_session)]
Anyone = Annotated[Employee, Depends(require_permission())]
Bus = Annotated[AsyncBus, Depends(get_bus)]


@router.get("/orphans", response_model=OrphanList, operation_id="listOrphans")
async def list_orphans(employee: Anyone, session: Session) -> OrphanList:
    return await orphans.list_for(session, employee)


@router.post(
    "/approvals/{approval_id}/reassign-step",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="reassignApprovalStep",
)
async def reassign_step(
    approval_id: uuid.UUID, body: StepReassignIn, employee: Anyone, session: Session, bus: Bus
) -> None:
    """Передать шаг согласования отключённого (RESP-3b): автор документа или держатель `approvals.decide`."""
    async with session.begin():
        await orphans.reassign_step(
            session, bus, actor_id=employee.crm_user_id, approval_id=approval_id, crm_user_id=body.crm_user_id
        )
