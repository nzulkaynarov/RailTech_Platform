"""RESP-2: служебная запись — признак общего контракта учётных записей; в ERP её не предлагают человеком.

Признак приходит провижинингом CRM (`is_service`), поля нет — прежнее значение. Служебная запись не в списках «Передать
коллеге», не получает колокольчик и письмо, не держатель права в «кто может», не назначается ответственным.
"""

from __future__ import annotations

import pytest

from accounts.models import CustomUser
from accounts.testing import as_platform_employee
from crm.models import Deal
from crm.services import deal_notifications, request_executor
from crm.tests.test_calc import _api, _staff, _url, world  # noqa: F401 — фикстура world
from notifications.gate import deliverable, staff_recipients
from notifications.models import Notification

pytestmark = pytest.mark.django_db

SELLERS = ["quote.send", "quote.build"]


def _service(world, email="svc@demo.test", permissions=SELLERS):  # noqa: F811
    user = _staff(world["seller"], email, permissions)
    as_platform_employee(user)
    CustomUser.objects.filter(pk=user.pk).update(is_service=True)
    user.refresh_from_db()
    return user


def test_provisioning_stores_the_flag_and_keeps_it_when_the_field_is_absent():
    from integration.services.provision import provision_crm_user

    body = {
        "crm_user_id": 8101,
        "email": "svc-flag@example.org",
        "name": "Служебный Вход",
        "role": "backoffice",
        "permissions": [],
    }
    result, _ = provision_crm_user({**body, "is_service": True})
    assert CustomUser.objects.get(pk=result["erp_user_id"]).is_service is True
    result, _ = provision_crm_user(body)  # старый CRM: поля нет — прежнее значение
    assert CustomUser.objects.get(pk=result["erp_user_id"]).is_service is True
    result, _ = provision_crm_user({**body, "is_service": False})
    assert CustomUser.objects.get(pk=result["erp_user_id"]).is_service is False


def test_a_service_account_is_not_offered_as_executor_and_cannot_receive_the_request(world):  # noqa: F811
    service = _service(world)
    rows = _api(world["supply"]).get(_url(world, "executors/")).json()["results"]
    assert service.pk not in {row["id"] for row in rows}
    response = _api(world["supply"]).post(_url(world, "executor/"), {"executor": service.pk}, format="json")
    assert response.status_code == 400 and response.json()["detail"] == "EXECUTOR_NOT_ELIGIBLE"
    assert Deal.objects.get(pk=world["deal"].pk).manager_id == world["supply"].pk
    assert request_executor._eligible(service) is False


def test_a_service_account_gets_no_bell_and_no_mail(world):  # noqa: F811
    service = _service(world)
    person = as_platform_employee(_staff(world["seller"], "person@demo.test", SELLERS))
    assert not Notification.objects.create(user=service, title="x", message="y").pk
    assert Notification.objects.create(user=person, title="x", message="y").pk
    assert deliverable(Notification(user=service, title="x", message="y")) is False
    assert staff_recipients([service.pk, person.pk], world["deal"]) == [person.pk]


def test_a_service_account_with_the_right_is_not_named_in_who_can_lists(world):  # noqa: F811
    service = _service(world, permissions=["finance.invoice", *SELLERS])
    person = as_platform_employee(_staff(world["seller"], "finance@demo.test", ["finance.invoice"]))
    holders = deal_notifications.permission_holder_user_ids("finance.invoice")
    assert person.pk in holders and service.pk not in holders


def test_a_service_account_is_not_assigned_to_a_request_by_a_colleague(world):  # noqa: F811
    from crm.services.assignment import assign_deal

    service = _service(world)
    head = as_platform_employee(
        _staff(world["seller"], "head-assign@demo.test", ["deal.assign"])
    )  # RESP-3: распоряжается держатель по роли
    _, error = assign_deal(world["deal"].pk, head, service.pk)
    assert error == "ASSIGNEE_NOT_IN_OWN_COMPANY"


def test_a_service_account_holding_a_zone_right_is_not_a_zone_holder_or_named(world):  # noqa: F811
    from crm.services import zone_access

    perm = zone_access.zone_permission("goods")
    service = _service(world, permissions=[perm])
    person = as_platform_employee(_staff(world["seller"], "zone@demo.test", [perm]))
    ids = zone_access.holder_ids(perm)
    assert person.pk in ids and service.pk not in ids
    assert service.pk not in {u.pk for u in zone_access.zone_holders("goods")}
    assert service.pk not in {u.pk for u in zone_access.holders_of(perm)}
