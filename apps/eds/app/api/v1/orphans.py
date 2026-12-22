"""RESP-3b: работа EDS «без ответственного» — поручения отключённых исполнителей, которые вправе перепоручить
вызывающий."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session, require_permission
from app.models import Employee
from app.schemas.letters import OrphanList
from app.services import orphans

router = APIRouter(tags=["letters"])
Session = Annotated[AsyncSession, Depends(get_session)]
Anyone = Annotated[Employee, Depends(require_permission())]


@router.get("/orphans", response_model=OrphanList, operation_id="listOrphans")
async def list_orphans(employee: Anyone, session: Session) -> OrphanList:
    return await orphans.list_for(session, employee)
