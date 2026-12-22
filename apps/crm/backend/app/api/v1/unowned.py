"""Список «без ответственного» CRM и передача в один шаг (RESP-3b): `/api/v1/unowned`."""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import ContainerDep, require
from app.schemas.unowned import UnownedHandOver, UnownedOut
from app.security.principal import Principal
from app.services import unowned

router = APIRouter(prefix="/api/v1/unowned", tags=["unowned"])

Reader = Annotated[Principal, Depends(require("leads", "read"))]
Writer = Annotated[Principal, Depends(require("leads", "write"))]


@router.get("", response_model=UnownedOut)
async def list_unowned(who: Reader, container: ContainerDep) -> UnownedOut:
    """Лиды, клиенты, открытые сделки и письма «в работе», чей ответственный отключён или служебная
    запись. Видит держатель
    «распоряжаться чужими лидами»; остальным — 403 с тем же `reason`, что у чужого лида."""
    async with container.session_factory() as session:
        found = await unowned.list_unowned(session, who.user_id)
    return UnownedOut(items=found.items, total=found.total, proposed=found.proposed)


@router.post("/hand-over", status_code=status.HTTP_204_NO_CONTENT)
async def hand_over_unowned(body: UnownedHandOver, who: Writer, container: ContainerDep) -> None:
    async with container.session_factory() as session, session.begin():
        await unowned.hand_over_one(session, who.actor, body.kind, body.id, body.to_user_id)
