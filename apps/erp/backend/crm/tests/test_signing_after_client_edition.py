"""SIGN-ORDER-2: our signature does not pass to the client's edition.

The remark, the decision on it and the answers of the signing route go through the real services.
"""

from unittest.mock import patch

import pytest
from integration.models import CommercialSigningRequest as Request
from integration.models import CrmUserMapping
from integration.services.eds_inbound import apply_signing_decided
from portal.models import PortalDocumentVerification

from crm.constants import ContractStatusCode as S
from crm.models import ActivityLog, Contract
from crm.services import contract_flow, contract_remarks
from crm.services.documents.contract_sheet import freeze_sheet
from crm.services.signing_outbound import SigningRequestError, request_commercial_signing, signing_refusal
from crm.tests.projects_world import api, pw, scan  # noqa: F401
from crm.tests.test_commercial_signing import SIGNED, _signed, _version_of
from crm.tests.test_contract_remarks import submit, vote_all, world  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _no_pdf():
    with patch("crm.services.contracts._render_contract_pdf"):
        yield


def _fresh(world) -> Contract:  # noqa: F811
    return Contract.objects.get(pk=world.contract.pk)


def _ask(world) -> Request:  # noqa: F811
    CrmUserMapping.objects.filter(user=world.accountant).update(crm_user_id=7001)
    return request_commercial_signing(kind="contract", doc=_fresh(world), user=world.accountant)


def _answer(world, decision: str = "signed"):  # noqa: F811
    contract = _fresh(world)
    data = _signed("contract", contract, "EDITION001")
    data["object"]["version"] = _version_of("contract", contract)
    if decision == "rejected":
        data.update(decision="rejected", comment="нет", verification_code=None)
    return apply_signing_decided(data)


def _sign_by_route(world) -> None:  # noqa: F811
    _ask(world)
    CrmUserMapping.objects.filter(user=world.director).update(crm_user_id=SIGNED["signer"]["crm_user_id"])
    assert _answer(world).reason == "contract_signed"
    freeze_sheet(_fresh(world))  # the sheet names whoever signed, as after a signature before sending


def _remark(world, with_file: bool) -> None:  # noqa: F811
    if with_file:
        _, error = submit(world)
    else:
        _, error = contract_remarks.submit_remark(
            world.contract.pk, contact=world.contact, comment="Замените пункт 2.2", upload_id=None
        )
    assert error is None, error


def _accept(world, by: str) -> None:  # noqa: F811
    if by == "director":
        _, error = contract_remarks.decide(world.contract.pk, world.director, accept=True)
        assert error is None, error
    else:
        vote_all(world, lambda _user: True)


def _card(world) -> dict:  # noqa: F811
    return api(world.accountant).get(f"/api/v1/crm/projects/{world.contract.deal_id}/").json()


@pytest.mark.parametrize("by", ["director", "consensus"])
@pytest.mark.parametrize("with_file", [True, False])
def test_an_accepted_client_edition_takes_our_signature_off(world, by, with_file):  # noqa: F811
    _sign_by_route(world)
    signed = _fresh(world)
    assert signed.manager_signed_at and signed.signatory_name and signed.verification_code
    assert signed.signatory_name in signed.sheet_snapshot["ours"]
    _remark(world, with_file)

    _accept(world, by)

    contract = _fresh(world)
    assert contract.status.code == S.PENDING_MANAGER
    assert (contract.manager_signed_at, contract.signatory_name, contract.verification_code) == (None, "", "")
    assert contract.signed_at is None
    assert Request.objects.get().status == "stale"
    assert PortalDocumentVerification.objects.get(code=signed.verification_code).status == "revoked"
    assert signed.signatory_name not in contract.sheet_snapshot["ours"]
    card = _card(world)
    assert card["contract"]["signed_by_us"] is False
    assert card["awaiting"]["waits_for"] == "mark_signed"
    assert card["contract"]["signing_refusal"] == "AGREED_EDITION_OUTSIDE"
    assert card["contract"]["original_actions"] == ["record_original"]
    assert "reject" in card["contract"]["actions"]


def test_the_way_out_is_a_new_edition_that_goes_to_signing_again(world):  # noqa: F811
    _sign_by_route(world)
    _remark(world, with_file=False)
    _accept(world, "director")
    with pytest.raises(SigningRequestError) as refused:
        _ask(world)
    assert refused.value.code == "AGREED_EDITION_OUTSIDE"

    for action, extra in (("reject", {"reason": "Вносим правку"}), ("revise", {})):
        _, error = contract_flow.apply_transition(world.contract.pk, action, world.accountant, **extra)
        assert error is None, error

    assert signing_refusal("contract", _fresh(world)) == ""


def test_an_unanswered_request_of_the_earlier_edition_is_not_applied_after_acceptance(world):  # noqa: F811
    """A contract that took the client's edition before the request was closed with it: still `pending`."""
    _ask(world)
    _remark(world, with_file=False)
    with patch("crm.services.contract_flow._close_open_request"):
        _accept(world, "director")
    assert Request.objects.get().status == "pending"

    outcome = _answer(world)

    assert (outcome.applied, outcome.reason) == (False, "stale_edition")
    assert _fresh(world).manager_signed_at is None


def test_a_signature_does_not_apply_while_the_remark_is_open(world):  # noqa: F811
    _ask(world)
    _remark(world, with_file=True)

    outcome = _answer(world)

    assert outcome.reason == "remark_open"
    contract = _fresh(world)
    assert (contract.manager_signed_at, contract.verification_code) == (None, "")
    assert Request.objects.get().status == "stale"
    history = [row["code"] for row in _card(world)["contract"]["history"]]
    assert "contract.signature_held" in history

    _, error = contract_remarks.decide(world.contract.pk, world.director, accept=False, text="Оставляем нашу")
    assert error is None, error
    _sign_by_route(world)

    assert _fresh(world).manager_signed_at is not None


def test_a_refusal_to_sign_is_kept_while_the_remark_is_open(world):  # noqa: F811
    _ask(world)
    _remark(world, with_file=False)

    assert _answer(world, "rejected").reason == "rejected"
    assert Request.objects.get().status == "rejected"


def test_nothing_signs_the_edition_while_the_remark_is_open(world):  # noqa: F811
    _remark(world, with_file=True)

    with pytest.raises(SigningRequestError) as refused:
        _ask(world)
    assert refused.value.code == "CONTRACT_REMARK_OPEN"
    _, error = contract_flow.apply_transition(
        world.contract.pk, "client_agreed", world.accountant, channel="phone", counterparty_person="Ш. Юсупов"
    )
    assert error == "CONTRACT_TRANSITION_NOT_ALLOWED"
    card = _card(world)["contract"]
    assert card["original_actions"] == [] and "client_agreed" not in card["actions"]
    response = api(world.director).post(
        f"/api/v1/crm/contracts/{world.contract.pk}/record-original/",
        {"file": scan(), "signed_on": "2026-01-15"},
        format="multipart",
    )
    assert (response.status_code, response.json()["detail"]) == (409, "CONTRACT_REMARK_OPEN")
    assert _fresh(world).status.code == S.PENDING_CLIENT


def test_our_signature_by_the_route_is_in_the_project_history(world):  # noqa: F811
    _sign_by_route(world)

    [row] = [r for r in _card(world)["contract"]["history"] if r["code"] == "contract.signed_by_us"]
    assert row["number"] == _fresh(world).number
    assert row["actor_name"] == (world.director.get_full_name() or world.director.email)
    assert ActivityLog.objects.filter(event_code="contract.signed_by_us").count() == 1
