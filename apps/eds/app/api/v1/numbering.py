"""Обозначения номеров реестра (`/api/v1/numbering-labels`, eds.yaml; задача «Н»): только чтение копии настройки — для
образца на экране. Настройку пишет ERP (SET-01), копию обновляет событие `erp.numbering.updated`."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session, require_permission
from app.models import Employee
from app.schemas.numbering import NumberLabelItem, NumberLabels
from app.services import numbering

router = APIRouter(prefix="/api/v1/numbering-labels", tags=["registry"])

Reader = Annotated[Employee, Depends(require_permission())]
Session = Annotated[AsyncSession, Depends(get_session)]


def _present(current: dict[numbering.NumberKind, str], shapes: dict[numbering.NumberKind, str]) -> NumberLabels:
    rows = numbering.examples(current, datetime.now(UTC), shapes)
    return NumberLabels(
        items=[NumberLabelItem(kind=k, label=label, template=shape, example=ex) for k, label, shape, ex in rows]
    )


@router.get("", response_model=NumberLabels, operation_id="getNumberLabels")
async def get_number_labels(employee: Reader, session: Session) -> NumberLabels:
    return _present(await numbering.labels(session), await numbering.templates(session))
