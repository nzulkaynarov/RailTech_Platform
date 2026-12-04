"""Журнал «кто, что, когда, файл»: запись в транзакции изменения и выборка для карточек."""

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import ColumnElement, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.models import JournalEntry
from app.schemas.common import JournalEntry as JournalOut
from app.services.people import Directory, load_directory

Owner = Literal["letter", "document", "approval"]
_COLUMN = {
    "letter": JournalEntry.letter_id,
    "document": JournalEntry.document_id,
    "approval": JournalEntry.approval_id,
}


async def record(
    session: AsyncSession,
    action: str,
    *,
    by: int | None,
    letter_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    approval_id: uuid.UUID | None = None,
    comment: str | None = None,
    file_id: uuid.UUID | None = None,
    version: int | None = None,
    on_behalf_of: int | None = None,
    at: datetime | None = None,
) -> None:
    """Добавить строку журнала. `by=None` — действие системы. Текст комментария — только человеческий, без секретов."""
    session.add(
        JournalEntry(
            at=at or clock.now(),
            action=action,
            by_crm_user_id=by,
            on_behalf_of_crm_user_id=on_behalf_of,
            comment=comment,
            file_id=file_id,
            version=version,
            letter_id=letter_id,
            document_id=document_id,
            approval_id=approval_id,
        )
    )
    await session.flush()


# Записи маршрута: решения, визы, напоминания — их видит тот же круг, что и сам маршрут (ACCESS-0, случай A).
ROUTE_ACTION_PREFIXES = ("approval.", "commercial_signing.", "waiting.")
ROUTE_ACTIONS = ("document.sign_reminded",)


def is_route_entry() -> ColumnElement[bool]:
    """Условие SQL: запись относится к маршруту согласования."""
    return or_(
        JournalEntry.approval_id.is_not(None),
        *(JournalEntry.action.like(prefix + "%") for prefix in ROUTE_ACTION_PREFIXES),
        JournalEntry.action.in_(ROUTE_ACTIONS),
    )


async def entries(
    session: AsyncSession,
    owner: Owner,
    owner_id: uuid.UUID,
    directory: Directory | None = None,
    *,
    hide_route: bool = False,
) -> list[JournalOut]:
    """Журнал объекта по порядку записи (от старых к новым); `hide_route` — без записей маршрута."""
    stmt = select(JournalEntry).where(_COLUMN[owner] == owner_id)
    if hide_route:
        stmt = stmt.where(not_(is_route_entry()))
    rows = list((await session.execute(stmt.order_by(JournalEntry.id))).scalars().all())
    names = directory or await load_directory(
        session, (i for r in rows for i in (r.by_crm_user_id, r.on_behalf_of_crm_user_id))
    )
    return [
        JournalOut(
            at=r.at,
            action=r.action,
            by=names.person_or_none(r.by_crm_user_id),
            on_behalf_of=names.person_or_none(r.on_behalf_of_crm_user_id),
            comment=r.comment,
            file_id=r.file_id,
            version=r.version,
        )
        for r in rows
    ]
