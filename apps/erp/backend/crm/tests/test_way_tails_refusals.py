"""WAY-TAILS-1: a refusal on the deal path names who can act on this object (WAY-OUT, RESPONSIBLE)."""

import pytest

from crm.constants import ContractStatusCode as S
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db

QUOTE = "/api/v1/crm/quotes/{id}/{action}/"


@pytest.fixture
def other_sender(pw, grant):  # noqa: F811
    """Holds `quote.send`, but this request is not theirs and they do not review quotes."""
    pw.quote.prepared_by = pw.manager
    pw.quote.save(update_fields=["prepared_by"])
    grant(pw.supply, "quote.send")
    return pw.supply


@pytest.mark.parametrize(
    "action",
    ["send-to-client", "deliver", "hand-over", "mail-documents", "revoke-public-link"],
)
def test_refusal_names_who_may_send_this_quote(pw, other_sender, action):  # noqa: F811
    response = api(other_sender).post(QUOTE.format(id=pw.quote.id, action=action), {}, format="json")
    assert response.status_code == 403, response.content
    assert response.json()["detail"] == "ROLE_NOT_PERMITTED"
    names = {p["name"] for p in response.json()["who_can"]}
    assert pw.manager.email in names and pw.supply.email not in names


def test_quote_card_says_who_sends_it_when_this_viewer_cannot(pw, other_sender):  # noqa: F811
    card = api(other_sender).get(f"/api/v1/crm/quotes/{pw.quote.id}/").json()
    assert card["can_send"] is False
    assert pw.manager.email in {p["name"] for p in card["send_who_can"]}
    mine = api(pw.manager).get(f"/api/v1/crm/quotes/{pw.quote.id}/").json()
    assert mine["can_send"] is True and mine["send_who_can"] == []


def test_paper_signers_refusal_names_who_can(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER)
    response = api(pw.manager).get(f"/api/v1/crm/contracts/{contract.id}/paper-signers/")
    assert response.status_code == 403
    assert response.json()["detail"] == "ROLE_NOT_PERMITTED"
    assert pw.accountant.email in {p["name"] for p in response.json()["who_can"]}
