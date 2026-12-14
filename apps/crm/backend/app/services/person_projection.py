"""Ссылка на человека ERP у контакта CRM (PTY-16, срез 2 «расширить и перенести»).

ERP публикует `uz.railtech.erp.person.upserted.v1` — полный снимок человека и его связей с
организациями. CRM не хранит человека у себя, а записывает у контакта
(`client_contacts.erp_person_id`) ссылку на него; копия имени, телефона и e-mail контакта остаётся
до среза 3.

Какому контакту ссылка: связи снимка с `crm_contact_id` — по нему (ERP знает сопоставление); иначе
— по ключу человека (e-mail в нижнем регистре, затем телефон E.164, `app/domain/person_keys.py`,
то же правило, что в ERP) среди контактов без ссылки или уже со ссылкой на этого же человека.
Контакта нет — не ошибка: контакт живёт без ссылки, пока ERP не пришлёт человека, а CRM ничего не
просит у ERP.

Идемпотентность: повтор доставки одного события отсекает inbox шины по id события; снимок не новее
уже применённого (`erp_person_at >= person.updated_at`) не применяется, поэтому и повтор той же
правды с новым id ничего не меняет, а запоздавший старый снимок не откатывает новый.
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
    changed = 0
    for contact in found.values():
        if contact.erp_person_at is not None and contact.erp_person_at >= at:
            logger.info(
                "person_snapshot_stale",
                event_id=event.id,
                contact_id=contact.id,
                applied_at=contact.erp_person_at.isoformat(),
            )
            continue
        contact.erp_person_id = data.erp_person_id
        contact.erp_person_at = at
        changed += 1
    if not found:
        logger.info(
            "person_snapshot_without_contacts", event_id=event.id, erp_person_id=data.erp_person_id
        )
    return changed
