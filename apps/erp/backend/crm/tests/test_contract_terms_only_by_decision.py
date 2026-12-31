"""CONTRACT-TERMS-2: the terms of a deal contract change only through the decision of the «Право» zone holder; the other
fields of a contract change by the contract actions, not by the general update."""

from unittest.mock import patch

import pytest
from django.forms import CheckboxInput, FileInput, MultiWidget
from django.urls import reverse
from documents.models.documents import DocumentTemplate
from integration.tests import world

from core.models.master_data import Currency
from crm.constants import ContractStatusCode as S
from crm.constants import QuoteStatusCode
from crm.models import ActivityLog, Contract, ContractStatus
from crm.services import contract_templates as templates
from crm.services.documents.contract_sheet import save_issue
from crm.tests.projects_world import api, contract_in, eds_registry, pw, scan  # noqa: F401
from crm.tests.test_contract_templates import BODY, _signer, approver, make_template, post  # noqa: F401
from crm.tests.test_extra_terms import printed as printed_text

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


PLACE = BODY.replace("{{doc.totals}}", "{{doc.totals}}{{doc.notes}}")
TYPED = "Набранный вручную текст"


def _company_template(pw, body):  # noqa: F811
    """The live template of the quote's seller, the one a contract without a frozen body is printed from."""
    pw.quote.seller_company = pw.own
    pw.quote.save(update_fields=["seller_company"])
    return make_template(pw, body=body)


@pytest.mark.parametrize("body, place", [(BODY, False), (PLACE, True)])
def test_without_a_frozen_body_the_live_template_decides_the_place(pw, body, place):  # noqa: F811
    _company_template(pw, body)
    contract = contract_in(pw, S.DRAFT, notes=TYPED)

    assert extra_terms(pw, contract)["printed"] is place
    assert (TYPED in printed_text(contract, ())) is place


@pytest.mark.parametrize("issued, now, place", [(PLACE, BODY, True), (BODY, PLACE, False)])
def test_an_issued_sheet_decides_the_place_by_its_own_text(pw, approver, issued, now, place):  # noqa: F811
    template = _company_template(pw, issued)
    contract = contract_in(pw, S.DRAFT, notes=TYPED)
    ask_and_decide(pw, approver, contract, TERMS, approve=False)  # the card of a sent contract keeps the block
    contract.status = world.lookup(ContractStatus, S.PENDING_CLIENT)
    save_issue(contract, ["status", "updated_at"])
    DocumentTemplate.objects.filter(pk=template.pk).update(body_html=now)

    assert extra_terms(pw, contract)["printed"] is place
    assert (TYPED in printed_text(contract, ())) is place


@pytest.mark.parametrize("status", [S.DRAFT, S.PENDING_CLIENT, S.SIGNED])
def test_a_contract_is_not_removed_by_a_general_delete(pw, status):  # noqa: F811
    contract = contract_in(pw, status)

    refused(api(pw.director).delete(f"{CONTRACTS}{contract.pk}/"), "CONTRACT_NOT_DELETABLE")

    assert Contract.objects.filter(pk=contract.pk).exists()


# ── the admin form of a contract is for looking ──────────────────────────────────────────────────────────────────────


def _posted(form) -> dict:
    """What a browser sends for the form as it was opened."""
    data = {}
    for bound in form:
        widget, value = bound.field.widget, bound.value()
        if isinstance(widget, MultiWidget):
            data.update({f"{bound.name}_{i}": part or "" for i, part in enumerate(widget.decompress(value))})
        elif isinstance(widget, CheckboxInput):
            data.update({bound.name: "on"} if value else {})
        elif not isinstance(widget, FileInput):
            data[bound.name] = "" if value is None else value
    return data


def _admin_value(pw, field):  # noqa: F811
    """A valid value other than the stored one, as the form would post it."""
    moment = {f"{field}_0": "2020-01-01", f"{field}_1": "10:00:00"}
    if field.endswith("_at"):
        return moment
    if field in ("deal", "quote"):
        deal = world.make_deal(pw.client, title="Другая поставка")
        other = deal if field == "deal" else world.add_quote(deal, 1, QuoteStatusCode.APPROVED, "100")
        return {field: other.pk}
    if field == "currency":
        return {field: world.lookup(Currency, "USD").pk}
    if field == "status":
        return {field: world.lookup(ContractStatus, S.CANCELLED).pk}
    if field == "template":
        return {field: make_template(pw, name="Другой шаблон").pk}
    if field in ("signed_file", "pdf_file"):
        return {field: scan()}
    if field.endswith(("_by", "_signer")):
        return {field: pw.director.pk}
    other = {
        "total_amount": "1.00",
        "template_edition": 9,
        "deviation_decision": "approved",
        "wording_selections": '{"contract_extra_terms_text": "other"}',
        "sheet_snapshot": '{"body": "other"}',
        "valid_from": "2020-01-01",
        "valid_until": "2099-12-31",
    }
    return {field: other.get(field, "other")}


@pytest.mark.parametrize(
    "field",
    [
        "number",
        "status",
        "deal",
        "quote",
        "total_amount",
        "currency",
        "pdf_file",
        "signed_file",
        "notes",
        "frozen_template_body",
        "wording_selections",
        "sheet_snapshot",
        "template",
        "template_edition",
        "deviation_text",
        "deviation_requested_by",
        "deviation_requested_at",
        "deviation_decision",
        "deviation_decided_by",
        "deviation_decided_at",
        "valid_from",
        "valid_until",
        "client_signer",
        "client_signed_at",
        "manager_signer",
        "manager_signed_at",
    ],
)
def test_the_admin_form_does_not_change_a_contract(pw, client, field):  # noqa: F811
    contract = contract_in(
        pw, S.DRAFT, notes="Прежний текст", frozen_template_body=BODY, template=make_template(pw), template_edition=1
    )
    client.force_login(pw.admin)
    url = reverse("admin:sales_contract_change", args=[contract.pk])
    opened = client.get(url)
    assert opened.status_code == 200
    data = _posted(opened.context["adminform"].form) | _admin_value(pw, field)
    before = state(contract)

    client.post(url, data)

    assert state(contract) == before


def test_the_admin_does_not_remove_a_contract(pw, client):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    client.force_login(pw.admin)

    client.post(reverse("admin:sales_contract_delete", args=[contract.pk]), {"post": "yes"})
    client.post(
        reverse("admin:sales_contract_changelist"),
        {"action": "delete_selected", "_selected_action": [contract.pk], "post": "yes"},
    )

    assert Contract.objects.filter(pk=contract.pk).exists()
