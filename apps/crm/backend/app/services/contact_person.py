"""Единственное место, где CRM пишет данные человека у контакта (PTY-16, срез 3).

Имя, должность, e-mail и телефон — данные человека, их ведёт ERP (`parties`); в CRM лежит копия.
Писать эти колонки в другом месте нельзя (сторож `tests/unit/test_contact_person_writes.py`).

Правила:
- автоматика (бот, лид, передача, партнёр) заводит контакт или дополняет пустое;
- правка сотрудником у переданного клиента сначала уходит в ERP и только потом пишется здесь;
- снимок ERP дополняет пустое в CRM; поверх непустого переносит лишь то, что в ERP изменил человек
  (`links[].edited`); пустое в ERP без такой пометки ничего не стирает.
"""

from collections.abc import Collection, Mapping
from typing import Any, Final

from rt_contracts.events.erp import PersonUpsertedV1

from app.domain.person_keys import normalize_email, normalize_phone
from app.models.clients import ClientContact

PERSON_FIELDS: Final = ("full_name", "position", "email", "phone_e164")
#: Имя поля в ERP (контракт `erp-integration` и `links[]` снимка) по колонке CRM
ERP_NAMES: Final = {
    "full_name": "name",
    "position": "position",
    "email": "email",
    "phone_e164": "phone",
}

ErpLink = Any  # элемент `PersonUpsertedV1.links`


def new_contact(**columns: Any) -> ClientContact:
    return ClientContact(**columns)


def write(contact: ClientContact, values: Mapping[str, Any]) -> None:
    for name, value in values.items():
        setattr(contact, name, value)


def _from_erp(column: str, raw: str | None) -> str | None:
    """Значение ERP в виде колонки CRM; `None` — пусто, `""` — в этот вид не приводится."""
    value = (raw or "").strip()
    if not value:
        return None
    if column == "phone_e164":
        return normalize_phone(value)
    if column == "email":
        return normalize_email(value) or value.lower()
    return value[:255]


def _same(column: str, ours: str, theirs: str) -> bool:
    if column == "phone_e164":
        return (normalize_phone(ours) or ours) == theirs
    return " ".join(ours.split()).casefold() == " ".join(theirs.split()).casefold()


def master_values(link: Any) -> dict[str, str | None]:
    """Person fields of a handed-over client's contact as ERP, their master, holds them.

    For display only, nothing is written. Empty in ERP is empty; a phone or e-mail that does not
    normalize is shown as ERP has it.
    """
    values: dict[str, str | None] = {}
    for column, erp_name in ERP_NAMES.items():
        raw = (getattr(link, erp_name, None) or "").strip()
        values[column] = (_from_erp(column, raw) or raw) or None
    if not values["full_name"]:
        del values["full_name"]
    return values


def apply_erp_link(
    contact: ClientContact, link: ErpLink, edited: Collection[str]
) -> tuple[list[str], list[str]]:
    """Значения связи снимка → копия контакта; `(записанные колонки, оставленные разными)`."""
    written: list[str] = []
    kept: list[str] = []
    for column, erp_name in ERP_NAMES.items():
        ours = getattr(contact, column)
        theirs = _from_erp(column, getattr(link, erp_name, None))
        by_person = erp_name in edited
        if theirs is None:
            # стёрто человеком; имя не стирается никогда
            if by_person and ours and column != "full_name":
                write(contact, {column: None})
                written.append(column)
            continue
        if not theirs or (ours and _same(column, ours, theirs)):
            continue
        if ours and not by_person:
            kept.append(column)
            continue
        write(contact, {column: theirs})
        written.append(column)
    return written, kept


def edited_of(link: ErpLink) -> set[str]:
    return {str(getattr(name, "value", name)) for name in (getattr(link, "edited", None) or ())}


def links_by_contact(data: PersonUpsertedV1) -> dict[int, ErpLink]:
    """Действующие связи снимка по номеру контакта CRM."""
    return {
        link.crm_contact_id: link
        for link in data.links
        if link.crm_contact_id and not link.archived
    }
