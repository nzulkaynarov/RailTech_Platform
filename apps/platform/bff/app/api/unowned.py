"""«Без ответственного» (RESP-3b, tag `dashboard`): список и передача в один шаг."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, status

from app import unowned
from app.deps import Authed, require
from app.schemas_unowned import (
    UnownedCloseIn,
    UnownedHandOverIn,
    UnownedHandOverOut,
    UnownedList,
    UnownedRefusal,
)

router = APIRouter(tags=["dashboard"])
Reader = Annotated[Authed, Depends(require("dashboard.queue", "read"))]


@router.get("/unowned", response_model=UnownedList, operation_id="listUnowned")
async def list_unowned(authed: Reader) -> UnownedList:
    return await unowned.collect(authed.call)


@router.post(
    "/unowned/hand-over", response_model=UnownedHandOverOut, operation_id="handOverUnowned"
)
async def hand_over(
    authed: Reader, body: Annotated[UnownedHandOverIn, Body()]
) -> UnownedHandOverOut:
    handed, refused = await unowned.hand_over_many(authed.call, body.keys, body.to_user_id)
    return UnownedHandOverOut(
        handed=handed, refused=[UnownedRefusal(key=key, code=code) for key, code in refused]
    )


@router.post("/unowned/close", status_code=status.HTTP_204_NO_CONTENT, operation_id="closeUnowned")
async def close(authed: Reader, body: Annotated[UnownedCloseIn, Body()]) -> None:
    await unowned.close_instruction(authed.call, body.key, body.reason)
