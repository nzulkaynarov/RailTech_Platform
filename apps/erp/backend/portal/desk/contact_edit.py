"""Правка контакта клиента в карточке (КОНТ-1): e-mail, телефон, должность, отметка «главный» — одно место для Платформы.

Контакт, пришедший из CRM, ведёт CRM (`CrmContactMapping`): ERP его не переписывает, иначе следующий снимок CRM молча вернул
бы старое. Для такого контакта функция отвечает `CONTACT_OWNED_BY_CRM` с номерами клиента и контакта CRM, а запись делает
BFF через CRM. Контакт, заведённый в ERP, правится здесь: проверка формата, отказ при занятом адресе, запись в журнал
(значения в журнале скрыты — только какие поля менялись).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from integration.models import CrmClientMapping, CrmContactMapping
from parties import persons
from parties.models import Contact, active_contact_q
from portal.desk.service import _email_ambiguous, _email_taken_in_company

from catalog.desk.audit import record

FIELDS = ("email", "phone", "position")


class ContactEditError(Exception):
    def __init__(self, code: str, status: int = 400, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


def crm_owner(contact: Contact) -> dict | None:
    """Номера клиента и контакта CRM, если контакт пришёл оттуда."""
    mapping = CrmContactMapping.objects.filter(contact=contact).first()
    if mapping is None:
        return None
    client = CrmClientMapping.objects.filter(company_id=contact.company_id).first()
    return {
        "crm_contact_id": mapping.crm_contact_id,
        "crm_client_id": client.crm_client_id if client else None,
    }


def _set_primary(contact: Contact, value: bool, *, actor) -> None:
    """«Главный» контакт компании — один: новый снимает отметку у прежнего (получатель КП по умолчанию)."""
    if value:
        for other in Contact.objects.filter(company_id=contact.company_id, is_primary=True).exclude(pk=contact.pk):
            other.is_primary = False
            with persons.edited_by(actor):
                other.save(update_fields=["is_primary", "updated_at"])
    contact.is_primary = value
    with persons.edited_by(actor):
        contact.save(update_fields=["is_primary", "updated_at"])
    record(
        actor,
        entity="company",
        instance=contact.company,
        event="contact_primary_changed",
        action="Главный контакт клиента изменён",
        before={"is_primary": not value},
        after={"is_primary": value},
        detail=f"{contact.name} · {contact.company.name}",
    )


def update_details(contact: Contact, data: dict, *, actor) -> Contact:
    clean = {name: (data[name] or "").strip() for name in FIELDS if name in data}
    email = clean.get("email")
    if email:
        email = clean["email"] = email.lower()
        try:
            validate_email(email)
        except ValidationError:
            raise ContactEditError("INVALID_EMAIL") from None
        if _email_taken_in_company(contact.company, email, exclude_pk=contact.pk):
            raise ContactEditError("CONTACT_EXISTS", 409)
        probe = Contact(company=contact.company, email=email)
        if (
            _email_ambiguous(probe)
            and not Contact.objects.filter(active_contact_q(), pk=contact.pk, email__iexact=email).exists()
        ):
            raise ContactEditError("CONTACT_EMAIL_AMBIGUOUS", 409)
    # Проверки раньше отказа «ведёт CRM»: CRM про кабинет и другие компании не знает, а снимок вернул бы адрес как есть.
    owner = crm_owner(contact)
    if owner is not None:
        raise ContactEditError("CONTACT_OWNED_BY_CRM", 409, **owner)
    if "is_primary" in data and bool(data["is_primary"]) != contact.is_primary:
        _set_primary(contact, bool(data["is_primary"]), actor=actor)
    changed = [name for name, value in clean.items() if getattr(contact, name) != value]
    if changed:
        before = {name: getattr(contact, name) for name in changed}
        for name in changed:
            setattr(contact, name, clean[name])
        with persons.edited_by(actor):
            contact.save(update_fields=[*changed, "updated_at"])
        record(
            actor,
            entity="company",
            instance=contact.company,
            event="contact_details_changed",
            action="Данные контакта клиента изменены",
            before=before,
            after={name: clean[name] for name in changed},
            masked=("email", "phone"),
            detail=f"{contact.name} · {contact.company.name}",
        )
    return contact
