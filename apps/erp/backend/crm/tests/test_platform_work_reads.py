"""SRV-LIMITS-2: what one screen of the Platform needs comes in one answer — and says exactly what the separate reads
say, with the same rights."""

import pytest
from integration.tests import world as w
from rest_framework.test import APIClient

from core.tests.openapi_fixtures import conforms
from crm.constants import ActStatusCode
from crm.constants import ContractStatusCode as S
from crm.constants import DealStageCode, InvoiceStatusCode, QuoteStatusCode
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db
PROJECTS = "/api/v1/crm/projects/"
#: a ceiling only goes down (SRV-LIMITS-2)
WORK_QUERIES = 17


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
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5000000", contract=contract)
    act = w.add_act(pw.deal, ActStatusCode.ISSUED, contract=contract, invoice=invoice)
    for user in (pw.director, pw.manager, pw.supply):
        card = api(user).get(f"{PROJECTS}{pw.deal.id}/").json()
        shown = {
            "contracts": [card["contract"]],
            "invoices": card["invoices"],
            "acts": [card["act"]],
        }
        for kind, document in (("contracts", contract), ("invoices", invoice), ("acts", act)):
            separate = api(user).get(f"/api/v1/crm/{kind}/{document.pk}/client-links/")
            assert separate.status_code in (200, 403)
            expected = separate.json() if separate.status_code == 200 else None
            [row] = [d for d in shown[kind] if d["id"] == document.pk]
            assert row["client_links"] == expected, kind


def test_project_work_is_for_the_company_only(pw):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    for user in (pw.outsider, pw.stranger):
        response = api(user).get(f"{PROJECTS}work/")
        assert response.status_code == 403
        assert response.json() == _list(user)  # the refusal of the list itself
    assert APIClient().get(f"{PROJECTS}work/").status_code == 401


def test_project_work_queries_do_not_grow(pw, django_assert_max_num_queries):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    client = api(pw.director)
    with django_assert_max_num_queries(WORK_QUERIES):
        client.get(f"{PROJECTS}work/")
    for number in range(5):
        deal = w.make_deal(pw.client, DealStageCode.CONTRACT_SIGNED, title=f"Поставка {number}")
        deal.manager = pw.manager
        deal.save(update_fields=["manager"])
        quote = w.add_quote(deal, 1, QuoteStatusCode.APPROVED, "5000000")
        w.add_contract(deal, quote, S.PENDING_CLIENT)
    with django_assert_max_num_queries(WORK_QUERIES):
        response = client.get(f"{PROJECTS}work/")
    assert len(response.json()["contract"]) == 6
