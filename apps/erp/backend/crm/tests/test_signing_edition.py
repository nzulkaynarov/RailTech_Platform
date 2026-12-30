"""SIGN-ORDER-1: the answer of a signing route applies to the edition it was asked about.

The request and the answers go through the real services; the pre-release behaviour of «Доработать» (the request stayed
open) is reproduced by switching off what closes it today.
"""

import json
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from integration.models import CommercialSigningRequest as Request
from integration.models import CrmUserMapping
from integration.services.eds_inbound import apply_signing_decided
from integration.tests import world as w
from integration.tests.test_bus_wiring import EVENTS_DIR, WEBHOOK_SECRET, inline_queue, signed_post  # noqa: F401

from crm.constants import ContractStatusCode as S
from crm.constants import DealStageCode, QuoteStatusCode
from crm.models import ActivityLog, Contract
from crm.services import contract_flow, contract_visas
from crm.services.signing_outbound import fingerprint, request_commercial_signing, signing_refusal
from crm.tests.projects_world import api, contract_in, pw, scan, send_token  # noqa: F401
from crm.tests.test_commercial_signing import _signed, _version_of

pytestmark = pytest.mark.django_db

LATE = "contract.late_answer"


@pytest.fixture(autouse=True)
def _no_pdf():
    with patch("crm.services.contracts._render_contract_pdf"):
        yield


def _draft(world) -> Contract:
    CrmUserMapping.objects.filter(user=world.accountant).update(crm_user_id=7001)
    return Contract.objects.get(pk=contract_in(world, S.DRAFT).pk)


def _ask(world, contract) -> Request:
    return request_commercial_signing(kind="contract", doc=Contract.objects.get(pk=contract.pk), user=world.accountant)


def _answer(contract, decision: str, version: int) -> dict:
    data = _signed("contract", contract, "LATE000001")
    data["object"]["version"] = version
    if decision == "rejected":
        data.update(decision="rejected", comment="нет", verification_code=None)
    return data


def _state(contract) -> dict:
    return Contract.objects.filter(pk=contract.pk).values().get()


def _two_editions(world):
    contract = _draft(world)
    _ask(world, contract)
    first = _version_of("contract", contract)
    Contract.objects.filter(pk=contract.pk).update(notes="Новый пункт")
    second = _ask(world, contract)
    return contract, first, second


@pytest.mark.parametrize("decision", ["signed", "rejected"])
def test_an_answer_for_an_older_edition_changes_nothing_and_is_recorded(pw, decision):  # noqa: F811
    contract, first, second = _two_editions(pw)
    before = _state(contract)

    outcome = apply_signing_decided(_answer(contract, decision, first))

    assert (outcome.applied, outcome.reason) == (False, "stale_edition")
    assert _state(contract) == before
    second.refresh_from_db()
    assert (second.status, second.comment, second.decided_at) == ("pending", "", None)
    card = api(pw.accountant).get(f"/api/v1/crm/projects/{contract.deal_id}/").json()
    [row] = [r for r in card["journal"] if r["code"] == LATE]
    assert (row["document"], row["number"]) == ("contract", contract.number)
    assert row in card["contract"]["history"]

    applied = apply_signing_decided(_answer(contract, "signed", _version_of("contract", contract)))

    assert (applied.applied, applied.reason) == (True, "contract_signed")
    second.refresh_from_db()
    assert second.status == "signed"


def test_a_late_answer_with_no_open_request_is_recorded(pw):  # noqa: F811
    contract, first, second = _two_editions(pw)
    Request.objects.filter(pk=second.pk).update(status=Request.Status.STALE)

    assert apply_signing_decided(_answer(contract, "signed", first)).reason == "stale_edition"
    assert ActivityLog.objects.filter(event_code=LATE).count() == 1


def test_the_same_event_delivered_twice_changes_nothing_the_second_time(pw, inline_queue, monkeypatch):  # noqa: F811
    contract, first, second = _two_editions(pw)
    envelope = json.loads((EVENTS_DIR / "eds" / "examples" / "signing.decided.v1.json").read_text(encoding="utf-8"))
    envelope["data"] = _answer(contract, "rejected", first)
    secret = "e" * 64
    monkeypatch.setenv("RT_BUS_SECRET_EDS_ERP", secret)

    for _ in range(2):
        with inline_queue(execute=True):
            assert signed_post(envelope, secret=secret, publisher="eds").status_code == 200

    assert ActivityLog.objects.filter(event_code=LATE).count() == 1
    second.refresh_from_db()
    assert second.status == "pending"


def _returned_the_old_way(world) -> Contract:
    """A contract returned to work before `revise` closed the request: draft, request still `pending`."""
    contract = _draft(world)
    with patch("crm.services.signing_outbound.freeze_sheet"):
        _ask(world, contract)
    Request.objects.update(visas=[{"permission": "p", "label": "l", "role": "r", "status": "approved"}])
    assert api_send(world, contract) == 200
    with patch("crm.services.contract_flow._close_open_request"):
        for action, extra in (("reject", {"reason": "Не устраивает срок"}), ("revise", {})):
            _, error = contract_flow.apply_transition(contract.pk, action, world.accountant, **extra)
            assert error is None, error
    contract = Contract.objects.get(pk=contract.pk)
    assert contract.status.code == S.DRAFT and Request.objects.get().status == "pending"
    return contract


def api_send(world, contract) -> int:
    url = f"/api/v1/crm/contracts/{contract.pk}/send-to-client/"
    return api(world.accountant).post(url, {"send_token": send_token(contract)}, format="json").status_code


def test_an_old_draft_with_an_open_request_goes_to_signing_at_the_first_press(pw):  # noqa: F811
    contract = _returned_the_old_way(pw)
    old = Request.objects.get()
    old_version = _version_of("contract", contract)
    assert signing_refusal("contract", contract) == ""
    assert contract_visas.signing_state(contract) is None

    new = _ask(pw, contract)

    assert [r.pk for r in Request.objects.filter(status="pending")] == [new.pk]
    old.refresh_from_db()
    assert old.status == "stale"
    assert _version_of("contract", contract) != old_version, "EDS may still hold the old route: a new edition"
    assert signing_refusal("contract", Contract.objects.get(pk=contract.pk)) == "ALREADY_REQUESTED"


def test_the_answer_of_a_request_outlived_by_a_return_is_not_applied(pw):  # noqa: F811
    contract = _returned_the_old_way(pw)
    before = _state(contract)

    outcome = apply_signing_decided(_answer(contract, "signed", _version_of("contract", contract)))

    assert outcome.reason == "stale_edition"
    assert _state(contract) == before
    assert Request.objects.get().status == "pending"


def _locks(captured) -> list[str]:
    """Which of the two tables each row lock of the run is taken on, in order."""
    names = {Contract._meta.db_table: "contract", Request._meta.db_table: "request"}
    taken = []
    for query in captured.captured_queries:
        sql = query["sql"]
        locks_rows = "FOR UPDATE" in sql or sql.startswith("UPDATE ")
        if not locks_rows:
            continue
        target = sql.split("UPDATE ", 1)[1] if sql.startswith("UPDATE ") else sql.split(" FROM ", 1)[1]
        table = target.split()[0].strip('"')
        if table in names:
            taken.append(names[table])
    return taken


def _assert_contract_first(run) -> None:
    with CaptureQueriesContext(connection) as captured:
        run()
    taken = _locks(captured)
    assert "request" in taken and taken[0] == "contract", taken


def test_every_path_locks_the_contract_before_its_requests(pw):  # noqa: F811
    contract = _draft(pw)
    _assert_contract_first(lambda: _ask(pw, contract))
    Contract.objects.filter(pk=contract.pk).update(notes="Новый пункт")
    _assert_contract_first(lambda: _ask(pw, contract))  # closes the older request
    version = _version_of("contract", contract)
    _assert_contract_first(lambda: apply_signing_decided(_answer(contract, "rejected", version)))


@pytest.mark.parametrize("path", ["revise", "record_original"])
def test_paths_that_close_requests_lock_the_contract_first(pw, path):  # noqa: F811
    from crm.services import contract_original

    contract = _draft(pw)
    _ask(pw, contract)
    if path == "revise":
        Contract.objects.filter(pk=contract.pk).update(status=contract_flow._status_row(S.REJECTED))
        _assert_contract_first(lambda: contract_flow.apply_transition(contract.pk, "revise", pw.accountant))
    else:
        Contract.objects.filter(pk=contract.pk).update(
            status=contract_flow._status_row(S.PENDING_MANAGER), manager_signed_at=timezone.now()
        )
        _assert_contract_first(
            lambda: contract_original.record_original(
                contract.pk, pw.director, scan=scan(), signer=None, signed_on=timezone.localdate()
            )
        )


@pytest.mark.parametrize("contracts", [1, 30])
def test_the_project_list_reads_the_returns_once(pw, contracts):  # noqa: F811
    for n in range(contracts):
        deal = w.make_deal(pw.client, DealStageCode.CLOSED_WON, title=f"Проект {n}")
        contract = w.add_contract(deal, w.add_quote(deal, 1, QuoteStatusCode.APPROVED, "100"), S.DRAFT)
        Request.objects.create(
            kind="contract",
            object_id=contract.pk,
            number=contract.number,
            fingerprint=fingerprint("contract", Contract.objects.get(pk=contract.pk)),
        )
    client = api(pw.director)
    with CaptureQueriesContext(connection) as captured:
        rows = client.get("/api/v1/crm/projects/?limit=100").json()["results"]

    states = [r["documents"]["contract"]["signing_state"] for r in rows if r["documents"]["contract"]]
    assert states.count("visas") == contracts
    assert len([q for q in captured.captured_queries if "contract.revised" in q["sql"]]) == 1

    ActivityLog.objects.create(
        action="returned", event_code="contract.revised", entity_type="contract", entity_id=contract.pk
    )
    rows = client.get("/api/v1/crm/projects/?limit=100").json()["results"]
    states = [r["documents"]["contract"]["signing_state"] for r in rows if r["documents"]["contract"]]
    assert states.count("visas") == contracts - 1, "the returned one is back to a plain draft"
