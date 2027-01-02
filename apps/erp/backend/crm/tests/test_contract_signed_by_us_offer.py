"""CONTRACT-TURN-2: «На подпись» is not offered on a contract that has left the draft and already carries our signature.

The card answers with two facts: `signing_refusal` (the button and the block) and `awaiting.waits_for` (the header).
The table is every contract state by every kind of our signature; each one is reached through the real services.
"""

from unittest.mock import patch

import pytest
from integration.models import CommercialSigningRequest, CrmUserMapping
from integration.services.eds_inbound import apply_signing_decided
from parties.models import Contact
from rt_bus.django.models import Outbox

from crm.models import Contract
from crm.services import contract_flow, contract_remarks
from crm.services import contract_templates as templates
from crm.services import contract_visas, signing_outbound
from crm.tests.projects_world import api, collect_visas, eds_registry, pw, send_token  # noqa: F401
from crm.tests.test_commercial_signing import SIGNED, _signed, _version_of
from crm.tests.test_contract_templates import generate, make_template, rules

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _no_pdf():
    with patch("crm.services.contracts._render_contract_pdf"), patch("crm.tasks.render_document_pdf.delay"):
        yield


@pytest.fixture
def contract(pw, eds_registry):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    contract, error = generate(pw)
    assert error is None, error
    CrmUserMapping.objects.update_or_create(user=pw.accountant, defaults={"crm_user_id": 901})
    CrmUserMapping.objects.update_or_create(user=pw.director, defaults={"crm_user_id": SIGNED["signer"]["crm_user_id"]})
    eds_registry.add_user(pw.director.id, "Борис Пример")
    pw.contact = Contact.objects.create(company=pw.client, name="Ш. Юсупов", can_act=True, email="y@client.test")
    return contract


def _fresh(contract) -> Contract:
    return Contract.objects.get(pk=contract.pk)


def _sign_before_sending(pw, contract) -> None:  # noqa: F811
    """«Подписать от компании»: our signature stands and has no verification code."""
    _, error = templates.sign_by_company(contract.pk, pw.director, {"crm_user_id": pw.director.id})
    assert error is None, error


def _sign_by_route(pw, contract) -> None:  # noqa: F811
    """The signature of the EDS route: it carries a verification code."""
    signing_outbound.request_commercial_signing(kind="contract", doc=_fresh(contract), user=pw.accountant)
    data = _signed("contract", _fresh(contract), "TURN000001")
    data["object"]["version"] = _version_of("contract", _fresh(contract))
    assert apply_signing_decided(data).reason == "contract_signed"


def _do(pw, contract, action, **extra) -> None:  # noqa: F811
    if action == "send_to_client":
        extra["send_token"] = send_token(contract)
    _, error = contract_flow.apply_transition(contract.pk, action, pw.director, **extra)
    assert error is None, f"{action}: {error}"


def _send(pw, contract) -> None:  # noqa: F811
    _do(pw, contract, "send_to_client")


def _remarks(pw, contract) -> None:  # noqa: F811
    _send(pw, contract)
    _, error = contract_remarks.submit_remark(contract.pk, contact=pw.contact, comment="Пункт 2.2", upload_id=None)
    assert error is None, error


def _agreed(pw, contract) -> None:  # noqa: F811
    _send(pw, contract)
    _do(pw, contract, "client_agreed", channel="phone", counterparty_person="Ш. Юсупов")


def _at_operator(pw, contract) -> None:  # noqa: F811
    _agreed(pw, contract)
    _do(pw, contract, "mark_issued")


def _signed_both(pw, contract) -> None:  # noqa: F811
    _agreed(pw, contract)
    _do(pw, contract, "mark_signed", note="Оригинал в папке")


def _rejected(pw, contract) -> None:  # noqa: F811
    _send(pw, contract)
    _do(pw, contract, "reject", reason="Не устроил срок")


def _cancelled(pw, contract) -> None:  # noqa: F811
    _send(pw, contract)
    _do(pw, contract, "withdraw", reason="Передумали")


OURS = {"none": None, "no_code": _sign_before_sending, "code": _sign_by_route}
CLIENT = {
    "not_sent": lambda _pw, _contract: None,
    "sent": _send,
    "remarks": _remarks,
    "agreed": _agreed,
    "at_operator": _at_operator,
    "signed": _signed_both,
    "rejected": _rejected,
    "cancelled": _cancelled,
}
#: cell → (`signing_refusal`, empty means «На подпись» is offered; `awaiting.waits_for` of the header).
#: `UNREACHABLE`: the server refuses the step that would make the state.
#: A cancelled contract is not on the card (`None`): there the fact is asked of the rule itself.
UNREACHABLE = "unreachable"
TABLE = {
    ("none", "not_sent"): ("", "send_to_client"),
    ("none", "sent"): ("", "client"),
    ("none", "remarks"): ("CONTRACT_REMARK_OPEN", "answer_remarks"),
    ("none", "agreed"): ("", "request_signing"),
    ("none", "at_operator"): ("", "request_signing"),
    ("none", "signed"): UNREACHABLE,  # «signed» by both needs our signature first
    ("none", "rejected"): ("ALREADY_SIGNED", None),
    ("none", "cancelled"): ("DOCUMENT_CLOSED", None),
    # a draft keeps the button: EDS is told who signed (`recorded_signer`, SIGN-DEPUTY-3)
    ("no_code", "not_sent"): ("", "send_to_client"),
    ("no_code", "sent"): ("SIGNED_BY_US", "client"),
    ("no_code", "remarks"): ("CONTRACT_REMARK_OPEN", "answer_remarks"),
    ("no_code", "agreed"): ("SIGNED_BY_US", "mark_signed"),
    ("no_code", "at_operator"): ("SIGNED_BY_US", "mark_signed"),
    ("no_code", "signed"): ("ALREADY_SIGNED", None),
    ("no_code", "rejected"): ("ALREADY_SIGNED", None),
    ("no_code", "cancelled"): ("DOCUMENT_CLOSED", None),
    ("code", "not_sent"): ("ALREADY_SIGNED", "send_to_client"),
    ("code", "sent"): ("ALREADY_SIGNED", "client"),
    ("code", "remarks"): ("ALREADY_SIGNED", "answer_remarks"),
    ("code", "agreed"): ("ALREADY_SIGNED", "mark_signed"),
    ("code", "at_operator"): ("ALREADY_SIGNED", "mark_signed"),
    ("code", "signed"): ("ALREADY_SIGNED", None),
    ("code", "rejected"): ("ALREADY_SIGNED", None),
    ("code", "cancelled"): ("ALREADY_SIGNED", None),
}


def test_the_table_names_every_state():
    assert set(TABLE) == {(ours, client) for ours in OURS for client in CLIENT}


@pytest.mark.parametrize(("ours", "client"), list(TABLE), ids=[f"{o}-{c}" for o, c in TABLE])
def test_the_card_says_whether_we_may_start_signing(pw, contract, ours, client):  # noqa: F811
    if TABLE[ours, client] == UNREACHABLE:
        with pytest.raises(AssertionError, match="CONTRACT_OUR_SIGNATURE_REQUIRED"):
            CLIENT[client](pw, contract)
        return
    if OURS[ours]:
        OURS[ours](pw, contract)
    CLIENT[client](pw, contract)

    card = api(pw.accountant).get(f"/api/v1/crm/projects/{pw.deal.id}/").json()

    refusal, waits_for = TABLE[ours, client]
    assert (card["awaiting"] or {}).get("waits_for") == waits_for
    if client == "cancelled":
        assert card["contract"] is None
        assert signing_outbound.signing_refusal("contract", _fresh(contract)) == refusal
        return
    assert card["contract"]["signing_refusal"] == refusal
    assert card["contract"]["can_request_signing"] is (refusal == "")
    assert card["contract"]["signed_by_us"] is (ours != "none")


def test_a_second_round_is_refused_and_writes_nothing(pw, contract):  # noqa: F811
    _sign_before_sending(pw, contract)
    _agreed(pw, contract)

    response = api(pw.accountant).post(f"/api/v1/crm/contracts/{contract.pk}/request-signing/", {}, format="json")

    assert (response.status_code, response.json()["code"]) == (409, "SIGNED_BY_US")
    assert not CommercialSigningRequest.objects.exists()
    assert not Outbox.objects.filter(type=signing_outbound.SIGNING_REQUESTED).exists()


def test_a_round_already_open_keeps_its_own_word(pw, contract):  # noqa: F811
    _sign_before_sending(pw, contract)
    collect_visas(_fresh(contract))
    _agreed(pw, contract)

    assert signing_outbound.signing_refusal("contract", _fresh(contract)) == "ALREADY_REQUESTED"
    assert contract_visas.signing_state(_fresh(contract)) == "on_signature"
