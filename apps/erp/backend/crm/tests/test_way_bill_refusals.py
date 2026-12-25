# flake8: noqa: F811  (fixture `pw` is imported from the projects test world)
"""WAY-BILL-1: refusals of the invoice and act window name the way out, and a printed signature names a person.

Each «Отправка» window refuses a staff member without the right the way its action does: 403 `ROLE_NOT_PERMITTED` with
`who_can`. The window description carries the counterparty, whose card is where a missing recipient is added.
A signature on a printed document is «name, job title» from the person record, never a login or e-mail.
"""

import pytest
from django.utils import timezone
from integration.tests import world as w

from crm.constants import ActStatusCode, ContractStatusCode, InvoiceStatusCode
from crm.tests.projects_world import api, pw  # noqa: F401

pytestmark = pytest.mark.django_db

WINDOWS = {
    "invoice_send": "/api/v1/crm/invoices/{invoice}/send-window/",
    "act_before_issue": "/api/v1/crm/invoices/{invoice}/act-send-window/",
    "act_send": "/api/v1/crm/acts/{act}/send-window/",
    "contract_send": "/api/v1/crm/contracts/{contract}/send-window/",
}


@pytest.fixture
def docs(pw, grant):
    contract = w.add_contract(pw.deal, pw.quote, ContractStatusCode.DRAFT)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5000000", contract=contract)
    act = w.add_act(pw.deal, ActStatusCode.ISSUED, contract=contract, invoice=invoice)
    grant(pw.accountant, "finance.invoice")
    for user, first, last in ((pw.director, "Дина", "Директорова"), (pw.accountant, "Борис", "Счётов")):
        user.first_name, user.last_name = first, last
        user.save(update_fields=["first_name", "last_name"])
    return {"contract": contract.pk, "invoice": invoice.pk, "act": act.pk}


@pytest.mark.parametrize(
    "window, holders",
    [
        ("invoice_send", {"Борис Счётов"}),
        ("act_before_issue", {"Борис Счётов", "Дина Директорова"}),
        ("act_send", {"Борис Счётов", "Дина Директорова"}),
        ("contract_send", {"Борис Счётов", "Дина Директорова"}),
    ],
)
def test_send_window_refusal_names_who_can(pw, docs, window, holders):
    response = api(pw.manager).get(WINDOWS[window].format(**docs))

    assert response.status_code == 403, response.content
    body = response.json()
    assert body["detail"] == "ROLE_NOT_PERMITTED"
    assert {person["name"] for person in body["who_can"]} == holders
    assert "@" not in str(body["who_can"])


@pytest.mark.parametrize("window", sorted(WINDOWS))
def test_outsider_gets_no_staff_names(pw, docs, window):
    response = api(pw.outsider).get(WINDOWS[window].format(**docs))

    assert response.status_code in (403, 404)
    assert "who_can" not in response.json()


def test_window_names_the_counterparty_whose_card_takes_a_recipient(pw, docs):
    body = api(pw.accountant).get(WINDOWS["act_send"].format(**docs)).json()

    assert body["counterparty_id"] == pw.client.pk


def _signed_by(user):
    """The signer's login differs from their name: only the name and job title may reach the paper."""
    user.first_name, user.last_name, user.position = "Дина", "Директорова", "Директор"
    user.username = "dina-login"
    user.save(update_fields=["first_name", "last_name", "position", "username"])
    return user


def _strings(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _strings(value)
    elif isinstance(node, str):
        yield node


@pytest.mark.parametrize("renderer", ["rt_docs", "template"])
def test_act_signature_prints_name_and_job_title_never_the_login(pw, renderer):
    from django.template.loader import render_to_string

    from crm.services.documents.rt_documents import _act_signatures

    contract = w.add_contract(pw.deal, pw.quote, ContractStatusCode.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.PAID, total="5000000", contract=contract)
    signer = _signed_by(pw.director)
    act = w.add_act(
        pw.deal,
        ActStatusCode.ISSUED,
        contract=contract,
        invoice=invoice,
        issuer_signer=signer,
        issuer_signed_at=timezone.now(),
    )

    if renderer == "rt_docs":
        text = " ".join(_strings(_act_signatures(act, pw.own, None)))
    else:
        text = render_to_string("crm/blocks/_signatures_act.html", {"act": act, "company": pw.client})

    assert "Дина Директорова, Директор" in text
    assert "dina-login" not in text and signer.email not in text


def test_contract_signature_block_has_no_login_or_email(pw):
    from django.template.loader import render_to_string

    signer = _signed_by(pw.director)
    contract = w.add_contract(
        pw.deal,
        pw.quote,
        ContractStatusCode.SIGNED,
        manager_signer=signer,
        manager_signed_at=timezone.now(),
    )

    text = render_to_string("crm/blocks/_requisites_and_signatures.html", {"contract": contract, "company": pw.client})

    assert "Дина Директорова, Директор" in text
    assert "dina-login" not in text and signer.email not in text


def test_signer_without_a_name_prints_no_line(pw):
    from accounts.services.staff_position import signature_line

    assert signature_line(pw.director) == ""
