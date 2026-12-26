"""WAY-TAILS-1: what a viewer can do with an invoice is the server's answer, not the screen's own rule.

Issuing and sending an invoice need `finance.invoice`, recording a payment needs `finance.payment`; the Platform section
«Счета и оплаты» is open for both, so the card, the board and the project card say it per viewer and name who can.
"""

import pytest
from integration.tests import world as w

from crm.constants import ContractStatusCode as S
from crm.constants import InvoiceStatusCode
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db

CARD = "/api/v1/finance/receivables/{id}/"
BOARD = "/api/v1/finance/receivables/"
PROJECT = "/api/v1/crm/projects/{id}/"


@pytest.fixture
def money(pw, grant):  # noqa: F811
    """`accountant` issues invoices, `director` records payments; neither holds the other right."""
    grant(pw.accountant, "finance.invoice", "finance.view")
    grant(pw.director, "finance.payment", "finance.view")
    contract = contract_in(pw, S.SIGNED)
    draft = w.add_invoice(pw.deal, InvoiceStatusCode.DRAFT, total="5", contract=contract)
    issued = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    return draft, issued


def _get(user, url):
    response = api(user).get(url)
    assert response.status_code == 200, response.content
    return response.json()


def test_invoice_card_says_what_this_viewer_can_do(pw, money):  # noqa: F811
    draft, issued = money
    issuer_draft = _get(pw.accountant, CARD.format(id=draft.id))
    assert (issuer_draft["can_issue"], issuer_draft["can_send"]) == (True, False)
    issuer_card = _get(pw.accountant, CARD.format(id=issued.id))
    assert (
        issuer_card["can_issue"],
        issuer_card["can_send"],
        issuer_card["can_confirm"],
    ) == (False, True, False)
    for url in (CARD.format(id=draft.id), CARD.format(id=issued.id)):
        payer = _get(pw.director, url)
        assert (payer["can_issue"], payer["can_send"]) == (False, False)
    assert _get(pw.director, CARD.format(id=issued.id))["can_confirm"] is True


def test_invoice_card_names_who_can(pw, money):  # noqa: F811
    draft, _ = money
    card = _get(pw.director, CARD.format(id=draft.id))
    assert [p["id"] for p in card["who_can"]["invoice"]] == [pw.accountant.id]
    assert [p["id"] for p in card["who_can"]["pay"]] == [pw.director.id]


def test_board_says_whether_the_viewer_records_payments(pw, money):  # noqa: F811
    assert _get(pw.director, BOARD)["can_confirm"] is True
    assert _get(pw.accountant, BOARD)["can_confirm"] is False


def test_project_card_offers_sending_an_invoice_only_to_its_issuer(pw, money):  # noqa: F811
    draft, issued = money

    def offered(user):
        return {i["id"]: i["can_send"] for i in _get(user, PROJECT.format(id=pw.deal.id))["invoices"]}

    assert offered(pw.accountant) == {draft.id: False, issued.id: True}
    assert offered(pw.director) == {draft.id: False, issued.id: False}
