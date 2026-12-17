"""Проекция сотрудников: идемпотентное применение снимков CRM и выборка для проверки доступа."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus.snapshots import UserSnapshot
from app.models import Employee


async def apply_snapshot(session: AsyncSession, snapshot: UserSnapshot, *, event_id: uuid.UUID) -> bool:
    """Применить снимок `user.created|updated`. Более старый, чем уже сохранённый, не применяется (L11).

    Возвращает `True`, если строка записана. Повтор того же снимка безвреден.
    """
    values = {
        "crm_user_id": snapshot.crm_user_id,
        "email": snapshot.email,
        "full_name": snapshot.full_name,
        "position": snapshot.position,
        "language": snapshot.language,
        "is_active": snapshot.is_active,
        "is_service": snapshot.is_service,
        "permissions_eds": snapshot.permissions_eds,
        "sections": snapshot.sections,
        "deputy_crm_user_id": snapshot.deputy.crm_user_id if snapshot.deputy else None,
        "deputy_from": snapshot.deputy.date_from if snapshot.deputy else None,
        "deputy_to": snapshot.deputy.date_to if snapshot.deputy else None,
        "updated_at": snapshot.updated_at,
        "last_event_id": event_id,
    }
    stmt = insert(Employee).values(**values)
    upsert = stmt.on_conflict_do_update(
        index_elements=[Employee.crm_user_id],
        set_={k: stmt.excluded[k] for k in values if k != "crm_user_id"} | {"synced_at": func.now()},
        where=Employee.updated_at <= stmt.excluded.updated_at,
    ).returning(Employee.crm_user_id)
    return (await session.execute(upsert)).first() is not None


async def apply_deactivation(session: AsyncSession, crm_user_id: int, *, at: datetime, event_id: uuid.UUID) -> bool:
    """Применить `user.deactivated` — всегда: ошибка часов или порядка доставки только отключает, а не оставляет доступ.

    `updated_at` становится большим из прежнего и времени события: запоздавший старый снимок доступ не вернёт,
    а настоящее повторное включение (снимок новее) сработает. Нет строки — «надгробие» (`email = ''`):
    `deactivated` пришёл раньше `created`, и старый снимок доступа не вернёт.
    """
    stmt = insert(Employee).values(
        crm_user_id=crm_user_id,
        email="",
        full_name="",
        is_active=False,
        permissions_eds=[],
        sections={},
        updated_at=at,
        last_event_id=event_id,
    )
    upsert = stmt.on_conflict_do_update(
        index_elements=[Employee.crm_user_id],
        set_={
            "is_active": False,
            "sections": {},
            "deputy_crm_user_id": None,
            "deputy_from": None,
            "deputy_to": None,
            "updated_at": func.greatest(Employee.updated_at, stmt.excluded.updated_at),
            "last_event_id": stmt.excluded.last_event_id,
            "synced_at": func.now(),
        },
    ).returning(Employee.crm_user_id)
    return (await session.execute(upsert)).first() is not None


async def get_employee(session: AsyncSession, crm_user_id: int) -> Employee | None:
    return (await session.execute(select(Employee).where(Employee.crm_user_id == crm_user_id))).scalar_one_or_none()
