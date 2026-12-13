"""Обозначения номеров реестра (`/api/v1/numbering-labels`, eds.yaml; задача «Н», решение владельца 2026-11-13):
читает любой сотрудник (образец в настройках), меняет администратор. Правила — `services/numbering.py`."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_bus, get_session, require_permission
from app.models import Employee
from app.schemas.numbering import NumberLabelItem, NumberLabels, NumberLabelsIn
from app.security.permissions import EdsPermission as P
from app.services import events, numbering

router = APIRouter(prefix="/api/v1/numbering-labels", tags=["registry"])

Reader = Annotated[Employee, Depends(require_permission())]
Admin = Annotated[Employee, Depends(require_permission(P.BUS_MANAGE))]
Session = Annotated[AsyncSession, Depends(get_session)]
Bus = Annotated[AsyncBus, Depends(get_bus)]


def _present(current: dict[numbering.NumberKind, str], shapes: dict[numbering.NumberKind, str]) -> NumberLabels:
    rows = numbering.examples(current, datetime.now(UTC), shapes)
    return NumberLabels(
        items=[NumberLabelItem(kind=k, label=label, template=shape, example=ex) for k, label, shape, ex in rows]
    )


@router.get("", response_model=NumberLabels, operation_id="getNumberLabels")
async def get_number_labels(employee: Reader, session: Session) -> NumberLabels:
    return _present(await numbering.labels(session), await numbering.templates(session))


@router.put("", response_model=NumberLabels, operation_id="setNumberLabels")
async def set_number_labels(body: NumberLabelsIn, employee: Admin, session: Session, bus: Bus) -> NumberLabels:
    """SET-01 (срез «расширить»): запись остаётся здесь (`bus.manage`). Каждое сохранение публикует в ERP
    всё действующее состояние (`eds.numbering.snapshot`, режим `apply`, время записи): не дошедшее раньше доставится
    следующим сохранением, а ERP не принимает снимок старше уже принятого."""
    moment = datetime.now(UTC)
    async with session.begin():
        current = await numbering.set_labels(session, body.labels, moment)
        shapes = await numbering.set_templates(session, body.templates, moment)
        await events.publish(
            bus,
            session,
            "numbering.snapshot",
            {
                "registry": await numbering.effective_registry(session),
                "mode": "apply",
                "written_at": moment.isoformat().replace("+00:00", "Z"),
            },
            subject="numbering",
        )
        return _present(current, shapes)
