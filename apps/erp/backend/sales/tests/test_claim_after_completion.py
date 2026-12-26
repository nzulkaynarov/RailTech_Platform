"""CLAIM-LATE-1: a claim on a delivered line may be filed after the project is completed, by the client in the Cabinet and
by an employee on the card (owner decision 2026-12-26). The project stays completed; acceptance keeps its old rule.
"""

import pytest
from django.conf import settings as dj_settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from integration.tests import bus_support
from integration.tests import world as w
from parties.models import Contact
from portal.tests.conftest import PortalAPIClient, make_portal_session
from portal.tests.partner_world import client_for, make_partner
from sales.models import ActivityLog, DeliveryLine, DeliveryLineStatus, Fulfillment, FulfillmentStatus
from sales.services import delivery_lines

from crm.constants import ActStatusCode as A
from crm.constants import ContractStatusCode, DealStageCode
from crm.constants import FulfillmentStatusCode as F
from crm.constants import InvoiceStatusCode
from crm.models import DealStage
from crm.services import projects
from crm.tests.projects_world import api, pw  # noqa: F401
from notifications.models import Notification

pytestmark = pytest.mark.django_db

PORTAL = "/api/portal/v1/deliveries"
CARD = "/api/v1/crm/projects/{}/delivery-client/"
LIST = "/api/v1/crm/projects/"
SOURCE = {"channel": "phone", "counterparty_person": "Иванов, снабжение", "occurred_on": ""}


def _deal(pw, *, done: bool):  # noqa: F811
    """A delivered two-line project of `pw.client`, led by `pw.manager`; `done` — act signed and invoice paid."""
    deal = w.make_deal(pw.client, DealStageCode.CONTRACT_SIGNED, title="Поставка двигателя")
    deal.manager = pw.manager
    deal.save(update_fields=["manager"])
    quote = w.add_order_quote(deal)
    contract = w.add_contract(deal, quote, ContractStatusCode.SIGNED)
    fulfillment = w.add_fulfillment(deal, F.DELIVERED)
    delivery_lines.sync_delivery_lines([fulfillment])
    if done:
        invoice = w.add_invoice(deal, InvoiceStatusCode.PAID, total="5000000", paid="5000000", contract=contract)
        w.add_act(deal, A.SIGNED, contract=contract, invoice=invoice)
        deal.stage = DealStage.objects.get(code=DealStageCode.CLOSED_WON)
        deal.save(update_fields=["stage"])
        projects.log_project_done_once(deal)
        assert projects.project_is_done(deal)
    return deal


@pytest.fixture
def storekeeper(pw, grant):  # noqa: F811
    grant(pw.supply, "fulfillment.manage")
    return pw.supply


@pytest.fixture
def done(pw):  # noqa: F811
    return _deal(pw, done=True)


def cabinet(company, *, can_act=True):
    contact = Contact.objects.create(company=company, name="Клиент", email=f"c{company.pk}@x.test", can_act=can_act)
    session = make_portal_session(contact, company, "magic_link")
    client = PortalAPIClient()
    client.cookies[dj_settings.PORTAL_SESSION_COOKIE_NAME] = session.raw_token
    client.credentials(HTTP_X_PORTAL_SESSION=session.raw_token)
    return client


def lines(deal):
    return list(DeliveryLine.objects.filter(deal=deal).order_by("line_no"))


def facts(deal):
    """What makes the project completed: none of it may move because of a claim."""
    deal.refresh_from_db()
    return (
        projects.project_is_done(deal),
        deal.stage.code,
        sorted(i.status_code for i in deal.invoices.all()),
        sorted(a.status_code for a in deal.acts.all()),
    )


def claims(deal):
    return ActivityLog.objects.filter(deal=deal, event_code="delivery.line_disputed").count()


def heard(deal):
    return set(
        Notification.objects.filter(deal=deal, event_code="delivery.line_disputed").values_list("user_id", flat=True)
    )


def claim_rows(user):
    response = api(user).get(LIST, {"open_claim": "true"})
    assert response.status_code == 200, response.content
    return [row["deal_id"] for row in response.json()["results"]]


def test_the_client_files_a_claim_on_a_completed_project(
    pw, storekeeper, done, django_capture_on_commit_callbacks  # noqa: F811
):
    before, first = facts(done), lines(done)[0]
    portal = cabinet(pw.client)
    with django_capture_on_commit_callbacks(execute=True):
        response = portal.post(f"{PORTAL}/{first.pk}/dispute", {"reason": "Скол на корпусе"}, format="json")
    assert response.status_code == 200, response.content
    assert lines(done)[0].status == DeliveryLineStatus.DISPUTED
    assert facts(done) == before and before[0] is True
    assert claims(done) == 1
    assert len(bus_support.published("delivery.line_disputed")) == 1
    # the person who leads the deal and whoever settles claims, not every employee
    assert heard(done) == {pw.manager.pk, storekeeper.pk}
    again = portal.post(f"{PORTAL}/{first.pk}/dispute", {"reason": "Скол на корпусе"}, format="json")
    assert again.status_code == 409 and claims(done) == 1


def test_an_employee_records_a_claim_on_a_completed_project_once(pw, storekeeper, done):  # noqa: F811
    before = facts(done)
    body = {"action": "claim", "line_nos": "1", "note": "Скол на корпусе", **SOURCE}
    response = api(storekeeper).post(CARD.format(done.pk), body, format="multipart")
    assert response.status_code == 200, response.content
    card = response.json()
    assert card["step"] == "DONE" and card["delivery_closing"] == "claim"
    assert card["delivery_lines"][0]["actions"] == ["settle"]
    assert any(row["code"] == "delivery.line_disputed" for row in card["journal"])
    assert facts(done) == before
    assert api(storekeeper).post(CARD.format(done.pk), body, format="multipart").status_code == 200
    assert claims(done) == 1


def test_settling_a_late_claim_leaves_the_project_completed(storekeeper, done):
    before = facts(done)
    card = CARD.format(done.pk)
    claim = {"action": "claim", "line_nos": "1", "note": "Скол", **SOURCE}
    assert api(storekeeper).post(card, claim, format="multipart").status_code == 200
    settle = {"action": "settle", "line_nos": "1", "outcome": "replaced", "note": "Заменили"}
    response = api(storekeeper).post(card, settle, format="multipart")
    assert response.status_code == 200, response.content
    assert response.json()["delivery_closing"] is None
    assert facts(done) == before


def test_another_company_cannot_file_it(pw, done):  # noqa: F811
    other = w.make_company("ООО Посторонний", crm_client_id=9003)
    response = cabinet(other).post(f"{PORTAL}/{lines(done)[0].pk}/dispute", {"reason": "Не моё"}, format="json")
    assert response.status_code == 404
    assert claims(done) == 0 and lines(done)[0].status == DeliveryLineStatus.DELIVERED


def test_a_partner_account_neither_sees_nor_files_it(done):
    _, contact = make_partner("Партнёр Тест", "307000111", "partner@x.test")
    partner = client_for(contact)
    assert partner.get(PORTAL).status_code == 403
    response = partner.post(f"{PORTAL}/{lines(done)[0].pk}/dispute", {"reason": "x"}, format="json")
    assert response.status_code == 403 and claims(done) == 0


def test_acceptance_after_completion_stays_as_it_was_for_both_sides(pw, storekeeper, done):  # noqa: F811
    """Pinned, not decided: the server lets both sides record it (the Cabinet does not offer the button)."""
    first, second = lines(done)
    assert cabinet(pw.client).post(f"{PORTAL}/{first.pk}/accept", {}, format="json").status_code == 200
    body = {"action": "accept", "line_nos": str(second.line_no), **SOURCE}
    assert api(storekeeper).post(CARD.format(done.pk), body, format="multipart").status_code == 200
    assert {line.status for line in lines(done)} == {DeliveryLineStatus.ACCEPTED}


def _claim(user, deal, line_no="1"):
    body = {"action": "claim", "line_nos": line_no, "note": "Скол", **SOURCE}
    response = api(user).post(CARD.format(deal.pk), body, format="multipart")
    assert response.status_code == 200, response.content


def _settle(user, deal, line_no="1"):
    body = {"action": "settle", "line_nos": line_no, "outcome": "accepted", "note": "Договорились"}
    response = api(user).post(CARD.format(deal.pk), body, format="multipart")
    assert response.status_code == 200, response.content


# CLAIM-LATE-2: a work row goes only to a person who can close the claim; four cases.


@pytest.mark.parametrize("completed", [True, False], ids=["completed", "in work"])
def test_case_1_a_holder_of_the_right_has_the_task_until_the_last_claim_is_closed(
    pw, storekeeper, completed  # noqa: F811
):
    deal = _deal(pw, done=completed)
    assert claim_rows(storekeeper) == []
    _claim(storekeeper, deal, "1")
    _claim(storekeeper, deal, "2")
    assert claim_rows(storekeeper) == [deal.pk]
    _settle(storekeeper, deal, "1")
    assert claim_rows(storekeeper) == [deal.pk]
    _settle(storekeeper, deal, "2")
    assert claim_rows(storekeeper) == []


def test_case_2_the_lead_without_the_right_has_no_task(pw, storekeeper, done):  # noqa: F811
    _claim(storekeeper, done)
    assert claim_rows(pw.manager) == [] and claim_rows(pw.director) == [] and claim_rows(pw.accountant) == []


def test_case_3_the_lead_with_the_right_has_the_task(pw, grant, storekeeper, done):  # noqa: F811
    grant(pw.manager, "fulfillment.manage")
    _claim(storekeeper, done)
    assert claim_rows(pw.manager) == [done.pk]


def test_case_4_a_deal_without_a_lead_goes_to_the_holders(pw, grant, storekeeper, done):  # noqa: F811
    grant(pw.director, "deal.assign")
    done.manager = None
    done.save(update_fields=["manager"])
    _claim(storekeeper, done)
    assert claim_rows(storekeeper) == [done.pk]
    assert claim_rows(pw.director) == []  # appoints a lead, cannot close a claim


def _bell(user):
    response = api(user).get("/api/v1/notifications/")
    assert response.status_code == 200, response.content
    body = response.json()
    rows = body["results"] if isinstance(body, dict) else body
    return next(row for row in rows if row["event_code"] == "delivery.line_disputed")


def test_the_bell_is_a_task_only_for_a_person_who_can_close_the_claim(
    pw, storekeeper, done, django_capture_on_commit_callbacks  # noqa: F811
):
    portal = cabinet(pw.client)
    with django_capture_on_commit_callbacks(execute=True):
        response = portal.post(f"{PORTAL}/{lines(done)[0].pk}/dispute", {"reason": "Скол"}, format="json")
    assert response.status_code == 200, response.content

    closer, lead = _bell(storekeeper), _bell(pw.manager)
    assert (closer["open_work"], closer["is_read"], closer["handled_by"]) == (True, False, [])
    assert (lead["open_work"], lead["is_read"]) == (False, False)
    assert [person["assign"] for person in lead["handled_by"]] == [False]
    assert lead["handled_by"][0]["name"]

    _settle(storekeeper, done)
    assert _bell(storekeeper)["is_read"] and _bell(pw.manager)["is_read"]


def test_the_card_shows_what_the_client_claimed(pw, storekeeper, done):  # noqa: F811
    portal = cabinet(pw.client)
    response = portal.post(f"{PORTAL}/{lines(done)[0].pk}/dispute", {"reason": "Скол на корпусе"}, format="json")
    assert response.status_code == 200, response.content

    def record():
        card = api(pw.manager).get(f"/api/v1/crm/projects/{done.pk}/")
        assert card.status_code == 200, card.content
        return card.json()["delivery_lines"][0]["client_record"]

    filed = record()
    assert (filed["claim"], filed["kind"], filed["recorded_by_name"]) == ("Скол на корпусе", "", "")
    assert filed["claimed_at"]
    _settle(storekeeper, done)
    settled = record()
    assert (settled["claim"], settled["claimed_at"]) == ("Скол на корпусе", filed["claimed_at"])


def test_the_task_follows_the_lines_not_the_status_of_the_whole_delivery(pw, storekeeper, done):  # noqa: F811
    card = CARD.format(done.pk)
    claim = {"action": "claim", "line_nos": "1", "note": "Скол", **SOURCE}
    assert api(storekeeper).post(card, claim, format="multipart").status_code == 200
    settle = {"action": "settle", "line_nos": "1", "outcome": "accepted", "note": "Договорились"}
    assert api(storekeeper).post(card, settle, format="multipart").status_code == 200
    # the delivery as a whole may stay «disputed» although no line has an open claim: the row must not hang on that
    Fulfillment.objects.filter(deal=done).update(status=FulfillmentStatus.objects.get(code=F.DISPUTED))
    assert DeliveryLineStatus.DISPUTED not in {line.status for line in lines(done)}
    assert claim_rows(storekeeper) == []


def test_the_bell_reaches_a_director_who_leads_the_deal(
    pw, storekeeper, done, django_capture_on_commit_callbacks  # noqa: F811
):
    done.manager = pw.director
    done.save(update_fields=["manager"])
    reason = {"reason": "Скол на корпусе"}
    portal = cabinet(pw.client)
    with django_capture_on_commit_callbacks(execute=True):
        response = portal.post(f"{PORTAL}/{lines(done)[0].pk}/dispute", reason, format="json")
    assert response.status_code == 200, response.content
    assert pw.director.pk in heard(done)


# CLAIM-LATE-3: the list of notifications costs the same whatever the number of claims.


def _claim_rows_for(pw, reader, amount):  # noqa: F811
    """`amount` completed projects, each with an open claim on line 1 and an unread claim row of `reader`."""
    for _ in range(amount):
        deal = _deal(pw, done=True)
        DeliveryLine.objects.filter(deal=deal, line_no=1).update(status=DeliveryLineStatus.DISPUTED, remark="Скол")
        Notification.objects.create(
            user=reader,
            deal=deal,
            title="Претензия",
            message="",
            event_code="delivery.line_disputed",
            event_params={"line_no": 1},
        )


def _list_cost(user):
    with CaptureQueriesContext(connection) as queries:
        response = api(user).get("/api/v1/notifications/")
    assert response.status_code == 200, response.content
    body = response.json()
    return len(queries), body["results"] if isinstance(body, dict) else body


@pytest.mark.parametrize("who", ["lead without the right", "holder"])
def test_the_list_costs_the_same_for_one_claim_and_for_ten(pw, storekeeper, who):  # noqa: F811
    reader = pw.manager if who == "lead without the right" else storekeeper
    _claim_rows_for(pw, reader, 1)
    one, rows = _list_cost(reader)
    assert len(rows) == 1
    _claim_rows_for(pw, reader, 9)
    ten, rows = _list_cost(reader)
    assert len(rows) == 10
    assert ten == one, f"{one} queries for one claim, {ten} for ten"
    assert {row["open_work"] for row in rows} == {who == "holder"}
    assert all(bool(row["handled_by"]) == (who != "holder") for row in rows)


def test_a_read_claim_row_asks_nothing_about_its_claim(pw, storekeeper):  # noqa: F811
    _claim_rows_for(pw, pw.manager, 1)
    Notification.objects.filter(user=pw.manager).update(is_read=True)
    _, rows = _list_cost(pw.manager)
    assert (rows[0]["open_work"], rows[0]["handled_by"]) == (None, [])


# CLAIM-LATE-3: a completed project re-opens only what a claim names.


def test_on_a_completed_project_only_a_claim_stays_open(pw, storekeeper, done):  # noqa: F811
    def row(code, **params):
        deal = None if code == "supplier_order.partner_shipped" else done  # that signal is written without a deal
        return Notification.objects.create(
            user=storekeeper, deal=deal, title=code, message="", event_code=code, event_params=params
        )

    paperwork = [row("invoice.draft_created", number="INV-NONE"), row("deal.calc_assigned"), row("rfq.new")]
    claim = row("delivery.line_disputed", line_no=1)
    partner = row("supplier_order.partner_shipped", number="PO-NEVER-RECEIVED")
    DeliveryLine.objects.filter(deal=done, line_no=1).update(status=DeliveryLineStatus.DISPUTED, remark="Скол")
    _, rows = _list_cost(storekeeper)
    state = {item["id"]: (item["is_read"], item["deal"]) for item in rows}
    assert [state[item.pk][0] for item in paperwork] == [True, True, True]
    assert state[claim.pk] == (False, done.pk)
    # its project never closed it, before or after: nothing comes back with the done-rule
    assert state[partner.pk] == (False, None)
