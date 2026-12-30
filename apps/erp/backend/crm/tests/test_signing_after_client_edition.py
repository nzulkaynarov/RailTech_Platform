"""SIGN-ORDER-2: our signature does not pass to the client's edition.

The remark, the decision on it and the answers of the signing route go through the real services.
"""

from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from integration.models import CommercialSigningRequest as Request
from integration.models import CrmUserMapping
from integration.services.eds_inbound import apply_signing_decided
from portal.models import PortalDocumentVerification
from portal.models_notices import PortalNotice

from crm.constants import ContractStatusCode as S
from crm.models import ActivityLog, Contract
from crm.services import contract_flow, contract_remarks, signing_outbound
from crm.services.documents.contract_sheet import freeze_sheet
from crm.services.projects import project_queryset
from crm.services.signing_outbound import SigningRequestError, request_commercial_signing, signing_refusal
from crm.tests.projects_world import api, pw, scan  # noqa: F401
from crm.tests.test_commercial_signing import SIGNED, _signed, _version_of
from crm.tests.test_contract_remarks import submit, vote_all, world  # noqa: F401
from notifications.models import Notification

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
    assert card["awaiting"]["waits_for"] == "new_edition"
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


def _new_edition(world, user=None):  # noqa: F811
    response = api(user or world.accountant).post(
        f"/api/v1/crm/contracts/{world.contract.pk}/revise/", {}, format="json"
    )
    assert response.status_code == 200, response.content


def test_a_new_edition_is_prepared_straight_from_the_accepted_one(world):  # noqa: F811
    _sign_by_route(world)
    _remark(world, with_file=True)
    _accept(world, "director")
    before = _card(world)["contract"]
    assert "revise" in before["actions"]
    assert before["agreed_remark"]["comment"] and before["agreed_remark"]["actions"] == []
    told = Notification.objects.count()
    bells = PortalNotice.objects.count()

    _new_edition(world)

    contract = _fresh(world)
    assert contract.status.code == S.DRAFT and contract.client_signed_at is None
    card = _card(world)["contract"]
    assert card["agreed_remark"]["has_file"] is True and card["signing_refusal"] == ""
    codes = [row["code"] for row in card["history"]]
    assert "contract.revised" in codes and "contract.rejected" not in codes
    assert (Notification.objects.count(), PortalNotice.objects.count()) == (told, bells)
    assert api(world.accountant).get(f"/api/v1/crm/contracts/{contract.pk}/download-remark/").status_code == 200
    assert contract_remarks.edition_of(contract) == 2


def test_the_answer_of_the_earlier_route_is_late_for_the_new_edition(world):  # noqa: F811
    _ask(world)
    earlier = _version_of("contract", _fresh(world))
    _remark(world, with_file=False)
    _accept(world, "director")
    _new_edition(world)
    _ask(world)
    data = _signed("contract", _fresh(world), "EDITION002")
    assert data["object"]["version"] != earlier
    data["object"]["version"] = earlier

    assert apply_signing_decided(data).reason == "stale_edition"
    assert _fresh(world).manager_signed_at is None


def test_the_direct_new_edition_needs_an_accepted_one_and_the_right(world):  # noqa: F811
    url = f"/api/v1/crm/contracts/{world.contract.pk}/revise/"
    assert api(world.accountant).post(url, {}, format="json").status_code == 409
    _remark(world, with_file=False)
    _accept(world, "director")

    _, error = contract_flow.apply_transition(world.contract.pk, "revise", world.stranger)

    assert error == "MEMBER_REQUIRED_FOR_ACTION"
    assert _fresh(world).status.code == S.PENDING_MANAGER


def test_acceptance_closes_the_request_that_waits_for_a_signature(world):  # noqa: F811
    _ask(world)
    _remark(world, with_file=False)

    _accept(world, "director")

    assert Request.objects.get().status == "stale"


def test_after_the_new_edition_is_agreed_it_goes_to_signing_again(world):  # noqa: F811
    _remark(world, with_file=False)
    _accept(world, "director")
    _new_edition(world)
    assert _card(world)["contract"]["agreed_remark"] is not None

    with (
        patch("crm.services.contract_flow.send_blocker", return_value=None),
        patch("crm.services.outbox.confirmed", return_value=None),
    ):
        _, error = contract_flow.apply_transition(world.contract.pk, "send_to_client", world.accountant)
    assert error is None, error
    # the accepted edition is history once the new one has gone out
    assert _card(world)["contract"]["agreed_remark"] is None
    _, error = contract_flow.apply_transition(
        world.contract.pk, "client_agreed", world.accountant, channel="phone", counterparty_person="Ш. Юсупов"
    )
    assert error is None, error

    assert signing_refusal("contract", _fresh(world)) == ""
    assert _card(world)["contract"]["our_turn"] is None


def _row(world) -> dict:  # noqa: F811
    rows = api(world.accountant).get("/api/v1/crm/projects/").json()["results"]
    [row] = [r for r in rows if r["deal_id"] == world.contract.deal_id]
    return row


@pytest.mark.parametrize(("accepted", "turn"), [(False, "answer_remarks"), (True, "new_edition")])
def test_the_list_and_the_header_say_that_the_next_step_is_ours(world, accepted, turn):  # noqa: F811
    _remark(world, with_file=False)
    if accepted:
        _accept(world, "director")

    card = _card(world)

    assert _row(world)["documents"]["contract"]["our_turn"] == turn
    assert card["contract"]["our_turn"] == turn
    assert card["awaiting"]["waits_for"] == turn
    assert card["awaiting"]["who"], "the header names who takes the step"


@pytest.mark.parametrize("accepted", [False, True])
def test_the_list_learns_whose_turn_it_is_without_a_query_per_contract(world, accepted):  # noqa: F811
    _remark(world, with_file=False)
    if accepted:
        _accept(world, "director")
    [deal] = [d for d in project_queryset() if d.pk == world.contract.deal_id]
    contracts = list(deal.contracts.all())
    for contract in contracts:
        _ = contract.status_code  # joined by the list itself

    with CaptureQueriesContext(connection) as asked:
        turns = [signing_outbound.our_turn(contract) for contract in contracts]

    assert turns == ["new_edition" if accepted else "answer_remarks"]
    assert len(asked) == 0, [q["sql"] for q in asked]


def test_the_accepted_edition_stays_history_when_the_sent_one_comes_back_to_work(world):  # noqa: F811
    _remark(world, with_file=False)
    _accept(world, "director")
    _new_edition(world)
    with (
        patch("crm.services.contract_flow.send_blocker", return_value=None),
        patch("crm.services.outbox.confirmed", return_value=None),
    ):
        _, error = contract_flow.apply_transition(world.contract.pk, "send_to_client", world.accountant)
    assert error is None, error

    for action, extra in (("reject", {"reason": "Нужны правки"}), ("revise", {})):
        _, error = contract_flow.apply_transition(world.contract.pk, action, world.accountant, **extra)
        assert error is None, error

    assert _card(world)["contract"]["agreed_remark"] is None
