"""Правка контакта клиента в карточке (КОНТ-1): e-mail, телефон, должность, отметка «главный» — одно место для Платформы.

Контакт, пришедший из CRM, ведёт CRM (`CrmContactMapping`): ERP его не переписывает, иначе следующий снимок CRM молча вернул
бы старое. Для такого контакта функция отвечает `CONTACT_OWNED_BY_CRM` с номерами клиента и контакта CRM, а запись делает
BFF через CRM. Контакт, заведённый в ERP, правится здесь: проверка формата, отказ при занятом адресе, запись в журнал
(значения в журнале скрыты — только какие поля менялись).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from integration.models import CrmClientMapping, CrmContactMapping
from parties import persons
from parties.models import Company, Contact, active_contact_q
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


def _set_primary(contact: Contact, value: bool, *, actor, crm_demoted: frozenset[int] = frozenset()) -> None:
    """«Главный» контакт компании — один (получатель КП по умолчанию).

    Две правки одной компании не расходятся: строка компании блокируется, прежние главные снимаются одним запросом,
    потом отмечается контакт. Прежний главный, которым владеет CRM, снимается здесь только после того, как BFF уже снял
    ему отметку в CRM (`crm_demoted`, номера контактов CRM): иначе снимок CRM вернул бы ему «главного». Не снят — 409
    `PRIMARY_HELD_BY_CRM` со списком до всякой записи.
    """
    with transaction.atomic():
        Company.objects.select_for_update(no_key=True).get(pk=contact.company_id)
        if value:
            # Старая строка «архив + главный» не держит место, но и не остаётся «главным»
            Contact.objects.filter(company_id=contact.company_id, is_primary=True, archived_at__isnull=False).update(
                is_primary=False
            )
            held = Contact.objects.filter(
                company_id=contact.company_id, is_primary=True, archived_at__isnull=True
            ).exclude(pk=contact.pk)
            mapped = dict(
                CrmContactMapping.objects.filter(contact__in=held).values_list("contact_id", "crm_contact_id")
            )
            pending = sorted(set(mapped.values()))
            # Список снятых в CRM должен совпадать с главными из CRM точно: лишний номер — не наш запрос
            if set(crm_demoted) != set(pending):
                client = CrmClientMapping.objects.filter(company_id=contact.company_id).first()
                raise ContactEditError(
                    "PRIMARY_HELD_BY_CRM",
                    409,
                    crm_client_id=client.crm_client_id if client else None,
                    crm_contact_ids=pending,
                )
            held.update(is_primary=False, updated_at=timezone.now())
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


def release_erp_primaries(contact: Contact, *, actor) -> list[int]:
    """Перед явной отметкой контакта CRM: снять «главного» у контактов ERP (не сопоставленных с CRM) этой компании.

    Под той же блокировкой компании, что и остальные записи отметки. Отметку в CRM ставит BFF следом; упала она —
    главного нет нигде, окно КП говорит «Получатель не выбран», тихой подмены нет."""
    with transaction.atomic():
        Company.objects.select_for_update(no_key=True).get(pk=contact.company_id)
        Contact.objects.filter(company_id=contact.company_id, is_primary=True, archived_at__isnull=False).update(
            is_primary=False
        )
        held = Contact.objects.filter(
            company_id=contact.company_id, is_primary=True, archived_at__isnull=True, crm_contact_mapping__isnull=True
        )
        ids = list(held.exclude(pk=contact.pk).values_list("pk", flat=True))
        if ids:
            Contact.objects.filter(pk__in=ids).update(is_primary=False, updated_at=timezone.now())
            record(
                actor,
                entity="company",
                instance=contact.company,
                event="contact_primary_changed",
                action="Главный контакт клиента изменён",
                before={"is_primary": True},
                after={"is_primary": False},
                detail=f"{contact.company.name}: отметка снята перед отметкой контакта CRM",
            )
    return ids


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
        _set_primary(
            contact,
            bool(data["is_primary"]),
            actor=actor,
            crm_demoted=frozenset(data.get("crm_demoted") or ()),
        )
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
