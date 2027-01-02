"""SRV-LIMITS-2: what one screen of the Platform needs comes in one answer — and says exactly what the separate reads
say, with the same rights."""

import pytest

from core.tests.openapi_fixtures import conforms
from crm.constants import ContractStatusCode as S
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db
PROJECTS = "/api/v1/crm/projects/"


def _list(user, **params):
    return api(user).get(PROJECTS, params).json()


@pytest.mark.parametrize("status", [S.PENDING_CLIENT, S.SIGNED])
def test_project_work_repeats_the_step_lists(pw, status):  # noqa: F811
    contract_in(pw, status)
    for user in (pw.director, pw.manager):
        response = api(user).get(f"{PROJECTS}work/")
        conforms(response, "/api/v1/crm/projects/work/", "get", status=200)
        body = response.json()
        assert body["contract"] == _list(user, step="CONTRACT")["results"]
        assert body["payment"] == _list(user, step="PAYMENT")["results"]
        assert body["claim"] == _list(user, open_claim="true")["results"]
        assert body["mine_total"] == _list(user, mine="true", limit=1)["count"]


def test_card_carries_the_links_of_each_document_for_whoever_may_send_it(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    for user in (pw.director, pw.manager, pw.supply):
        card = api(user).get(f"{PROJECTS}{pw.deal.id}/").json()
        separate = api(user).get(f"/api/v1/crm/contracts/{contract.pk}/client-links/")
        expected = separate.json() if separate.status_code == 200 else None
        assert separate.status_code in (200, 403)
        assert card["contract"]["client_links"] == expected
