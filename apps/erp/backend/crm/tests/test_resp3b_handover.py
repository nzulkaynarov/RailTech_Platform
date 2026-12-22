"""RESP-3b: отключение сотрудника в CRM передаёт принявшему его заявки и зоны расчёта; без него — освобождает.

`DELETE /users/{crm_user_id}/sessions?transfer_to=<crm_user_id>` → `crm.services.user_handover`. Принявший берёт заявку,
если может отправлять КП, и зону — если держит её право; чего не может — свободно (действует общее правило «заявка/зона
свободна»). У отключённого после отзыва объектов нет.
"""

from __future__ import annotations

import pytest
from integration.services.provision import revoke_crm_user_sessions
from rest_framework.test import APIClient

from crm.models import ActivityLog, CalcTaskAssignee
from crm.services import calc_tasks
from crm.tests.test_calc import _staff, world  # noqa: F401 — фикстура world

pytestmark = pytest.mark.django_db

SELLER = ["deal.manage", "quote.send", "quote.build", "quote.visa_goods"]
SELLER_NO_ZONE = ["deal.manage", "quote.send", "quote.build"]


def _zones(world):  # noqa: F811
    task = calc_tasks.latest_task(world["deal"].pk)
    return sorted(CalcTaskAssignee.objects.filter(task=task).values_list("zone", "crm_user_id"))


def test_request_and_goods_zone_go_to_the_receiver_and_the_other_zone_is_untouched(world):  # noqa: F811
    receiver = _staff(world["seller"], "receiver@demo.test", SELLER, 41)
    assert revoke_crm_user_sessions(11, transfer_to=41)
    deal = world["deal"]
    deal.refresh_from_db()
    assert deal.manager_id == receiver.pk
    assert _zones(world) == [("goods", 41), ("services", 12)]
    world["supply"].refresh_from_db()
    assert not world["supply"].is_active
    assert ActivityLog.objects.filter(deal=deal, event_code="request.handed_over_on_leave").count() == 1


def test_without_a_receiver_the_request_and_the_zone_become_free(world):  # noqa: F811
    assert revoke_crm_user_sessions(11)
    deal = world["deal"]
    deal.refresh_from_db()
    assert deal.manager_id is None and deal.assigned_to_id is None
    assert _zones(world) == [("services", 12)]  # зона товаров свободна: её ведёт любой держатель права


def test_a_receiver_without_the_zone_right_takes_the_request_but_the_zone_is_freed(world):  # noqa: F811
    receiver = _staff(world["seller"], "receiver@demo.test", SELLER_NO_ZONE, 42)
    assert revoke_crm_user_sessions(11, transfer_to=42)
    world["deal"].refresh_from_db()
    assert world["deal"].manager_id == receiver.pk
    assert _zones(world) == [("services", 12)]


def test_a_receiver_who_cannot_send_quotes_does_not_get_the_request(world):  # noqa: F811
    _staff(world["seller"], "viewer@demo.test", ["deal.read"], 43)
    assert revoke_crm_user_sessions(11, transfer_to=43)
    world["deal"].refresh_from_db()
    assert world["deal"].manager_id is None


def test_an_inactive_or_unknown_receiver_frees_the_objects(world):  # noqa: F811
    away = _staff(world["seller"], "away@demo.test", SELLER, 44)
    away.is_active = False
    away.save(update_fields=["is_active"])
    assert revoke_crm_user_sessions(11, transfer_to=44)
    world["deal"].refresh_from_db()
    assert world["deal"].manager_id is None
    assert revoke_crm_user_sessions(12, transfer_to=9999)  # нет такого сотрудника в ERP
    assert _zones(world) == []


def test_a_receiver_who_already_has_the_zone_does_not_get_a_duplicate_row(world):  # noqa: F811
    receiver = _staff(world["seller"], "receiver@demo.test", SELLER, 45)
    task = calc_tasks.latest_task(world["deal"].pk)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=45, zone="goods", user=receiver)
    assert revoke_crm_user_sessions(11, transfer_to=45)
    assert _zones(world) == [("goods", 45), ("services", 12)]


def test_the_revoke_endpoint_takes_transfer_to_and_rejects_garbage(world, settings):  # noqa: F811
    settings.CABINET_URL = "http://cabinet.localhost"
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION="Bearer test-service-token")
    _staff(world["seller"], "receiver@demo.test", SELLER, 46)
    assert api.delete("/api/integration/v1/users/11/sessions?transfer_to=abc").status_code == 422
    assert api.delete("/api/integration/v1/users/11/sessions?transfer_to=46").status_code == 204
    world["deal"].refresh_from_db()
    assert world["deal"].manager.crm_user_mapping.crm_user_id == 46


def test_orphan_list_names_requests_whose_executor_cannot_act_and_only_for_those_who_may_hand_them_over(
    world,  # noqa: F811
):
    from crm.tests.test_calc import _api

    seller = _staff(world["seller"], "seller@demo.test", SELLER, 47)
    viewer = _staff(world["seller"], "viewer@demo.test", ["deal.read"], 48)
    assert _api(seller).get("/api/v1/calc/orphans/").json()["results"] == []  # исполнитель действует — не сирота
    world["supply"].is_active = False
    world["supply"].save(update_fields=["is_active"])
    [row] = _api(seller).get("/api/v1/calc/orphans/").json()["results"]
    assert row["id"] == world["deal"].pk and row["former"] == "Supply"
    assert _api(viewer).get("/api/v1/calc/orphans/").json()["results"] == []  # заявки не ведёт — списка нет
    # передать из списка — тем же «Передать коллеге», одним запросом
    assert (
        _api(seller).post(f"/api/v1/calc/{row['id']}/executor/", {"executor": seller.pk}, format="json").status_code
        == 200
    )
    assert _api(seller).get("/api/v1/calc/orphans/").json()["results"] == []
