"""CONTRACT-TERMS-1: additional conditions of a contract outside templates, by the same request and decision as a
template deviation."""

import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone
from documents.models.documents import DocumentTemplate
from integration.models import CommercialSigningRequest as Request
from integration.models import CrmUserMapping
from integration.services.eds_inbound import apply_signing_decided
from parties.models.company_settings import CompanySettings
from pypdf import PdfReader

from crm.constants import ContractStatusCode as S
from crm.models import ActivityLog, Contract, Quote
from crm.services import contract_flow, contract_original
from crm.services import contract_templates as templates
from crm.services.contracts import _render_contract_pdf
from crm.services.signing_outbound import SigningRequestError, request_commercial_signing
from crm.tests.projects_world import api, collect_visas, contract_in, eds_registry, pw, scan  # noqa: F401
from crm.tests.test_commercial_signing import _signed, _version_of
from crm.tests.test_contract_remarks import world  # noqa: F401
from crm.tests.test_contract_templates import BODY, _signer, approver, make_template, post  # noqa: F401
from crm.tests.test_signing_after_client_edition import (
    _accept,
    _asked_version,
    _card,
    _new_edition,
    _remark,
    _withdrawals,
)

pytestmark = pytest.mark.django_db

TERMS = "Оплата в течение тридцати дней"


@pytest.fixture(autouse=True)
def _no_pdf():
    with patch("crm.tasks.render_document_pdf.delay"):
        yield


def draft(pw, **fields) -> Contract:  # noqa: F811
    return contract_in(pw, S.DRAFT, **fields)


def ask(pw, contract, text=TERMS):  # noqa: F811
    response = post(pw.accountant, contract, "request-deviation", {"text": text})
    assert response.status_code == 200, response.content


def printed(contract, rt_docs) -> str:
    with override_settings(RT_DOCS_DOCUMENTS=rt_docs):
        _render_contract_pdf(Contract.objects.get(pk=contract.pk))
    contract.refresh_from_db()
    with contract.pdf_file.open("rb") as file:
        pages = PdfReader(BytesIO(file.read())).pages
    return " ".join(" ".join(page.extract_text().split()) for page in pages)


def of_kind(pw, templated, **fields) -> Contract:  # noqa: F811
    if templated:
        fields |= {"template": make_template(pw), "template_edition": 1, "frozen_template_body": BODY}
    return draft(pw, **fields)


def decide(user, contract, approve=True):
    response = post(user, contract, "decide-deviation", {"approve": approve})
    assert response.status_code == 200, response.content
    contract.refresh_from_db()


def card(user, contract) -> dict:
    return api(user).get(f"/api/v1/crm/projects/{contract.deal_id}/").json()["contract"]


def test_the_request_holds_the_contract_until_the_holder_of_the_right_decides(pw, approver):  # noqa: F811
    contract = draft(pw)
    collect_visas(contract)  # collected visas do not lift the wait

    ask(pw, contract)

    contract = Contract.objects.get(pk=contract.pk)
    blocker = contract_flow.send_blocker(contract)
    assert blocker["code"] == "CONTRACT_DEVIATION_PENDING"
    assert blocker["message"].startswith("Дополнительные условия ждут решения")
    refused = post(pw.accountant, contract, "send-to-client")
    assert (refused.status_code, refused.json()["detail"]) == (409, "CONTRACT_DEVIATION_PENDING")
    with pytest.raises(SigningRequestError) as signing:
        request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)
    assert signing.value.code == "CONTRACT_DEVIATION_PENDING"
    shown = card(pw.accountant, contract)
    assert shown["can_request_signing"] is False and "send_to_client" not in shown["actions"]
    terms = shown["extra_terms"]
    assert (terms["deviation"], terms["text"], terms["actions"]) == ("requested", TERMS, [])
    assert [p["name"] for p in terms["deciders"]] == [pw.director.get_full_name() or pw.director.email]
    assert card(approver, contract)["extra_terms"]["actions"] == ["decide_deviation"]
    assert post(pw.accountant, contract, "decide-deviation", {"approve": True}).status_code == 403
    [row] = [r for r in shown["history"] if r["code"].startswith("contract.extra_terms")]
    assert row["text"] == "Запрошены дополнительные условия договора"


@pytest.mark.parametrize("approve", [True, False])
def test_the_decision_sends_nothing_and_the_visas_stay_mandatory(pw, approver, approve):  # noqa: F811
    contract = draft(pw)
    ask(pw, contract)

    decide(approver, contract, approve)

    assert contract.status.code == S.DRAFT and not contract_flow.contract_sent_to_client(contract)
    assert contract.notes == (TERMS if approve else "")
    assert contract_flow.send_blocker(contract)["code"] == "visas_not_requested"


def test_approved_conditions_are_another_edition(pw, approver):  # noqa: F811
    """The visas and our signature of the earlier text do not pass to the new one."""
    contract = draft(pw)
    Contract.objects.filter(pk=contract.pk).update(manager_signed_at=timezone.now(), signatory_name="Д. Раҳимов")
    contract.refresh_from_db()
    collect_visas(contract)
    assert contract_flow.send_blocker(contract) is None
    ask(pw, contract)

    decide(approver, contract)

    assert (contract.manager_signed_at, contract.verification_code, contract.signatory_name) == (None, "", "")
    assert contract_flow.send_blocker(contract) is not None


def test_a_new_request_starts_from_the_conditions_in_force_and_replaces_them(pw, approver):  # noqa: F811
    contract = draft(pw, notes="Доставка силами поставщика")
    assert card(pw.accountant, contract)["extra_terms"]["current"] == "Доставка силами поставщика"
    ask(pw, contract)
    decide(approver, contract)
    assert card(pw.accountant, contract)["extra_terms"]["current"] == TERMS

    ask(pw, contract, "Оплата в течение десяти дней")
    decide(approver, contract)

    assert contract.notes == "Оплата в течение десяти дней"


def test_the_company_setting_switches_the_conditions_off_for_both_kinds(pw):  # noqa: F811
    CompanySettings.objects.update_or_create(company=pw.own, defaults={"contract_deviations_allowed": False})
    contract = draft(pw)

    response = post(pw.accountant, contract, "request-deviation", {"text": TERMS})

    assert (response.status_code, response.json()["detail"]) == (409, "CONTRACT_DEVIATIONS_DISABLED")
    terms = card(pw.accountant, contract)["extra_terms"]
    assert (terms["allowed"], terms["actions"]) == (False, [])


@pytest.mark.parametrize("rt_docs", [(), ("contract",)], ids=["django", "rt_docs"])
@pytest.mark.parametrize("body", ["", BODY], ids=["code", "template-without-notes-place"])
def test_the_approved_text_is_printed(pw, approver, rt_docs, body):  # noqa: F811
    DocumentTemplate.objects.filter(kind__code="CONTRACT").delete()
    contract = draft(pw, frozen_template_body=body)
    ask(pw, contract)
    decide(approver, contract)

    assert printed(contract, rt_docs).count(TERMS) == 1


@pytest.mark.parametrize("rt_docs", [(), ("contract",)], ids=["django", "rt_docs"])
def test_a_quote_with_no_seller_keeps_its_printed_text(pw, approver, rt_docs):  # noqa: F811
    """The approval takes the text the print takes: with no seller that is never the own company's template."""
    DocumentTemplate.objects.filter(kind__code="CONTRACT").delete()
    make_template(pw, body="<p>OWN-COMPANY-TEXT</p>{{doc.requisites_and_signatures}}")
    contract = draft(pw)
    Quote.objects.filter(pk=contract.quote_id).update(seller_company=None, prepared_by=None)
    ask(pw, contract)
    decide(approver, contract)

    text = printed(contract, rt_docs)

    assert (text.count(TERMS), "OWN-COMPANY-TEXT" in text) == (1, False)


@pytest.mark.parametrize("decided", [False, True], ids=["while-waiting", "after-approval"])
def test_the_answer_about_the_earlier_text_is_not_applied(pw, approver, decided):  # noqa: F811
    contract = draft(pw)
    CrmUserMapping.objects.update_or_create(user=pw.accountant, defaults={"crm_user_id": 7001})
    request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)
    data = _signed("contract", contract, "TERMS0001")
    data["object"]["version"] = _version_of("contract", contract)
    ask(pw, contract)
    if decided:
        decide(approver, contract)

    outcome = apply_signing_decided(data)

    assert outcome.reason == ("stale_edition" if decided else "terms_pending")
    contract.refresh_from_db()
    assert (contract.manager_signed_at, contract.verification_code) == (None, "")
    assert Request.objects.get().status == "stale"


def test_the_request_the_approval_takes_back_is_named_to_eds(pw, approver):  # noqa: F811
    """The same shape as the contract example and as the other paths of `signing.withdrawn`."""
    contract = draft(pw)
    CrmUserMapping.objects.update_or_create(user=pw.accountant, defaults={"crm_user_id": 7001})
    request_commercial_signing(kind="contract", doc=contract, user=pw.accountant)
    asked = _asked_version()
    ask(pw, contract)
    assert _withdrawals() == [], "a request that waits takes nothing back"

    decide(approver, contract)

    [data] = _withdrawals()
    assert data["reason"] == "extra_terms_approved"
    assert data["object"] == {"kind": "contract", "object_id": contract.pk, "number": contract.number, "version": asked}
    assert data["requested_at"] <= data["withdrawn_at"]
    example = Path(os.environ["RT_BUS_CONTRACTS_DIR"]) / "erp" / "examples" / "signing.withdrawn.v1.json"
    published = json.loads(example.read_text(encoding="utf-8"))["data"]
    assert set(data) == set(published) and set(data["object"]) == set(published["object"])


def test_the_accepted_client_edition_asks_for_its_change_until_conditions_are_requested(world, approver):  # noqa: F811
    _remark(world, with_file=False)
    _accept(world, "director")
    _new_edition(world)
    shown = _card(world)["contract"]
    assert shown["extra_terms"]["needed"] is True and shown["returned"] is True
    assert "send_to_client" in shown["actions"] or shown["send_blocker"], "signing is not forbidden by the hint"

    ask(world, world.contract)

    assert _card(world)["contract"]["extra_terms"]["needed"] is False


@pytest.mark.parametrize("templated", [False, True], ids=["no-template", "template"])
@pytest.mark.parametrize("second", ["waiting", "rejected"])
def test_approved_conditions_outlive_the_next_request(pw, approver, templated, second):  # noqa: F811
    contract = of_kind(pw, templated)
    ask(pw, contract)
    decide(approver, contract)

    ask(pw, contract, "Оплата в течение шестидесяти дней")
    if second == "rejected":
        decide(approver, contract, approve=False)

    contract = Contract.objects.get(pk=contract.pk)
    assert contract.notes == TERMS
    assert templates.visas_required(contract) is templated  # outside templates visas are mandatory anyway
    assert contract_flow.send_blocker(contract) is not None
    for rt_docs in ((), ("contract",)):
        text = printed(contract, rt_docs)
        assert (text.count(TERMS), "шестидесяти" in text) == (1, False)


def test_the_approved_change_stays_asked_for_after_a_rejected_next_request(world, approver):  # noqa: F811
    _remark(world, with_file=False)
    _accept(world, "director")
    _new_edition(world)
    ask(world, world.contract)
    decide(approver, world.contract)
    ask(world, world.contract, "Оплата в течение шестидесяти дней")
    decide(approver, world.contract, approve=False)

    assert _card(world)["contract"]["extra_terms"]["needed"] is False


@pytest.mark.parametrize("rt_docs", [(), ("contract",)], ids=["django", "rt_docs"])
def test_a_contract_signed_before_prints_as_it_did(pw, rt_docs):  # noqa: F811
    contract = contract_in(
        pw,
        S.SIGNED,
        template=make_template(pw),
        template_edition=1,
        frozen_template_body=BODY,
        notes=TERMS,
        deviation_text="Что-то другое",
        deviation_requested_at=timezone.now(),
        deviation_decision="approved",
    )

    assert TERMS not in printed(contract, rt_docs)


@pytest.mark.parametrize("templated", [False, True], ids=["no-template", "template"])
def test_no_signed_original_while_the_request_waits(pw, approver, eds_registry, templated):  # noqa: F811
    eds_registry.add_user(pw.director.id, "Борис Пример")
    contract = of_kind(pw, templated)
    ask(pw, contract)

    assert contract_original.actions_for(Contract.objects.get(pk=contract.pk), pw.director) == []
    response = api(pw.director).post(
        f"/api/v1/crm/contracts/{contract.pk}/record-original/",
        {"file": scan(), "signed_on": "2026-01-15", "signer_crm_user_id": pw.director.pk},
        format="multipart",
    )

    assert (response.status_code, response.json()["detail"]) == (409, "CONTRACT_DEVIATION_PENDING")
    contract.refresh_from_db()
    assert contract.status_code == S.DRAFT


def test_the_replaced_notes_stay_in_the_history(pw, approver):  # noqa: F811
    contract = draft(pw, notes="Доставка силами поставщика")
    ask(pw, contract)
    decide(approver, contract)

    event = ActivityLog.objects.get(event_code="contract.extra_terms_approved", entity_id=contract.id)
    assert event.event_params["replaced_text"] == "Доставка силами поставщика"


def test_the_service_refuses_a_decision_without_the_permission(pw, approver):  # noqa: F811
    contract = draft(pw)
    ask(pw, contract)

    assert templates.decide_deviation(contract.id, pw.accountant, approve_it=True) == (
        None,
        "DEVIATION_DECISION_FORBIDDEN",
    )
    contract.refresh_from_db()
    assert templates.terms_pending(contract)
