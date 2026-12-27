"""КЛИЕНТ-ЗА-2: поставка и акт за клиента — сотрудник записывает приёмку, претензию, итог претензии и приёмку акта.

Покрыто: приёмка сотрудником по эффекту равна приёмке в кабинете (строки, исполнение, сделка, событие шины);
претензия → итог (строка выходит из «оспорено», претензия остаётся в истории); акт «принят клиентом» по заметке и по скану;
сквозная цепочка «доставлено → принято за клиента → акт принят заметкой → проект «Выполнено»» без пользователя портала;
повтор клиентом в кабинете — идемпотентен; права; источник обязателен; голый вызов сотрудника по-прежнему отказ.
"""

import threading

import pytest
from django.db import connection
from integration.tests import bus_support
from integration.tests import world as w
from parties.models import Contact
from portal.models import PortalSession
from sales.models import ActivityLog, DeliveryLine, DeliveryLineStatus
from sales.services import delivery_lines
from sales.services.client_record import ClientRecord, record_client_delivery

from accounts.models import CompanyMember, CustomUser, WorkspaceRole
from accounts.testing import as_platform_employee
from crm.constants import ActStatusCode as A
from crm.constants import ContractStatusCode, DealStageCode
from crm.constants import FulfillmentStatusCode as F
from crm.constants import InvoiceStatusCode
from crm.services import projects, update_fulfillment_status
from crm.tests.projects_world import PDF, api, pw, scan  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/crm/projects/{}/delivery-client/"
SOURCE = {"channel": "phone", "counterparty_person": "Иванов, снабжение", "occurred_on": ""}


@pytest.fixture
def storekeeper(pw, grant):  # noqa: F811
    owner = WorkspaceRole.objects.get(code="OWNER")
    user = CustomUser.objects.create_user(
        email="store@own.test", username="store@own.test", password="x", is_active=True
    )
    CompanyMember.objects.create(user=user, company=pw.own, role=owner, is_active=True, is_primary=True)
    grant(user, "fulfillment.manage", "supply.manage")
    return as_platform_employee(user)


@pytest.fixture
def colleague(pw, grant, storekeeper):  # noqa: F811
    """Второй сотрудник: «второе окно» — это другой человек, свой повтор — не окно, а тот же запрос."""
    user = CustomUser.objects.create_user(
        email="store2@own.test", username="store2@own.test", password="x", is_active=True
    )
    role = WorkspaceRole.objects.get(code="OWNER")
    CompanyMember.objects.create(user=user, company=pw.own, role=role, is_active=True, is_primary=True)
    grant(user, "fulfillment.manage", "supply.manage")
    return as_platform_employee(user)


@pytest.fixture
def delivered(pw):  # noqa: F811
    """Доставленная поставка с двумя строками заказа."""
    deal = w.make_deal(pw.client, DealStageCode.CONTRACT_SIGNED, title="Поставка двигателя")
    quote = w.add_order_quote(deal)
    w.add_contract(deal, quote, ContractStatusCode.SIGNED)  # без подписанного договора сделка не закрывается
    fulfillment = w.add_fulfillment(deal, F.DELIVERED)
    delivery_lines.sync_delivery_lines([fulfillment])
    return fulfillment


def post(user, deal_id, **fields):
    return api(user).post(URL.format(deal_id), fields, format="multipart")


def lines(fulfillment):
    return list(DeliveryLine.objects.filter(deal=fulfillment.deal).order_by("line_no"))


def code_of(fulfillment):
    fulfillment.refresh_from_db()
    return fulfillment.status.code


def test_staff_acceptance_equals_cabinet_acceptance_in_effect(storekeeper, delivered):
    assert len(lines(delivered)) == 2
    response = post(storekeeper, delivered.deal_id, action="accept", **SOURCE)
    assert response.status_code == 200, response.content
    assert {line.status for line in lines(delivered)} == {DeliveryLineStatus.ACCEPTED}
    assert code_of(delivered) == F.ACCEPTED and delivered.accepted_at is not None  # как после кабинета
    delivered.deal.refresh_from_db()
    assert delivered.deal.stage.code == DealStageCode.CLOSED_WON
    event = bus_support.only("delivery.status_changed")
    assert event["data"]["actor"]["type"] == "staff"
    assert len(bus_support.published("delivery.line_accepted")) == 2
    card = response.json()
    first = card["delivery_lines"][0]
    assert first["client_record"]["channel"] == "phone"
    assert first["client_record"]["counterparty_person"] == "Иванов, снабжение"
    assert first["client_record"]["recorded_by_name"]
    assert ActivityLog.objects.filter(event_code="delivery.line_accepted", user=storekeeper).count() == 2


def test_chosen_lines_only_and_partial_does_not_close(storekeeper, delivered):
    assert post(storekeeper, delivered.deal_id, action="accept", line_nos="1", **SOURCE).status_code == 200
    statuses = [line.status for line in lines(delivered)]
    assert statuses == [DeliveryLineStatus.ACCEPTED, DeliveryLineStatus.DELIVERED]
    assert code_of(delivered) == F.DELIVERED


def test_the_client_acting_later_in_the_cabinet_is_idempotent(storekeeper, colleague, delivered, pw):  # noqa: F811
    assert post(storekeeper, delivered.deal_id, action="accept", **SOURCE).status_code == 200
    contact = Contact.objects.create(company=pw.client, name="Клиент", email="buyer@client.test", can_act=True)
    events_before = len(bus_support.published("delivery.line_accepted"))
    for line in lines(delivered):
        accepted, error = delivery_lines.accept_delivery_line(line.pk, contact)
        assert error is None and accepted.status == DeliveryLineStatus.ACCEPTED
    assert len(bus_support.published("delivery.line_accepted")) == events_before
    again = post(colleague, delivered.deal_id, action="accept", **SOURCE)  # окно другого сотрудника устарело
    assert again.status_code == 409 and again.json()["detail"] == "DELIVERY_LINE_ALREADY_ACCEPTED"


def test_claim_then_settlement_keeps_both_in_history(storekeeper, delivered):
    ok = post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Скол на корпусе", **SOURCE)
    assert ok.status_code == 200, ok.content
    first, second = lines(delivered)
    assert first.status == DeliveryLineStatus.DISPUTED and first.remark == "Скол на корпусе"
    card = ok.json()["delivery_lines"][0]
    assert card["actions"] == ["settle"] and card["client_record"]["kind"] == "claim"
    assert post(storekeeper, delivered.deal_id, action="accept", line_nos="2", **SOURCE).status_code == 200
    assert code_of(delivered) == F.DELIVERED, "спор мешает закрыть исполнение"

    done = post(
        storekeeper, delivered.deal_id, action="settle", line_nos="1", outcome="replaced", note="Заменили на складе"
    )
    assert done.status_code == 200, done.content
    first.refresh_from_db()
    assert first.status == DeliveryLineStatus.ACCEPTED and first.resolution == "replaced"
    assert first.remark == "Скол на корпусе" and first.resolution_note == "Заменили на складе"
    record = done.json()["delivery_lines"][0]["client_record"]
    assert record["claim"] == "Скол на корпусе" and record["resolution"] == "replaced" and record["settled_by_name"]
    assert code_of(delivered) == F.ACCEPTED, "претензия закрыта — поставка принята целиком"
    # Итог претензии виден клиенту в портале и отличим в шине от приёмки самим клиентом.
    from portal.serializers import DeliveryLineSerializer

    shown = DeliveryLineSerializer(first).data
    assert shown["resolution"] == "replaced" and shown["resolution_note"] == "Заменили на складе"
    assert shown["remark"] == "Скол на корпусе" and shown["status"] == "accepted"
    payloads = [e["data"]["payload"] for e in bus_support.published("delivery.line_accepted")]
    assert [p.get("resolution") for p in payloads if p["line_no"] == 1] == ["replaced"]
    assert all("resolution" not in p for p in payloads if p["line_no"] == 2)
    codes = set(ActivityLog.objects.filter(deal=delivered.deal).values_list("event_code", flat=True))
    assert {"delivery.line_disputed", "delivery.line_settled"} <= codes


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"action": "claim", "line_nos": "1", "note": ""}, "REASON_REQUIRED"),
        ({"action": "accept", "channel": ""}, "CHANNEL_INVALID"),
        ({"action": "accept", "counterparty_person": " "}, "COUNTERPARTY_PERSON_REQUIRED"),
        ({"action": "accept", "occurred_on": "2999-01-01"}, "OCCURRED_ON_IN_FUTURE"),
        ({"action": "accept", "line_nos": "9"}, "LINE_NOT_FOUND"),
        ({"action": "lost"}, "RECORD_ACTION_INVALID"),
        ({"action": "settle", "line_nos": "1", "outcome": "replaced", "note": "x"}, "DELIVERY_LINE_NOT_DISPUTED"),
    ],
)
def test_refusals_change_nothing(storekeeper, delivered, fields, code):
    body = {**SOURCE, **fields}
    response = post(storekeeper, delivered.deal_id, **body)
    assert response.status_code in (400, 409), response.content
    assert response.json()["detail"] == code
    assert {line.status for line in lines(delivered)} == {DeliveryLineStatus.DELIVERED}


def test_settle_needs_outcome_and_note(storekeeper, delivered):
    post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Брак", **SOURCE)
    assert (
        post(storekeeper, delivered.deal_id, action="settle", line_nos="1", outcome="x", note="n").json()["detail"]
        == "RESOLUTION_INVALID"
    )
    assert (
        post(storekeeper, delivered.deal_id, action="settle", line_nos="1", outcome="returned", note="").json()[
            "detail"
        ]
        == "NOTE_REQUIRED"
    )


def test_rights(storekeeper, delivered, pw):  # noqa: F811
    body = {"action": "accept", **SOURCE}
    for user in (pw.manager, pw.accountant, pw.outsider, pw.stranger):
        assert post(user, delivered.deal_id, **body).status_code == 403
    assert {line.status for line in lines(delivered)} == {DeliveryLineStatus.DELIVERED}
    assert post(pw.admin, delivered.deal_id, **body).status_code == 200
    assert post(storekeeper, 999999, **body).status_code == 404


def test_evidence_file_is_optional_and_validated(storekeeper, delivered):
    bad = scan("x.exe", b"MZ\x90\x00", "application/octet-stream")
    assert (
        post(storekeeper, delivered.deal_id, action="accept", file=bad, **SOURCE).json()["detail"] == "EVIDENCE_INVALID"
    )
    ok = post(storekeeper, delivered.deal_id, action="accept", line_nos="1", file=scan(), **SOURCE)
    assert ok.status_code == 200
    assert ok.json()["delivery_lines"][0]["client_record"]["evidence_name"] == "scan.pdf"


def test_a_bare_staff_call_is_still_refused_without_on_behalf(delivered, pw):  # noqa: F811
    """Мутационная проверка: уберите проверку `on_behalf_by` в `update_fulfillment_status` — тест покраснеет."""
    obj, error = update_fulfillment_status(delivered.deal_id, pw.manager, F.ACCEPTED)
    assert (obj, error) == (None, "FULFILLMENT_ACCEPTANCE_IS_BUYER_STEP")
    done, error = record_client_delivery(
        delivered.deal_id, pw.manager, ClientRecord(action="accept", **{k: v for k, v in SOURCE.items()})
    )
    assert (done, error) == (False, "ROLE_NOT_PERMITTED")
    assert code_of(delivered) == F.DELIVERED


# ── акт ──────────────────────────────────────────────────────────────────────────────────────────────


def _act(pw, status=A.ISSUED):  # noqa: F811
    contract = w.add_contract(pw.deal, pw.quote, ContractStatusCode.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.PAID, total="5000000", paid="5000000", contract=contract)
    return w.add_act(pw.deal, status, contract=contract, invoice=invoice)


def accepted(user, act, **fields):
    return api(user).post(f"/api/v1/crm/acts/{act.id}/mark-accepted/", {**SOURCE, **fields}, format="multipart")


def test_act_accepted_by_note_has_the_cabinet_effects(pw):  # noqa: F811
    act = _act(pw)
    response = accepted(pw.accountant, act, note="Подтвердили по телефону")
    assert response.status_code == 200, response.content
    act.refresh_from_db()
    assert act.status.code == A.SIGNED and act.signed_at and act.acceptor_signed_at and not act.signed_file
    bus_support.assert_matches_contract(bus_support.only("act.accepted"))
    entry = ActivityLog.objects.get(event_code="act.marked_accepted")
    assert entry.user_id == pw.accountant.pk and entry.event_params["on_behalf"]["channel"] == "phone"
    deal = projects.project_queryset().get(pk=pw.deal.pk)
    assert projects.project_is_done(deal)
    assert ActivityLog.objects.filter(event_code="project.done", deal=deal).count() == 1
    history = api(pw.accountant).get(f"/api/v1/crm/projects/{pw.deal.id}/").json()["act"]["history"]
    row = next(r for r in history if r["code"] == "act.marked_accepted")
    assert row["reason"] == "Подтвердили по телефону" and row["on_behalf"]["counterparty_person"] == "Иванов, снабжение"


def test_act_accepted_by_scan_and_basis_is_required(pw):  # noqa: F811
    act = _act(pw)
    refused = accepted(pw.accountant, act)
    assert refused.status_code == 400 and refused.json()["detail"] == "ACCEPT_BASIS_REQUIRED"
    assert (
        accepted(pw.accountant, act, file=scan("bad.exe", b"MZ", "application/octet-stream")).json()["detail"]
        == "SCAN_INVALID"
    )
    act.refresh_from_db()
    assert act.status.code == A.ISSUED
    assert accepted(pw.accountant, act, file=scan()).status_code == 200
    act.refresh_from_db()
    assert act.status.code == A.SIGNED and act.signed_file


def test_act_acceptance_rights_state_and_source(pw):  # noqa: F811
    act = _act(pw)
    assert accepted(pw.manager, act, note="n").status_code == 403
    assert accepted(pw.accountant, act, note="n", channel="").json()["detail"] == "CHANNEL_INVALID"
    assert (
        accepted(pw.accountant, act, note="n", counterparty_person="").json()["detail"]
        == "COUNTERPARTY_PERSON_REQUIRED"
    )
    assert accepted(pw.accountant, act, note="n").status_code == 200
    again = accepted(pw.accountant, act, note="n")
    assert again.status_code == 409 and again.json()["detail"] == "ACT_SIGN_NOT_ALLOWED"


def test_full_chain_without_a_portal_user(storekeeper, pw):  # noqa: F811
    """Доставлено → принято за клиента → акт принят заметкой → проект «Выполнено»; пользователя портала нет."""
    w.add_order_quote(pw.deal, 2)
    fulfillment = w.add_fulfillment(pw.deal, F.SHIPPED)
    pw.deal.refresh_from_db()
    assert post(storekeeper, pw.deal.id, action="accept", **SOURCE).status_code == 409  # ещё не доставлено
    delivery = api(storekeeper).post(
        f"/api/v1/crm/projects/{pw.deal.id}/delivery/",
        {"action": "delivered", "on_date": str(w.today())},
        format="multipart",
    )
    assert delivery.status_code == 200, delivery.content
    assert post(storekeeper, pw.deal.id, action="accept", **SOURCE).status_code == 200
    assert code_of(fulfillment) == F.ACCEPTED
    act = _act(pw)
    assert accepted(pw.accountant, act, note="Акт подтверждён письмом", channel="email").status_code == 200
    deal = projects.project_queryset().get(pk=pw.deal.pk)
    assert projects.project_is_done(deal) and projects.project_step(deal) == "DONE"
    assert not PortalSession.objects.exists()  # клиент в кабинет не входил


def test_bell_texts_say_the_staff_recorded_it_and_the_settled_claim_leaves_the_bell(
    storekeeper, delivered, django_capture_on_commit_callbacks
):
    """ФРОНТ-1.6 (находка стенда 12): приёмку и претензию записал сотрудник — колокольчик не выдаёт это за действие клиента;
    закрытая претензия больше не ждёт решения."""
    from notifications.models import Notification

    with django_capture_on_commit_callbacks(execute=True):
        post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Скол на корпусе", **SOURCE)
        post(storekeeper, delivered.deal_id, action="accept", line_nos="2", **SOURCE)
    disputes = Notification.objects.filter(deal=delivered.deal, event_code="delivery.line_disputed")
    assert disputes.exists(), "предпосылка: менеджер получил уведомление о претензии"
    assert {n.title for n in disputes} == {"Поставка оспорена: отмечено сотрудником"}
    assert not disputes.filter(is_read=True).exists()

    with django_capture_on_commit_callbacks(execute=True):
        post(storekeeper, delivered.deal_id, action="settle", line_nos="1", outcome="replaced", note="Заменили")
    assert not disputes.filter(is_read=False).exists(), "претензия закрыта, а уведомление всё ещё ждёт решения"
    accepted = Notification.objects.filter(deal=delivered.deal, event_code="fulfillment.status_changed")
    titles = {n.title for n in accepted}
    assert titles == {"Поставка принята: отмечено сотрудником"}, titles


# ── WAY-ACCEPT-1: отказ называет причину, история — решение клиента ───────────────────────────────


@pytest.mark.parametrize("action", ["accept", "claim"])
def test_second_window_is_told_what_happened_and_who_did_it(storekeeper, colleague, delivered, action):
    body = {"action": action, "line_nos": "1", "note": "Скол", **SOURCE}
    assert post(storekeeper, delivered.deal_id, **body).status_code == 200
    events_before = ActivityLog.objects.filter(deal=delivered.deal, event_code__startswith="delivery.line_").count()

    again = post(colleague, delivered.deal_id, **body)

    code = "DELIVERY_LINE_ALREADY_ACCEPTED" if action == "accept" else "DELIVERY_LINE_ALREADY_DISPUTED"
    assert again.status_code == 409
    decided = ActivityLog.objects.filter(deal=delivered.deal, event_code__startswith="delivery.line_").latest("pk")
    at = decided.timestamp.isoformat()
    assert again.json() == {"detail": code, "by": "store@own.test", "side": "staff", "at": at}
    assert (
        ActivityLog.objects.filter(deal=delivered.deal, event_code__startswith="delivery.line_").count()
        == events_before
    )


def test_second_window_after_the_client_decided_in_the_cabinet(storekeeper, delivered, pw):  # noqa: F811
    contact = Contact.objects.create(company=pw.client, name="Клиент Тестовый", email="b@client.test", can_act=True)
    for line in lines(delivered):
        assert delivery_lines.accept_delivery_line(line.pk, contact)[1] is None

    again = post(storekeeper, delivered.deal_id, action="accept", **SOURCE)

    body = again.json()
    assert body.pop("at")
    assert body == {"detail": "DELIVERY_LINE_ALREADY_ACCEPTED", "by": "Клиент Тестовый", "side": "client"}


def test_settling_a_settled_claim_names_who_settled_it(storekeeper, colleague, delivered):
    post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Брак", **SOURCE)
    settle = {"action": "settle", "line_nos": "1", "outcome": "replaced", "note": "Заменили"}
    assert post(storekeeper, delivered.deal_id, **settle).status_code == 200

    again = post(colleague, delivered.deal_id, **settle)

    body = again.json()
    assert body.pop("at")
    assert body == {"detail": "DELIVERY_LINE_NOT_DISPUTED", "by": "store@own.test", "side": "staff"}


def _traces(deal):
    """Всё, что оставляет запись: строки журнала, события шины, вложения."""
    from sourcing.models import Attachment

    events = ("delivery.line_accepted", "delivery.line_disputed", "delivery.status_changed")
    return (
        ActivityLog.objects.filter(deal=deal).count(),
        [len(bus_support.published(name)) for name in events],
        Attachment.objects.filter(deal_id=deal.pk).count(),
    )


@pytest.mark.parametrize(
    "body",
    [
        {"action": "accept", "line_nos": "1,2", **SOURCE},
        {"action": "accept", **SOURCE},
        {"action": "claim", "line_nos": "1", "note": "Скол", **SOURCE},
    ],
    ids=["accept-named", "accept-all", "claim"],
)
def test_the_same_request_again_is_the_same_success_and_leaves_no_trace(storekeeper, delivered, body):
    """Ответ потерялся в сети, «Сохранить» нажали снова."""
    first = post(storekeeper, delivered.deal_id, file=scan(), **body)
    assert first.status_code == 200, first.content
    before = _traces(delivered.deal)

    again = post(storekeeper, delivered.deal_id, file=scan(), **body)

    assert again.status_code == 200, again.content
    assert [row["status"] for row in again.json()["delivery_lines"]] == [
        row["status"] for row in first.json()["delivery_lines"]
    ]
    assert _traces(delivered.deal) == before


def test_the_same_settlement_again_leaves_no_trace(storekeeper, delivered):
    post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Брак", **SOURCE)
    settle = {"action": "settle", "line_nos": "1", "outcome": "replaced", "note": "Заменили"}
    assert post(storekeeper, delivered.deal_id, **settle).status_code == 200
    before = _traces(delivered.deal)

    assert post(storekeeper, delivered.deal_id, **settle).status_code == 200
    assert _traces(delivered.deal) == before
    other = post(storekeeper, delivered.deal_id, **{**settle, "outcome": "returned"})
    assert other.status_code == 409


@pytest.mark.parametrize(
    "changed",
    [{"note": "Трещина"}, {"channel": "email"}, {"counterparty_person": "Петров"}, {"action": "accept"}],
    ids=["text", "channel", "person", "decision"],
)
def test_the_same_person_with_something_different_is_refused(storekeeper, delivered, changed):
    body = {"action": "claim", "line_nos": "1", "note": "Скол", **SOURCE}
    assert post(storekeeper, delivered.deal_id, **body).status_code == 200
    before = _traces(delivered.deal)

    again = post(storekeeper, delivered.deal_id, **{**body, **changed})

    assert again.status_code == 409 and again.json()["detail"] == "DELIVERY_LINE_ALREADY_DISPUTED"
    assert _traces(delivered.deal) == before


@pytest.mark.parametrize("claimant", ["staff", "client"])
def test_a_stale_whole_delivery_window_does_not_pass_over_a_claim(
    storekeeper, colleague, delivered, pw, claimant  # noqa: F811
):  # noqa: F811
    """Окно открыли, когда приёмки ждали обе строки, и оно называет обе; пока заполняли, по первой записали претензию."""
    if claimant == "staff":
        assert (
            post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Скол", **SOURCE).status_code == 200
        )
        by = {"by": "store@own.test", "side": "staff"}
    else:
        contact = Contact.objects.create(company=pw.client, name="Клиент Тестовый", email="b@client.test", can_act=True)
        assert delivery_lines.dispute_delivery_line(lines(delivered)[0].pk, contact, "Скол")[1] is None
        by = {"by": "Клиент Тестовый", "side": "client"}
    before = _traces(delivered.deal)

    stale = post(colleague, delivered.deal_id, action="accept", line_nos="1,2", **SOURCE)

    assert stale.status_code == 409, stale.content
    refused = stale.json()
    assert refused.pop("at")
    assert refused == {"detail": "DELIVERY_LINE_ALREADY_DISPUTED", **by}
    assert [line.status for line in lines(delivered)] == [DeliveryLineStatus.DISPUTED, DeliveryLineStatus.DELIVERED]
    assert _traces(delivered.deal) == before


@pytest.mark.parametrize(
    ("status", "code"),
    [(F.PENDING, "DELIVERY_LINE_NOT_SHIPPED"), (F.IN_TRANSIT, "DELIVERY_LINE_NOT_DELIVERED")],
)
@pytest.mark.parametrize("action", ["accept", "claim"])
def test_a_line_not_yet_with_the_client_names_the_reason_and_who_moves_it(storekeeper, delivered, action, status, code):
    delivered.status = delivered.status.__class__.objects.get(code=status)
    delivered.save(update_fields=["status"])

    response = post(storekeeper, delivered.deal_id, action=action, line_nos="1", note="x", **SOURCE)

    assert response.status_code == 409, response.content
    assert response.json()["detail"] == code
    assert [person["name"] for person in response.json()["who_can"]] == ["store@own.test"]


def test_the_history_shows_the_clients_decisions_with_lines_and_side(storekeeper, delivered, pw):  # noqa: F811
    post(storekeeper, delivered.deal_id, action="claim", line_nos="1", note="Скол", **SOURCE)
    contact = Contact.objects.create(company=pw.client, name="Клиент Тестовый", email="b@client.test", can_act=True)
    second = lines(delivered)[1]
    assert delivery_lines.accept_delivery_line(second.pk, contact)[1] is None

    card = post(storekeeper, delivered.deal_id, action="settle", line_nos="1", outcome="returned", note="Вернули")

    rows = {row["code"]: row for row in card.json()["journal"] if row["code"].startswith("delivery.line_")}
    first = lines(delivered)[0]
    assert rows["delivery.line_disputed"]["actor_name"] == "store@own.test"
    assert rows["delivery.line_disputed"]["on_behalf"]["channel"] == "phone"
    assert rows["delivery.line_disputed"]["subject"] == first.title
    assert rows["delivery.line_disputed"]["reason"] == "Скол"
    assert rows["delivery.line_accepted"]["actor_name"] == "Клиент Тестовый"
    assert rows["delivery.line_accepted"]["on_behalf"] is None
    assert rows["delivery.line_accepted"]["subject"] == second.title
    assert rows["delivery.line_settled"]["reason"] == "Вернули"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("who", ["colleague", "the-same"])
def test_two_concurrent_acceptances_give_one_record_and_one_refusal(
    storekeeper, colleague, delivered, monkeypatch, who
):
    """Мутационная проверка: уберите `select_for_update` в `client_record._lines` — оба окна запишут приёмку.

    Тот же сотрудник дважды (двойная отправка) — два успеха и одна запись."""
    original = delivery_lines.accept_delivery_line
    reached, release = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        if threading.current_thread().name == "first":
            reached.set()
            release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(delivery_lines, "accept_delivery_line", slow)
    results: dict[str, tuple] = {}

    actors = {"first": storekeeper, "second": colleague if who == "colleague" else storekeeper}

    def run():
        try:
            name = threading.current_thread().name
            record = ClientRecord(action="accept", **dict(SOURCE))
            results[name] = record_client_delivery(delivered.deal_id, actors[name], record)
        finally:
            connection.close()

    first, second = threading.Thread(target=run, name="first"), threading.Thread(target=run, name="second")
    first.start()
    assert reached.wait(10)
    second.start()
    second.join(2)  # без блокировки второе окно успеет записать решение; с ней — ждёт первое
    release.set()
    first.join(20)
    second.join(20)

    second_result = (False, "DELIVERY_LINE_ALREADY_ACCEPTED") if who == "colleague" else (True, None)
    assert results == {"first": (True, None), "second": second_result}
    assert len(bus_support.published("delivery.line_accepted")) == 2
    assert ActivityLog.objects.filter(deal=delivered.deal, event_code="delivery.line_accepted").count() == 2


@pytest.mark.parametrize("action", ["accept", "claim"])
def test_the_same_file_name_with_other_content_is_not_a_retry(storekeeper, delivered, action):
    """WAY-TAILS-1: другой скан под тем же именем не принимается молча; отказ говорит, что записал это он сам."""
    body = {"action": action, "line_nos": "1", "note": "Скол" if action == "claim" else "", **SOURCE}
    assert post(storekeeper, delivered.deal_id, file=scan(), **body).status_code == 200
    before = _traces(delivered.deal)

    again = post(storekeeper, delivered.deal_id, file=scan(content=PDF + b"%changed"), **body)

    assert again.status_code == 409, again.content
    assert again.json()["side"] == "you"
    assert _traces(delivered.deal) == before
