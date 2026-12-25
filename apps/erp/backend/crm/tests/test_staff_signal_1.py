# flake8: noqa: F811  (fixtures `world`/`lookups` are imported from test_post_contract_emails)
"""STAFF-SIGNAL-1: a deal signal goes to the lead of the deal and to whoever moves next — never to every seller.

Each event is checked against the same team: `other_seller` sells but has nothing to do with the deal and must stay quiet.
"""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone

from accounts.models import CompanyRole, CustomUser
from accounts.testing import make_own_company
from crm.models import ActivityLog, Fulfillment, FulfillmentStatus, Payment
from crm.services import deal_notifications as dn
from crm.services.deal_emails import email_payment_received
from crm.services.deal_recipients import deal_event_recipients
from crm.tests.test_post_contract_emails import _invoice, _member, lookups, world  # noqa: F401  (fixtures)
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def _person(world, email, *permissions, **flags):
    user = _member(world["seller_co"], email, can_sell=True)
    if flags:
        CustomUser.objects.filter(pk=user.pk).update(**flags)
        user.refresh_from_db()
    if permissions:
        role = CompanyRole.objects.create(company=world["seller_co"], name=email, permissions=list(permissions))
        user.memberships.get(company=world["seller_co"]).company_roles.add(role)
    return user


@pytest.fixture
def team(world, settings):
    make_own_company(world["seller_co"])
    settings.OWN_COMPANY_ID = world["seller_co"].pk
    settings.PLATFORM_PUBLIC_URL = "https://platform.example"
    lead = _person(world, "lead@sig.test")
    deal = world["deal"]
    deal.assigned_to = lead
    deal.is_project = True
    deal.number = "PR-7"
    deal.save(update_fields=["assigned_to", "is_project", "number"])
    return {
        "lead": lead,
        "other_seller": _person(world, "other@sig.test"),
        "issuer": _person(world, "issuer@sig.test", "finance.invoice"),
        "cashier": _person(world, "cashier@sig.test", "finance.payment"),
        "assigner": _person(world, "head@sig.test", "deal.assign"),
        "act_maker": _person(world, "acts@sig.test", "fulfillment.act"),
        "logistician": _person(world, "logistics@sig.test", "fulfillment.manage"),
        "robot": _person(world, "robot@sig.test", "deal.assign", "finance.invoice", is_service=True),
        "root": _person(world, "root@sig.test", "finance.payment", "fulfillment.manage", is_superuser=True),
    }


def _names(team, ids):
    return {name for name, user in team.items() if user.pk in set(ids)}


def _bell(team, event_code):
    return _names(team, Notification.objects.filter(event_code=event_code).values_list("user_id", flat=True))


def _unassign(world):
    world["deal"].assigned_to = None
    world["deal"].save(update_fields=["assigned_to"])


def _paid_invoice(world, team, *, issued_by="issuer", recorded_by="cashier"):
    invoice = _invoice(world, "PAID", paid=Decimal("112"))
    ActivityLog.objects.create(
        action="issued",
        event_code="invoice.issued",
        event_params={"number": invoice.number},
        user=team[issued_by],
        deal=invoice.deal,
    )
    payment = Payment.objects.create(
        invoice=invoice, amount=Decimal("112"), paid_at=timezone.localdate(), recorded_by=team[recorded_by]
    )
    return invoice, payment


def _letters(team, payment, capture):
    with patch("notifications.tasks.send_transactional_email") as mail, capture(execute=True):
        email_payment_received(payment)
    by_email = {user.email: name for name, user in team.items()}
    return {by_email[call.kwargs["to"][0]]: call.args[1] for call in mail.delay.call_args_list}


def test_payment_letter_goes_to_the_lead_and_the_issuer_only(world, team, django_capture_on_commit_callbacks):
    invoice, payment = _paid_invoice(world, team)

    letters = _letters(team, payment, django_capture_on_commit_callbacks)

    assert set(letters) == {"lead", "issuer"}
    # a working Platform link: the invoice card for who may read invoices, else the project
    assert letters["issuer"]["open_url"] == f"https://platform.example/eds/payments/{invoice.pk}?panel=open&tab=payment"
    assert letters["issuer"]["opens_invoice"] is True
    assert letters["lead"]["open_url"] == "https://platform.example/eds/projects/PR-7"
    assert letters["lead"]["opens_invoice"] is False


def test_payment_bell_matches_the_letter(world, team):
    _, payment = _paid_invoice(world, team)
    dn.notify_payment_recorded(payment)
    assert _bell(team, "payment.recorded") == {"lead", "issuer"}


def test_the_one_who_recorded_the_payment_is_not_told_about_it(world, team, django_capture_on_commit_callbacks):
    _, payment = _paid_invoice(world, team, recorded_by="issuer")
    assert set(_letters(team, payment, django_capture_on_commit_callbacks)) == {"lead"}


def test_a_gone_issuer_is_replaced_by_the_holders_of_the_invoice_right(world, team, django_capture_on_commit_callbacks):
    _, payment = _paid_invoice(world, team, issued_by="other_seller")
    CustomUser.objects.filter(pk=team["other_seller"].pk).update(is_active=False)
    assert set(_letters(team, payment, django_capture_on_commit_callbacks)) == {"lead", "issuer"}


def test_a_deal_nobody_leads_goes_to_those_who_appoint_a_lead(world, team):
    _unassign(world)
    assert _names(team, deal_event_recipients(world["deal"], event="test")) == {"assigner"}


@pytest.mark.parametrize("gone", [{"is_active": False}, {"is_service": True}])
def test_a_lead_who_cannot_act_is_no_lead(world, team, gone):
    CustomUser.objects.filter(pk=team["lead"].pk).update(**gone)
    world["deal"].refresh_from_db()
    assert _names(team, deal_event_recipients(world["deal"], event="test")) == {"assigner"}


def test_an_owner_holding_the_right_through_a_role_is_the_last_resort(world, team):
    _unassign(world)
    CustomUser.objects.filter(pk=team["assigner"].pk).update(is_superuser=True)
    assert _names(team, deal_event_recipients(world["deal"], event="test")) == {"assigner"}


def test_the_fallback_skips_the_one_who_caused_the_event(world, team):
    """The only holder of `deal.assign` caused it — the chain goes on to `deal.manage`."""
    _unassign(world)
    team["manager"] = _person(world, "manager@sig.test", "deal.manage")
    ids = deal_event_recipients(world["deal"], event="test", actor_id=team["assigner"].pk)
    assert _names(team, ids) == {"manager"}


def test_only_the_actor_left_is_silent(world, team, caplog):
    """STAFF-SIGNAL-2: the responsible person did it themself — nothing to warn about."""
    _unassign(world)
    with caplog.at_level("WARNING", logger="crm.services.deal_recipients"):
        ids = deal_event_recipients(world["deal"], event="test.event", actor_id=team["assigner"].pk)
    assert ids == []
    assert [r for r in caplog.records if r.name == "crm.services.deal_recipients"] == []


def test_nobody_to_tell_is_written_to_the_log(world, team, caplog):
    _unassign(world)
    CustomUser.objects.filter(pk=team["assigner"].pk).update(is_active=False)
    with caplog.at_level("WARNING", logger="crm.services.deal_recipients"):
        ids = deal_event_recipients(world["deal"], event="test.event", actor_id=team["lead"].pk)
    assert ids == []
    messages = [r.getMessage() for r in caplog.records if r.name == "crm.services.deal_recipients"]
    assert messages == [f"deal event test.event of deal {world['deal'].pk} has no staff recipient"]


def test_act_signed(world, team, django_capture_on_commit_callbacks):
    from crm.models import Act, ActStatus

    invoice, _ = _paid_invoice(world, team)
    act = Act.objects.create(
        deal=world["deal"],
        invoice=invoice,
        number="ACT-SIG-1",
        status=ActStatus.objects.get_or_create(code="SIGNED", defaults={"name": "Signed", "sort_order": 30})[0],
        issuer_signer=team["act_maker"],
    )
    dn.notify_act_signed(act, world["buyer_user"])
    assert _bell(team, "act.signed") == {"lead", "act_maker"}


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [("ACCEPTED", {"lead", "act_maker"}), ("DISPUTED", {"lead", "logistician"})],
)
def test_the_clients_answer_to_a_delivery(world, team, status_code, expected):
    fulfillment = Fulfillment.objects.create(
        deal=world["deal"],
        contract=world["contract"],
        status=FulfillmentStatus.objects.get_or_create(code=status_code, defaults={"name": "x", "sort_order": 1})[0],
    )
    dn.notify_fulfillment_status(fulfillment, status_code, None)
    assert _bell(team, "fulfillment.status_changed") == expected


def test_overdue_delivery(world, team):
    fulfillment = Fulfillment.objects.create(
        deal=world["deal"],
        contract=world["contract"],
        status=FulfillmentStatus.objects.get_or_create(code="SHIPPED", defaults={"name": "x", "sort_order": 1})[0],
        expected_delivery_date=timezone.localdate() - timedelta(days=3),
    )
    dn.notify_delivery_overdue(fulfillment)
    assert _bell(team, "fulfillment.overdue") == {"lead", "logistician"}
    assert Notification.objects.filter(event_code="fulfillment.overdue", user=world["buyer_user"]).exists()


def test_client_payment_proof(world, team):
    from portal.services.client_feedback import _notify_proof

    invoice = _invoice(world, "ISSUED")
    confirmation = type("Proof", (), {"pk": 1})()
    _notify_proof(invoice, confirmation)
    assert _bell(team, "payment.proof_received") == {"lead", "cashier"}


def test_client_quote_comment(world, team):
    from portal.services.client_feedback import _notify_comment

    _notify_comment(world["quote_item"].quote, "Q-1", "why")
    assert _bell(team, "quote.client_commented") == {"lead"}


def test_disputed_delivery_line(world, team):
    from sales.services.delivery_lines import _notify_dispute

    line = type("Line", (), {"deal": world["deal"], "deal_id": world["deal"].pk, "line_no": 1, "title": "x"})()
    _notify_dispute(line, "broken")
    assert _bell(team, "delivery.line_disputed") == {"lead", "logistician"}


@pytest.mark.parametrize(("led", "expected"), [(True, {"lead"}), (False, {"assigner"})])
def test_new_request(world, team, django_capture_on_commit_callbacks, led, expected):
    from notifications.signals import notify_new_request

    if not led:
        _unassign(world)
    with patch("notifications.tasks.send_transactional_email") as mail:
        with django_capture_on_commit_callbacks(execute=True):
            notify_new_request(world["deal"])

    assert _bell(team, "rfq.new") == expected
    assert [call.kwargs["to"] for call in mail.delay.call_args_list] == [[team[name].email] for name in expected]
    assert mail.delay.call_args_list[0].args[1]["deal_url"] == "https://platform.example/eds/projects/PR-7"
