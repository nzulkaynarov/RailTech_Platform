"""SEC-ERP-1: saying who gives access costs the queue the same number of queries for one row and for many."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from parties.models import (
    Company,
    Contact,
    PartnerApplication,
    PartnerApplicationStatus,
    PartnerContractApproval,
    PartnerContractSource,
)
from portal.desk import service_partner_applications as service
from portal.models import PortalMessage
from portal.tests.test_partner_application_gate import DESK, make_app

from catalog.tests.desk_world import build_world

pytestmark = pytest.mark.django_db


@pytest.fixture
def supply():
    return build_world()["clients"]["supply"]


def add_row(kind, index):
    inn = f"78{index:07d}"
    company = Company.objects.create(name=f"ООО Строка {index}", inn=inn, is_active=True)
    bound = {}
    if kind == "closed":
        PortalMessage.objects.create(company=company, direction="manager", text="Прежняя переписка")
    elif kind in ("people", "bound"):
        Contact.objects.create(company=company, name="Анна", email=f"p{index}@company.example", is_admin=True)
    if kind == "bound":
        bound = {"company": company, "status": PartnerApplicationStatus.CONTRACT_SENT}
    make_app(inn=inn, email=f"a{index}@applicant.example", **bound)


def queries(client):
    with CaptureQueriesContext(connection) as captured:
        response = client.get(f"{DESK}/")
    assert response.status_code == 200, response.content
    return len(captured), response.json()["items"]


@pytest.mark.parametrize(
    ("kind", "access"), [("closed", "closed"), ("people", "company"), ("nobody", None), ("bound", "company")]
)
def test_the_field_costs_the_same_for_one_row_and_for_eleven(supply, monkeypatch, kind, access):
    added = {}
    supply.get(f"{DESK}/")
    for rows in (1, 11):
        for index in range(PartnerApplication.objects.count(), rows):
            add_row(kind, index)
        total, items = queries(supply)
        assert [item["company_access"] for item in items] == [access] * rows
        with monkeypatch.context() as without:
            without.setattr(service, "_company_access", lambda *args: None)
            without.setattr(service, "_facts", lambda ids: None, raising=False)
            baseline = queries(supply)[0]
        added[rows] = total - baseline
        print(f"\nQUERIES {kind} rows={rows} total={total} without={baseline} added={added[rows]}")

    assert added[11] == added[1]


@pytest.mark.parametrize("who", ["supply", "director"])
def test_the_queue_costs_the_same_for_one_row_and_for_eleven(who):
    """PARTNER-QUEUE-1: who decides on a contract is read once per queue, not for every row. The rows are bound to a
    company: an unbound one adds its own single lookup by INN."""
    world = build_world()
    viewer = world["clients"][who]
    requester = world["users"]["supply"]
    company = Company.objects.create(name="ООО Кандидат", inn="799999999", is_active=True)
    viewer.get(f"{DESK}/")
    totals = {}
    for rows in (1, 11):
        for index in range(PartnerApplication.objects.count(), rows):
            app = make_app(inn=f"79{index:07d}", email=f"b{index}@applicant.example")
            PartnerApplication.objects.filter(pk=app.pk).update(
                company=company,
                contract_source=PartnerContractSource.UPLOAD,
                contract_approval=PartnerContractApproval.REQUESTED,
                contract_approval_requested_by=requester,
                remarks_source="phone",
                remarks_recorded_by=requester,
            )
        totals[rows], items = queries(viewer)
        assert [item["contract_approval"] for item in items] == [PartnerContractApproval.REQUESTED] * rows
        assert all(item["remarks_by_staff"]["recorded_by"] for item in items)
        assert all(item["contract_waiting_for"] == items[0]["contract_waiting_for"] for item in items)

    assert totals[11] == totals[1], totals
