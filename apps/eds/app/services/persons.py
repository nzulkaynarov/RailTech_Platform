"""Проекция «человек» (PTY-16): применение снимка `erp.person.upserted` и чтение для реестра полномочий подписи."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Letterhead, Person


class _Tolerant(BaseModel):
    model_config = ConfigDict(extra="ignore")


class PersonBody(_Tolerant):
    name: str
    updated_at: AwareDatetime


class PersonLink(_Tolerant):
    erp_company_id: int
    position: str | None = None
    archived: bool = False


class PersonUpserted(_Tolerant):
    """`data` события `uz.railtech.erp.person.upserted.v1` (читаем только нужное)."""

    erp_person_id: int
    person: PersonBody
    links: list[PersonLink] = []


async def apply_snapshot(session: AsyncSession, data: PersonUpserted) -> bool:
    """Записать снимок человека; более старый, чем сохранённый, не применяется. `True` — строка записана."""
    values: dict[str, Any] = {
        "erp_person_id": data.erp_person_id,
        "name": data.person.name,
        "links": [link.model_dump() for link in data.links],
        "updated_at": data.person.updated_at,
    }
    stmt = insert(Person).values(**values)
    upsert = stmt.on_conflict_do_update(
        index_elements=[Person.erp_person_id],
        set_={k: stmt.excluded[k] for k in values if k != "erp_person_id"} | {"synced_at": func.now()},
        where=Person.updated_at < stmt.excluded.updated_at,
    ).returning(Person.erp_person_id)
    return (await session.execute(upsert)).first() is not None


@dataclass(frozen=True, slots=True)
class PersonInfo:
    erp_person_id: int
    name: str
    position: str | None
    updated_at: datetime
    #: Есть действующая (не архивная) связь с организацией бланка: без неё подписывать от компании нельзя.
    linked: bool = True


def _own_link(row: Person, company_id: int | None) -> dict[str, Any] | None:
    for link in row.links:
        if company_id is not None and link.get("erp_company_id") == company_id and not link.get("archived"):
            return dict(link)
    return None


def position_of(row: Person, company_id: int | None = None) -> str | None:
    """Должность — только по действующей связи со своей организацией (бланка нет или связь архивная — пусто):
    должность в чужой организации подписанту от нашей компании не приписывается."""
    link = _own_link(row, company_id)
    return str(link["position"]) if link and link.get("position") else None


def info_of(row: Person, company_id: int | None) -> PersonInfo:
    return PersonInfo(
        row.erp_person_id,
        row.name,
        position_of(row, company_id),
        row.updated_at,
        linked=_own_link(row, company_id) is not None,
    )


async def load(session: AsyncSession, ids: Iterable[int]) -> dict[int, PersonInfo]:
    wanted = set(ids)
    if not wanted:
        return {}
    company_id = (await session.execute(select(Letterhead.erp_company_id))).scalar_one_or_none()
    rows = (await session.execute(select(Person).where(Person.erp_person_id.in_(wanted)))).scalars()
    return {r.erp_person_id: info_of(r, company_id) for r in rows}


async def own_company_people(session: AsyncSession) -> list[PersonInfo]:
    """Люди своей компании для выбора держателя полномочия: действующая связь с организацией бланка (`letterhead`).
    Бланка ещё нет — своей организации EDS не знает, список пуст."""
    company_id = (await session.execute(select(Letterhead.erp_company_id))).scalar_one_or_none()
    if company_id is None:
        return []
    rows = (
        await session.execute(
            select(Person)
            .where(Person.links.contains([{"erp_company_id": company_id, "archived": False}]))
            .order_by(Person.name, Person.erp_person_id)
        )
    ).scalars()
    return [info_of(r, company_id) for r in rows]
