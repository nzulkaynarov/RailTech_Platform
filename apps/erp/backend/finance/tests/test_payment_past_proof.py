"""PAY-LINK-1: a payment recorded past a client's pending payment proof.

While a proof is pending the server takes money only with an explicit answer about it: the proof being paid
(`confirmation_id`) or «another payment» (`other_payment`). Silence is refused — otherwise the proof stays pending
for ever while the balance is already reduced.
"""

import io

import pytest
from django.core.management import call_command
from finance.models import PaymentConfirmation
from finance.tests.test_receivables import _attach, _client, _confirm
from finance.tests.test_receivables import world as money_world  # noqa: F401

from crm.models import Payment
from crm.tests.test_record_payment_back_office import world as base_world  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(money_world):  # noqa: F811
    return money_world


def _proof(world, name="pp.pdf", **body):
    assert _attach(world["finance"], world["invoice"].pk, name, **body).status_code == 201
    return PaymentConfirmation.objects.order_by("-id").first()


def _record(user, invoice_id, **body):
    payload = {"amount": "112.00", "paid_at": "2026-01-10"}
    payload.update(body)
    return _client(user).post(f"/api/v1/crm/invoices/{invoice_id}/record-payment/", payload, format="json")


def test_payment_without_a_proof_id_is_refused_while_a_proof_is_pending(world):
    proof = _proof(world)

    response = _confirm(world["finance"], world["invoice"].pk)

    assert (response.status_code, response.json()["detail"]) == (409, "PAYMENT_PROOF_PENDING")
    assert not Payment.objects.filter(invoice=world["invoice"]).exists()
    proof.refresh_from_db()
    assert proof.status == PaymentConfirmation.Status.PENDING


def test_the_second_door_record_payment_holds_the_same_rule(world):
    _proof(world)

    response = _record(world["finance"], world["invoice"].pk)

    assert (response.status_code, response.json()["detail"]) == (409, "PAYMENT_PROOF_PENDING")
    assert not Payment.objects.filter(invoice=world["invoice"]).exists()
    assert _record(world["finance"], world["invoice"].pk, other_payment=True).status_code == 201


def test_another_payment_is_recorded_when_said_so_and_the_proof_keeps_waiting(world):
    proof = _proof(world)

    response = _confirm(world["finance"], world["invoice"].pk, amount="12.00", other_payment=True)

    assert response.status_code == 200, response.content
    proof.refresh_from_db()
    assert (proof.status, proof.payment_id) == (PaymentConfirmation.Status.PENDING, None)
    assert response.json()["balance_due"] == "100.00"


def test_partial_payment_against_a_proof_resolves_it(world):
    proof = _proof(world)

    response = _confirm(world["finance"], world["invoice"].pk, amount="12.00", confirmation_id=proof.pk)

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["balance_due"]) == ("PARTIAL", "100.00")
    proof.refresh_from_db()
    assert proof.status == PaymentConfirmation.Status.CONFIRMED and proof.payment.amount == 12
    # The next payment has nothing pending to answer about.
    assert _confirm(world["finance"], world["invoice"].pk, amount="100.00").status_code == 200


def test_repeat_of_a_recorded_payment_stays_idempotent_after_a_new_proof(world):
    first = _confirm(world["finance"], world["invoice"].pk, amount="12.00", reference="BANK-1")
    assert first.status_code == 200
    _proof(world)

    again = _confirm(world["finance"], world["invoice"].pk, amount="12.00", reference="BANK-1")

    assert again.status_code == 200 and again.json()["replayed"] is True
    assert Payment.objects.filter(invoice=world["invoice"]).count() == 1


def test_overpayment_is_still_refused_with_either_answer(world):
    proof = _proof(world)
    for body in ({"other_payment": True}, {"confirmation_id": proof.pk}):
        response = _confirm(world["finance"], world["invoice"].pk, amount="112.01", **body)
        assert (response.status_code, response.json()["detail"]) == (409, "PAYMENT_EXCEEDS_BALANCE_DUE")


def test_one_payment_does_not_confirm_two_proofs(world):
    first, second = _proof(world, "a.pdf"), _proof(world, "a-again.pdf")
    body = {"amount": "12.00", "reference": "BANK-7"}
    assert _confirm(world["finance"], world["invoice"].pk, confirmation_id=first.pk, **body).status_code == 200

    response = _confirm(world["finance"], world["invoice"].pk, confirmation_id=second.pk, **body)

    assert (response.status_code, response.json()["detail"]) == (409, "PAYMENT_REFERENCE_CONFLICT")
    second.refresh_from_db()
    assert second.status == PaymentConfirmation.Status.PENDING


def test_stuck_proofs_command_lists_only_proofs_older_than_a_payment_without_one(world):
    invoice = world["invoice"]
    stuck = _proof(world, "stuck.pdf")
    assert _confirm(world["finance"], invoice.pk, amount="12.00", other_payment=True).status_code == 200
    _proof(world, "after.pdf")  # received after the payment: an ordinary pending proof
    before = list(PaymentConfirmation.objects.values_list("pk", "status", "payment_id").order_by("pk"))

    out = io.StringIO()
    call_command("list_stuck_payment_proofs", stdout=out)

    text = out.getvalue()
    assert invoice.number in text and f"proofs={stuck.pk} " in text
    assert "total: 1" in text
    assert list(PaymentConfirmation.objects.values_list("pk", "status", "payment_id").order_by("pk")) == before


def test_stuck_proofs_command_ignores_a_payment_made_against_a_proof(world):
    first = _proof(world, "a.pdf")
    _proof(world, "b.pdf")
    assert _confirm(world["finance"], world["invoice"].pk, amount="12.00", confirmation_id=first.pk).status_code == 200

    out = io.StringIO()
    call_command("list_stuck_payment_proofs", stdout=out)

    assert "total: 0" in out.getvalue()
