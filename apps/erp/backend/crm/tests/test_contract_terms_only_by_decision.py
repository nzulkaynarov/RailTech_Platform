"""CONTRACT-TERMS-2: the terms of a deal contract change only through the decision of the «Право» zone holder; the other
fields of a contract change by the contract actions, not by the general update."""

from unittest.mock import patch

import pytest
from django.contrib.admin.sites import site
from django.test import RequestFactory
from integration.tests import world

from core.models.master_data import Currency
from crm.constants import ContractStatusCode as S
from crm.constants import QuoteStatusCode
from crm.models import ActivityLog, Contract
from crm.services import contract_templates as templates
from crm.tests.projects_world import api, contract_in, eds_registry, pw, scan  # noqa: F401
from crm.tests.test_contract_templates import BODY, _signer, approver, make_template, post  # noqa: F401

pytestmark = pytest.mark.django_db

CONTRACTS = "/api/v1/crm/contracts/"
TERMS = "Оплата в течение тридцати дней"


@pytest.fixture(autouse=True)
def _no_pdf():
    with patch("crm.tasks.render_document_pdf.delay"):
        yield


def state(contract) -> dict:
    return Contract.objects.filter(pk=contract.pk).values().get()


def refused(response, code):
    assert (response.status_code, response.json()["detail"]) == (409, code), response.content


@pytest.mark.parametrize("status", [S.DRAFT, S.PENDING_CLIENT, S.SIGNED])
@pytest.mark.parametrize("method", ["patch", "put"])
def test_the_general_update_does_not_change_the_terms(pw, status, method):  # noqa: F811
    contract = contract_in(pw, status, notes="Прежний текст")
    before = state(contract)
    body = {"deal": pw.deal.pk, "quote": pw.quote.pk, "notes": "Другой текст"}

    response = getattr(api(pw.director), method)(f"{CONTRACTS}{contract.pk}/", body, format="json")

    refused(response, "CONTRACT_TERMS_BY_DECISION")
    assert state(contract) == before


@pytest.mark.parametrize("field", ["deal", "quote", "currency", "valid_from", "valid_until", "signed_file"])
def test_the_general_update_does_not_change_what_the_contract_actions_write(pw, field):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    other_deal = world.make_deal(pw.client, title="Другая поставка")
    other_quote = world.add_quote(other_deal, 1, QuoteStatusCode.APPROVED, "100")
    usd = world.lookup(Currency, "USD")
    value, fmt = {
        "deal": (other_deal.pk, "json"),
        "quote": (other_quote.pk, "json"),
        "currency": (usd.pk, "json"),
        "valid_from": ("2020-01-01", "json"),
        "valid_until": ("2099-12-31", "json"),
        "signed_file": (scan(), "multipart"),
    }[field]
    before = state(contract)

    response = api(pw.director).patch(f"{CONTRACTS}{contract.pk}/", {field: value}, format=fmt)

    refused(response, "CONTRACT_FIELD_BY_ACTION")
    assert state(contract) == before


def test_an_update_that_repeats_the_stored_values_is_not_a_refusal(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED, notes="Прежний текст\n")
    before = state(contract)
    url = f"{CONTRACTS}{contract.pk}/"
    shown = api(pw.director).get(url).json()
    body = {name: shown[name] for name in ("deal", "quote", "currency", "valid_from", "valid_until", "notes")}

    response = api(pw.director).put(url, body, format="json")

    assert response.status_code == 200, response.content
    assert state(contract) == before


def test_a_contract_is_not_created_by_a_general_post(pw):  # noqa: F811
    body = {"deal": pw.deal.pk, "quote": pw.quote.pk, "notes": TERMS}

    refused(api(pw.director).post(CONTRACTS, body, format="json"), "CONTRACT_FROM_QUOTE_ONLY")

    assert not Contract.objects.filter(deal=pw.deal).exists()


def test_forming_a_contract_from_a_quote_takes_no_terms(pw):  # noqa: F811
    make_template(pw)
    url = f"{CONTRACTS}generate-from-quote/"

    refused(
        api(pw.director).post(url, {"quote_id": pw.quote.pk, "notes": TERMS}, format="json"),
        "CONTRACT_TERMS_BY_DECISION",
    )
    assert not Contract.objects.filter(deal=pw.deal).exists()

    formed = api(pw.director).post(url, {"quote_id": pw.quote.pk, "notes": ""}, format="json")
    assert formed.status_code == 201, formed.content
    assert Contract.objects.get(deal=pw.deal).notes == ""


def test_the_admin_form_does_not_edit_the_terms(pw):  # noqa: F811
    request = RequestFactory().get("/")
    request.user = pw.admin
    contract = contract_in(pw, S.DRAFT)

    assert "notes" in site._registry[Contract].get_readonly_fields(request, contract)


def extra_terms(pw, contract) -> dict:  # noqa: F811
    return api(pw.accountant).get(f"/api/v1/crm/projects/{contract.deal_id}/").json()["contract"]["extra_terms"]


def ask_and_decide(pw, approver, contract, text, approve):  # noqa: F811
    assert post(pw.accountant, contract, "request-deviation", {"text": text}).status_code == 200
    assert post(approver, contract, "decide-deviation", {"approve": approve}).status_code == 200
    contract.refresh_from_db()


def test_the_card_says_whether_the_text_in_force_was_approved(pw, approver):  # noqa: F811
    contract = contract_in(pw, S.DRAFT, notes="Набранный вручную текст")
    assert extra_terms(pw, contract)["approved"] is False

    ask_and_decide(pw, approver, contract, TERMS, approve=False)
    assert extra_terms(pw, contract)["approved"] is False  # a rejected request approves nothing

    ask_and_decide(pw, approver, contract, TERMS, approve=True)
    assert (contract.notes, extra_terms(pw, contract)["approved"]) == (TERMS, True)

    ask_and_decide(pw, approver, contract, "Другие условия", approve=False)
    assert extra_terms(pw, contract)["approved"] is True  # the approved text stays in force


def test_a_text_other_than_the_approved_one_is_not_called_approved(pw, approver):  # noqa: F811
    contract = contract_in(pw, S.DRAFT)
    ask_and_decide(pw, approver, contract, TERMS, approve=True)
    Contract.objects.filter(pk=contract.pk).update(notes="Иной текст")
    assert extra_terms(pw, contract)["approved"] is False

    ask_and_decide(pw, approver, contract, "Ещё один запрос", approve=False)
    assert extra_terms(pw, contract)["approved"] is False


@pytest.mark.parametrize(
    "body, printed",
    [
        (BODY, False),
        (BODY.replace("{{doc.totals}}", "{{doc.totals}}{{doc.notes}}"), True),
    ],
)
def test_the_card_says_whether_the_body_has_a_place_for_the_terms(pw, body, printed):  # noqa: F811
    contract = contract_in(pw, S.DRAFT, notes="Набранный вручную текст", frozen_template_body=body)

    shown = extra_terms(pw, contract)

    assert (shown["approved"], shown["printed"]) == (False, printed)
    assert not ActivityLog.objects.filter(entity_type="contract", entity_id=contract.pk).exists()
    assert templates.terms_in_force(contract) is False
