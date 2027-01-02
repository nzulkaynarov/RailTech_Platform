"""RESP-3b: отключение сотрудника в CRM передаёт принявшему его заявки, проекты и зоны расчёта; без него заявки остаются
на отключённом и видны в «Без ответственного».

`DELETE /users/{crm_user_id}/sessions?transfer_to=<crm_user_id>` → `crm.services.user_handover`. Принявший берёт заявку,
если может отправлять КП, и зону — если держит её право; чего не может — остаётся на отключённом, виден в списке и
свободен для того, кто вправе (общее правило «заявка/зона свободна»). Список читается по настоящему пути: отзыв через
сервис отключения, затем `GET /api/v1/calc/orphans/`.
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


def _listed(world, who=None):  # noqa: F811
    from crm.tests.test_calc import _api

    who = who or _staff(world["seller"], "lister@demo.test", SELLER, 90)
    return _api(who).get("/api/v1/calc/orphans/").json()["results"]


def test_without_a_receiver_the_request_stays_on_the_leaver_and_is_listed_with_his_name(world):  # noqa: F811
    leaver = world["deal"].manager
    assert revoke_crm_user_sessions(11)
    deal = world["deal"]
    deal.refresh_from_db()
    assert deal.manager_id == leaver.pk  # не обнулена: «кто был» видно
    rows = _listed(world)
    assert [r["id"] for r in rows] == [deal.pk]
    assert rows[0]["former"]
    assert _zones(world) == [("services", 12)]  # зона товаров свободна: её ведёт любой держатель права


def test_a_receiver_without_the_zone_right_takes_the_request_but_the_zone_is_freed(world):  # noqa: F811
    receiver = _staff(world["seller"], "receiver@demo.test", SELLER_NO_ZONE, 42)
    assert revoke_crm_user_sessions(11, transfer_to=42)
    world["deal"].refresh_from_db()
    assert world["deal"].manager_id == receiver.pk
    assert _zones(world) == [("services", 12)]


def test_a_receiver_who_cannot_send_quotes_does_not_get_the_request_it_is_listed(world):  # noqa: F811
    _staff(world["seller"], "viewer@demo.test", ["deal.read"], 43)
    leaver_id = world["deal"].manager_id
    assert revoke_crm_user_sessions(11, transfer_to=43)
    world["deal"].refresh_from_db()
    assert world["deal"].manager_id == leaver_id
    assert [r["id"] for r in _listed(world)] == [world["deal"].pk]


def test_an_inactive_or_unknown_receiver_takes_nothing_and_the_objects_are_listed(world):  # noqa: F811
    away = _staff(world["seller"], "away@demo.test", SELLER, 44)
    away.is_active = False
    away.save(update_fields=["is_active"])
    leaver_id = world["deal"].manager_id
    assert revoke_crm_user_sessions(11, transfer_to=44)
    world["deal"].refresh_from_db()
    assert world["deal"].manager_id == leaver_id  # отключённый принявший не берёт (`_receiver`)
    assert [r["id"] for r in _listed(world)] == [world["deal"].pk]
    assert _zones(world) == [("services", 12)]  # зона товаров — не у отключённого принявшего: свободна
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


def test_a_project_after_the_contract_is_handed_over_and_listed_like_a_request(world):  # noqa: F811
    from crm.constants import DealStageCode
    from crm.models import DealStage

    deal = world["deal"]
    leaver = deal.manager
    deal.stage = DealStage.objects.get(code=DealStageCode.CONTRACT_SIGNED)
    deal.is_project = True
    deal.save(update_fields=["stage", "is_project"])
    assert revoke_crm_user_sessions(11)
    assert [r["id"] for r in _listed(world)] == [deal.pk]
    deal.refresh_from_db()
    assert deal.manager_id == leaver.pk

    leaver.is_active = True
    leaver.save(update_fields=["is_active"])
    _staff(world["seller"], "owner@demo.test", SELLER, 91)
    assert revoke_crm_user_sessions(11, transfer_to=91)
    deal.refresh_from_db()
    assert deal.manager.crm_user_mapping.crm_user_id == 91


def test_an_inactive_receiver_never_takes_the_payment_terms_zone_which_needs_no_right(world):  # noqa: F811
    """Зона «условия оплаты» права не требует и идёт принявшему всегда — но не отключённому (`_receiver`)."""
    from crm.models import CalcZone

    task = calc_tasks.latest_task(world["deal"].pk)
    leaver = world["deal"].manager
    CalcTaskAssignee.objects.create(
        task=task, zone=CalcZone.PAYMENT_TERMS, user=leaver, crm_user_id=leaver.crm_user_mapping.crm_user_id
    )
    away = _staff(world["seller"], "away2@demo.test", SELLER, 49)
    away.is_active = False
    away.save(update_fields=["is_active"])

    assert revoke_crm_user_sessions(11, transfer_to=49)

    assert not CalcTaskAssignee.objects.filter(task=task, zone=CalcZone.PAYMENT_TERMS, crm_user_id=49).exists()


def test_the_receiver_gets_one_summary_notice_per_handover_not_one_per_request(world):  # noqa: F811
    from crm.constants import DealStageCode
    from crm.models import Deal, DealStage
    from notifications.models import Notification

    first = world["deal"]
    second = Deal.objects.get(pk=first.pk)
    second.pk = None
    second.number = "RQ-2026-9001"
    second.number_seq = 9001
    second.stage = DealStage.objects.get(code=DealStageCode.QUOTE_SENT)
    second.save()
    receiver = _staff(world["seller"], "recv-notice@demo.test", SELLER, 50)

    assert revoke_crm_user_sessions(11, transfer_to=50)

    notices = Notification.objects.filter(user=receiver, event_code="calc.request_handed_over")
    assert notices.count() == 1
    assert notices.get().event_params["count"] >= 2


def _hand_from_the_list(world, to_user, stage, *, project):  # noqa: F811
    """Настоящий путь: отключили → заявка в списке → «Передать коллеге» из списка тем же запросом."""
    from crm.models import DealStage
    from crm.tests.test_calc import _api

    deal = world["deal"]
    deal.stage = DealStage.objects.get(code=stage)
    deal.is_project = project
    deal.save(update_fields=["stage", "is_project"])
    assert revoke_crm_user_sessions(11)
    seller = _staff(world["seller"], f"s{stage}{project}@demo.test", SELLER, 60 + len(stage) + int(project))
    rows = _api(seller).get("/api/v1/calc/orphans/").json()["results"]
    assert [r["id"] for r in rows] == [deal.pk]
    response = _api(seller).post(f"/api/v1/calc/{deal.pk}/executor/", {"executor": to_user.pk}, format="json")
    assert response.status_code == 200, response.content
    assert _api(seller).get("/api/v1/calc/orphans/").json()["results"] == []


@pytest.mark.parametrize(
    ("stage", "project"),
    [("CONTRACT_SIGNED", False), ("CONTRACT_SIGNED", True), ("SOURCING", True)],
)
def test_an_object_whose_person_is_gone_can_be_handed_over_from_the_list_at_every_open_stage(
    world, stage, project  # noqa: F811
):
    target = _staff(world["seller"], "target@demo.test", SELLER, 59)
    _hand_from_the_list(world, target, stage, project=project)


def test_the_request_list_can_carry_the_unowned_requests(world):  # noqa: F811
    """SRV-LIMITS-2: `with=orphans` is `/calc/orphans/` in the same answer."""
    from crm.tests.test_calc import _api

    assert revoke_crm_user_sessions(11)
    who = _staff(world["seller"], "lister@demo.test", SELLER, 90)
    alone = _listed(world, who)
    body = _api(who).get("/api/v1/calc/tasks/", {"mine": 1, "state": "open", "with": "orphans"}).json()
    assert alone and body["orphans"] == alone
    assert "orphans" not in _api(who).get("/api/v1/calc/tasks/", {"mine": 1}).json()
