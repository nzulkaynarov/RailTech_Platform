"""Один человек из CRM — один контакт ERP, как бы ни пришли «Создать заявку» и проекция `contact.created` (ERP-CONTACT-ONCE).

Оба пути заводили контакт по одному `crm_contact_id` без общей блокировки: проигравший гонку получал уже занятое
сопоставление и оставлял контакт-двойника без него (одинаковые имя, e-mail, телефон, время создания).
Мутационная проверка — в описании PR (ORCHESTRATOR §4.1).
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest
from django.db import connection, transaction
from integration.models import CrmContactMapping
from integration.services import crm_projections as projections
from integration.services.client_requests import create_client_request
from integration.tests.world import make_company
from parties.models import Contact

CRM_CONTACT_ID = 88200
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _item():
    return {
        "crm_contact_id": CRM_CONTACT_ID,
        "name": "Новый Человек",
        "phone": "+998907770099",
        "email": "new.person@company.test",
        "language": "ru",
        "is_primary": False,
        "preferred_channel": "telegram",
    }


def _request(crm_request_id=7001, decision=None):
    return {
        "crm_request_id": crm_request_id,
        "crm_lead_id": 501,
        "contact": _item(),
        "contact_decision": decision or {"kind": "new_person"},
        "need": {"summary": "Нужны 20 комплектов", "product_interest": []},
        "owner": {"crm_user_id": 101, "name": "Менеджер"},
        "urgency": "urgent",
        "process": "v3",
    }


def _snapshot():
    return {
        "crm_contact_id": CRM_CONTACT_ID,
        "crm_client_id": 4200,
        "full_name": "Новый Человек",
        "email": "new.person@company.test",
        "phone": "+998907770099",
        "is_primary": False,
        "updated_at": T0.isoformat().replace("+00:00", "Z"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize("decision", [{"kind": "new_person"}, {"kind": "existing", "erp_contact_id": 999999}])
def test_a_contact_already_projected_from_crm_is_reused_not_doubled(decision):
    company = make_company(name="ООО Один", crm_client_id=4200, inn="123456780")
    projections.apply_contact_snapshot({"contact": _snapshot()}, "contact.created")
    projected = CrmContactMapping.objects.get(crm_contact_id=CRM_CONTACT_ID).contact

    result, created = create_client_request(4200, _request(decision=decision))

    assert created
    assert Contact.objects.filter(company=company, name="Новый Человек").count() == 1
    from crm.models import Deal

    assert Deal.objects.get(pk=result["erp_request_id"]).contact_id == projected.pk


@pytest.mark.django_db
def test_a_mapped_contact_of_the_company_is_reused_by_the_contact_creation_itself():
    """Проигравший гонку: сопоставление уже занято контактом компании — второго контакта не создаём."""
    from integration.services.client_requests import _new_contact

    company = make_company(name="ООО Один", crm_client_id=4200, inn="123456780")
    winner = Contact.objects.create(company=company, name="Новый Человек", email="new.person@company.test")
    CrmContactMapping.objects.create(crm_contact_id=CRM_CONTACT_ID, contact=winner)

    assert _new_contact(company, _item()).pk == winner.pk
    assert Contact.objects.filter(company=company, name="Новый Человек").count() == 1


@pytest.mark.django_db(transaction=True)
def test_request_and_projection_of_the_same_person_go_in_turn():
    """Проекция держит блокировку контакта, не зафиксировав его: «Создать заявку» ждёт и берёт тот же контакт."""
    company = make_company(name="ООО Гонка", crm_client_id=4200, inn="123456781")
    results: list = []
    failures: list[BaseException] = []

    def request_path():
        try:
            results.append(create_client_request(4200, _request(crm_request_id=7002)))
        except BaseException as exc:  # noqa: BLE001 — тест собирает сбой потока
            failures.append(exc)
        finally:
            connection.close()

    worker = threading.Thread(target=request_path)
    try:
        with transaction.atomic():
            projections.apply_contact_snapshot({"contact": _snapshot()}, "contact.created")
            worker.start()
            worker.join(timeout=1.5)
            assert worker.is_alive(), "заявка не дождалась блокировки контакта и создаёт его параллельно"
        worker.join(timeout=30)

        assert not worker.is_alive() and failures == []
        mapped = CrmContactMapping.objects.get(crm_contact_id=CRM_CONTACT_ID).contact
        assert list(Contact.objects.filter(company=company, name="Новый Человек")) == [mapped]
    finally:
        from crm.models import Deal

        Deal.objects.filter(company=company).delete()
        Contact.objects.filter(company=company).delete()
