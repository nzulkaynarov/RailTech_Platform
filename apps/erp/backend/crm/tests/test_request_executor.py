"""REQ-EXECUTOR: «Передать коллеге» — исполнитель заявки (`deal.manager`), чьи контакты печатаются в КП.

Передаёт ответственный или держатель `deal.manage` (право правки заявки, как «Закрыть заявку»); принять может активный
сотрудник своей компании с правом `quote.send`. В журнал сделки — кто и кому. Новой таблицы нет.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from accounts.models import CompanyMember
from crm.models import ActivityLog, Deal
from crm.services import request_executor
from crm.tests.test_calc import _api, _staff, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_lifecycle_d26g import _sent_and_rejected  # noqa: F401

pytestmark = pytest.mark.django_db

SELLERS = ["quote.send", "quote.build"]


def _handover(world, actor, executor):  # noqa: F811
    return _api(actor).post(_url(world, "executor/"), {"executor": executor}, format="json")


@pytest.fixture
def colleague(world):  # noqa: F811
    user = _staff(world["seller"], "colleague@demo.test", SELLERS, 31)  # a Platform employee: only such are offered
    user.phone = "+998 71 000-00-01"
    user.save(update_fields=["phone"])
    return user


def test_owner_hands_the_request_over_and_the_journal_says_who_to_whom(world, colleague):  # noqa: F811
    response = _handover(world, world["supply"], colleague.pk)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["executor"] == {"id": colleague.pk, "name": "Colleague"}
    assert Deal.objects.get(pk=world["deal"].pk).manager_id == colleague.pk
    (entry,) = ActivityLog.objects.filter(deal=world["deal"], event_code="request.executor_changed")
    assert entry.user_id == world["supply"].pk
    assert entry.event_params["from_user_id"] == world["supply"].pk and entry.event_params["to_user_id"] == colleague.pk
    assert entry.event_params["to"] == "Colleague"


def test_deal_manage_holder_may_hand_over_a_request_of_another_person(world, colleague):  # noqa: F811
    assert (
        _handover(world, world["engineer"], colleague.pk).status_code == 200
    )  # engineer: deal.manage, не ответственный


def test_a_person_without_the_right_to_edit_the_request_is_refused(world, colleague):  # noqa: F811
    response = _handover(world, world["accountant"], colleague.pk)  # deal.read, не ответственный
    assert response.status_code == 403 and response.json()["detail"] == "ROLE_NOT_PERMITTED"
    assert Deal.objects.get(pk=world["deal"].pk).manager_id == world["supply"].pk
    assert not ActivityLog.objects.filter(event_code="request.executor_changed").exists()


def test_the_target_must_be_an_active_employee_with_the_right(world, colleague):  # noqa: F811
    from accounts.models import CustomUser

    inactive = _staff(world["seller"], "gone@demo.test", SELLERS)
    CustomUser.objects.filter(pk=inactive.pk).update(is_active=False)
    no_right = _staff(world["seller"], "reader@demo.test", ["deal.read"])
    outsider = CustomUser.objects.create_user(email="out@demo.test", username="out@demo.test", password="pw")
    left = _staff(world["seller"], "left@demo.test", SELLERS)
    CompanyMember.objects.filter(user=left).update(is_active=False)
    for target in (inactive.pk, no_right.pk, outsider.pk, left.pk, 999999):
        response = _handover(world, world["supply"], target)
        assert response.status_code == 400, target
        assert response.json()["detail"] == "EXECUTOR_NOT_ELIGIBLE"
    assert Deal.objects.get(pk=world["deal"].pk).manager_id == world["supply"].pk


def test_handing_over_to_the_same_person_changes_nothing_and_writes_nothing(world):  # noqa: F811
    seller = _staff(world["seller"], "same@demo.test", SELLERS, 32)
    Deal.objects.filter(pk=world["deal"].pk).update(manager=seller)
    assert _handover(world, seller, seller.pk).status_code == 200
    assert not ActivityLog.objects.filter(event_code="request.executor_changed").exists()


def test_a_closed_request_is_not_handed_over(world, colleague):  # noqa: F811
    from crm.models import DealStage

    Deal.objects.filter(pk=world["deal"].pk).update(stage=DealStage.objects.get(code="CLOSED_LOST"))
    response = _handover(world, world["supply"], colleague.pk)
    assert response.status_code == 409 and response.json()["detail"] == "REQUEST_NOT_EDITABLE"


def test_card_shows_the_executor_and_whether_the_viewer_may_hand_over(world):  # noqa: F811
    own = _api(world["supply"]).get(_url(world, "request/")).json()
    assert own["executor"]["id"] == world["supply"].pk and own["can_hand_over"] is True
    other = _api(world["accountant"]).get(_url(world, "request/")).json()
    assert other["can_hand_over"] is False


def test_options_are_active_staff_with_the_right_and_mark_the_current_executor(world, colleague):  # noqa: F811
    _staff(world["seller"], "reader@demo.test", ["deal.read"])
    rows = _api(world["supply"]).get(_url(world, "executors/")).json()["results"]
    names = {row["id"]: row for row in rows}
    assert colleague.pk in names and "reader@demo.test" not in {r["name"] for r in rows}
    assert all(row["id"] != world["accountant"].pk for row in rows)  # у бухгалтера нет `quote.send`
    assert [row["id"] for row in rows if row["current"]] == [] or world["supply"].pk in [
        row["id"] for row in rows if row["current"]
    ]


def test_options_are_for_staff_only(world):  # noqa: F811
    from accounts.models import CustomUser

    outsider = CustomUser.objects.create_user(email="out2@demo.test", username="out2@demo.test", password="pw")
    assert _api(outsider).get(_url(world, "executors/")).status_code == 403


def test_the_helper_checks_the_same_rule_as_the_request_edit(world):  # noqa: F811
    deal = Deal.objects.get(pk=world["deal"].pk)
    assert request_executor.can_hand_over(deal, world["supply"]) is True
    assert request_executor.can_hand_over(deal, world["accountant"]) is False


def test_a_quote_already_sent_is_not_touched_by_the_handover(world, colleague):  # noqa: F811
    """Отправленное КП хранит свой замороженный PDF: передача заявки не трогает ни КП, ни файл."""
    from crm.models import Quote

    quote, _goods, _service = _sent_and_rejected(world)
    before = Quote.objects.filter(pk=quote.pk).values().get()
    assert _handover(world, world["supply"], colleague.pk).status_code == 200
    assert Quote.objects.filter(pk=quote.pk).values().get() == before
    assert Deal.objects.get(pk=world["deal"].pk).manager_id == colleague.pk


def test_without_a_manager_the_card_shows_who_the_quote_prints(world, colleague):  # noqa: F811
    """`deal.manager` пуст, заявку взял `assigned_to`: карточка показывает его же, что печатает КП; передача ставит `manager`."""
    from crm.services.documents.rt_documents import _quote_manager

    Deal.objects.filter(pk=world["deal"].pk).update(manager=None, assigned_to=world["supply"])
    card = _api(world["supply"]).get(_url(world, "request/")).json()
    assert card["executor"]["id"] == world["supply"].pk
    deal = Deal.objects.get(pk=world["deal"].pk)
    assert _quote_manager(SimpleNamespace(deal=deal)) == world["supply"]
    assert _handover(world, world["supply"], colleague.pk).json()["executor"]["id"] == colleague.pk
    deal.refresh_from_db()
    assert _quote_manager(SimpleNamespace(deal=deal)) == colleague


def _no_zone_work(world) -> None:  # noqa: F811
    """Ход не за исполнителями зон и не за держателями их прав (RESP-CALC: свободная зона — «мои» у держателей права)."""
    from accounts.models import CompanyRole

    for role in CompanyRole.objects.all():
        role.permissions = [p for p in role.permissions if not p.startswith("quote.visa_")]
        role.save(update_fields=["permissions"])


def test_after_handover_mine_queue_and_bell_follow_the_new_executor(world, colleague):  # noqa: F811
    from crm.models import CalcTaskAssignee as CalcAssignee
    from notifications.models import Notification

    CalcAssignee.objects.filter(task__deal=world["deal"]).delete()  # ход не за исполнителями зон: остаётся «владелец»
    _no_zone_work(world)
    tasks = "/api/v1/calc/tasks/"

    def mine(user):
        return len(_api(user).get(tasks, {"mine": "1"}).json()["results"])

    assert (mine(world["supply"]), mine(colleague)) == (1, 0)
    assert _handover(world, world["supply"], colleague.pk).status_code == 200
    assert (mine(world["supply"]), mine(colleague)) == (0, 1)
    bell = Notification.objects.filter(user=colleague, event_code="calc.request_handed_over", deal=world["deal"])
    assert bell.count() == 1
    assert not Notification.objects.filter(user=world["supply"], event_code="calc.request_handed_over").exists()


def _mine(user) -> int:
    return len(_api(user).get("/api/v1/calc/tasks/", {"mine": "1"}).json()["results"])


def test_request_without_a_task_is_mine_only_for_its_executor_and_follows_the_handover(world, colleague):  # noqa: F811
    """Заявка без задания расчёта (ждёт резолюции) — в «Мои» исполнителя заявки, чужим не попадает, после передачи
    переходит к новому; прежний держатель её теряет."""
    from portal.models import PortalRequestLine

    from crm.models import CalcTask

    CalcTask.objects.filter(deal=world["deal"]).delete()
    PortalRequestLine.objects.create(deal=world["deal"], text="Накладка", quantity=2, unit="ШТ", sort_order=1)

    assert (_mine(world["supply"]), _mine(colleague)) == (1, 0)
    assert _handover(world, world["supply"], colleague.pk).status_code == 200
    assert (_mine(world["supply"]), _mine(colleague)) == (0, 1)


def test_a_stale_assigned_to_does_not_keep_the_request_with_the_previous_holder(world, colleague):  # noqa: F811
    """Старые записи прежнего фронта несут `assigned_to`; исполнитель — `manager`, как в `executor_of()`: после передачи
    запись прежнего держателя заявку не удерживает ни с заданием, ни без него."""
    from portal.models import PortalRequestLine

    from crm.models import CalcTask, CalcTaskAssignee

    Deal.objects.filter(pk=world["deal"].pk).update(assigned_to=world["supply"])
    CalcTaskAssignee.objects.filter(task__deal=world["deal"]).delete()
    _no_zone_work(world)
    assert _handover(world, world["supply"], colleague.pk).status_code == 200
    assert (_mine(world["supply"]), _mine(colleague)) == (0, 1)

    CalcTask.objects.filter(deal=world["deal"]).delete()
    PortalRequestLine.objects.create(deal=world["deal"], text="Накладка", quantity=2, unit="ШТ", sort_order=1)
    assert (_mine(world["supply"]), _mine(colleague)) == (0, 1)
