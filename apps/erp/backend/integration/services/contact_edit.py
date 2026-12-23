"""Правка контакта переданного клиента сотрудником из CRM (PTY-16, срез 3).

CRM присылает только поля, которые сотрудник изменил; остальные значения контакта ERP не меняются. Это явная правка
человеком, поэтому снимок человека помечает эти поля (`links[].edited`), и CRM переносит их в свою копию. Связи ещё нет
(снимок CRM не дошёл) — контакт сопоставляется по e-mail среди несопоставленных или заводится. Telegram здесь не меняется.
"""

from __future__ import annotations

from typing import Any, Mapping

from django.db import transaction
from parties import persons
from parties.models import Company, Contact
from portal.desk.service import _email_ambiguous, _email_taken_in_company

from core import provenance

from ..exceptions import IntegrationConflict
from ..models import CrmContactMapping
from .crm_projections import outdate_earlier_snapshots
from .handoff import advisory_lock_contact


def apply_staff_edit(
    company: Company, crm_contact_id: int, *, name: str, changes: Mapping[str, Any], previous_email: str = ""
) -> Contact:
    clean = {field: (value or "").strip() for field, value in changes.items()}
    if "email" in clean:
        clean["email"] = clean["email"].lower()
    with transaction.atomic(), persons.edited_by(provenance.Author.system(persons.STAFF_EDIT_RULE)):
        advisory_lock_contact(crm_contact_id)
        mapping = CrmContactMapping.objects.select_related("contact").filter(crm_contact_id=crm_contact_id).first()
        if mapping is not None and mapping.contact.company_id != company.pk:
            raise IntegrationConflict("CONTACT_IN_OTHER_COMPANY")
        contact = (
            mapping.contact if mapping else _adopt(company, previous_email.strip().lower(), clean.get("email", ""))
        )
        if clean.get("email"):
            _check_email(company, contact, clean["email"])
        if contact is None:
            contact = Contact.objects.create(company=company, can_act=False, **{"name": name.strip(), **clean})
        else:
            changed = [field for field, value in clean.items() if getattr(contact, field) != value]
            for field in changed:
                setattr(contact, field, clean[field])
            if changed:
                contact.save(update_fields=[*changed, "updated_at"])
        if mapping is None:
            CrmContactMapping.objects.create(crm_contact_id=crm_contact_id, contact=contact)
            contact.refresh_from_db()
            if contact.person_id:  # связь должна нести `crm_contact_id` и правку
                persons.republish(contact.person, edited={contact.pk: sorted(clean)} if clean else None)
        if "" in clean.values():
            outdate_earlier_snapshots(crm_contact_id)
    return contact


def _adopt(company: Company, *emails: str) -> Contact | None:
    """Несопоставленный контакт компании по прежнему адресу, затем по новому: второго не заводим, а приглашение на
    прежний адрес гасится сменой адреса."""
    for email in filter(None, emails):
        found = Contact.objects.filter(
            company=company, email__iexact=email, archived_at__isnull=True, crm_contact_mapping__isnull=True
        ).first()
        if found is not None:
            return found
    return None


def _check_email(company: Company, contact: Contact | None, email: str) -> None:
    """Адрес — вход в Кабинет: у двух контактов компании он один не бывает; чужой кабинет по нему не открывается."""
    own = contact.pk if contact else None
    if contact is not None and contact.email.lower() == email:
        return
    if _email_taken_in_company(company, email, exclude_pk=own):
        raise IntegrationConflict("CONTACT_EXISTS")
    if _email_ambiguous(Contact(company=company, email=email)):
        raise IntegrationConflict("CONTACT_EMAIL_AMBIGUOUS")
