"""Человек ERP у контакта CRM (PTY-16): ссылка и копия значений.

ERP публикует `uz.railtech.erp.person.upserted.v1` — полный снимок человека и его связей с
организациями. CRM записывает у контакта ссылку на человека (`client_contacts.erp_person_id`) и
переносит в копию значения связи по правилам `contact_person`. Событий `crm.contact.*` применение
снимка не порождает — петли нет.

Какому контакту ссылка: связи снимка с `crm_contact_id` — по нему (ERP знает сопоставление); иначе
— по ключу человека (e-mail в нижнем регистре, затем телефон E.164, `app/domain/person_keys.py`,
то же правило, что в ERP) среди контактов без ссылки или уже со ссылкой на этого же человека.
Значения переносятся только по `crm_contact_id`: у связей одного человека они различаются.
Контакта нет — не ошибка.

Порядок: повтор доставки отсекает inbox шины по id события; более старый снимок не применяется;
снимок того же момента только дополняет пустое.
"""

from datetime import datetime
from typing import Final

import structlog
from pydantic import ValidationError
from rt_bus import Event
from rt_contracts.events.erp import PersonUpsertedV1
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.person_keys import normalize_email, normalize_phone, person_key
from app.models.clients import ClientContact
from app.services import contact_person

logger = structlog.get_logger(__name__)

PERSON_UPSERTED: Final = "uz.railtech.erp.person.upserted.v1"


class PersonSnapshotError(Exception):
    """Снимок не читается: шина повторит обработку, затем пометит запись `failed`."""


async def _by_key(session: AsyncSession, data: PersonUpsertedV1) -> list[ClientContact]:
    """Контакты, чей ключ — ключ человека, без ссылки на другого человека."""
    person = data.person
    email = normalize_email(person.email)
    phone = person.phone_e164 or normalize_phone(person.phone)
    key = ("email", email) if email else ("phone", phone) if phone else ("", "")
    if not key[1]:
        return []
    if key[0] == "email":
        candidates = select(ClientContact).where(
            func.lower(func.trim(ClientContact.email)) == email
        )
    else:
        candidates = select(ClientContact).where(ClientContact.phone_e164 == phone)
    rows = (
        await session.scalars(
            candidates.where(
                or_(
                    ClientContact.erp_person_id.is_(None),
                    ClientContact.erp_person_id == data.erp_person_id,
                )
            ).with_for_update()
        )
    ).all()
    # то же правило ключа, что у ERP: у контакта с e-mail ключ — e-mail, телефон — только если
    # e-mail нет
    return [row for row in rows if person_key(row.email, row.phone_e164) == key]


async def _by_link(session: AsyncSession, data: PersonUpsertedV1) -> list[ClientContact]:
    ids = [link.crm_contact_id for link in data.links if link.crm_contact_id]
    if not ids:
        return []
    return list(
        (
            await session.scalars(
                select(ClientContact).where(ClientContact.id.in_(ids)).with_for_update()
            )
        ).all()
    )


async def apply(session: AsyncSession, event: Event) -> int:
    """Применить снимок в транзакции inbox; возвращает число контактов, получивших или сменивших
    ссылку."""
    try:
        data = PersonUpsertedV1.model_validate(event.data)
    except ValidationError as exc:
        raise PersonSnapshotError(f"invalid {event.type}: {exc.error_count()} errors") from None
    at: datetime = data.person.updated_at
    found: dict[int, ClientContact] = {}
    for contact in [*await _by_link(session, data), *await _by_key(session, data)]:
        found.setdefault(contact.id, contact)
    links = contact_person.links_by_contact(data)
    changed = 0
    for contact in found.values():
        applied_at = contact.erp_person_at
        if applied_at is not None and applied_at > at:
            logger.info(
                "person_snapshot_stale",
                event_id=event.id,
                contact_id=contact.id,
                applied_at=applied_at.isoformat(),
            )
            continue
        newer = applied_at is None or applied_at < at
        written: list[str] = []
        if (link := links.get(contact.id)) is not None:
            # повтор того же снимка только дополняет пустое: правку человека второй раз не вносим
            edited = contact_person.edited_of(link) if newer else set()
            written, kept = contact_person.apply_erp_link(contact, link, edited)
            if written or kept:
                logger.info(
                    "person_values", contact_id=contact.id, written=written, kept_different=kept
                )
        if newer:
            contact.erp_person_id = data.erp_person_id
            contact.erp_person_at = at
        changed += int(newer or bool(written))
    if not found:
        logger.info(
            "person_snapshot_without_contacts", event_id=event.id, erp_person_id=data.erp_person_id
        )
    return changed
