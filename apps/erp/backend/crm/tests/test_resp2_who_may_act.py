"""RESP-2, second round: «a working Platform employee» decides who is named, told and assigned, never who may act."""

from __future__ import annotations

import datetime

import pytest
from django.utils import timezone
from integration.models import CrmClientMapping, CrmUserMapping
from integration.services import partner_client
from parties.models import CompanyRelationship, RelationshipRole
from portal.services.client_manager import working_owner
from portal.services.partner_products import notify_submitted
from portal.services.requests import _notify_unrouted_partner_request
from supply.models import SupplierOrder
from supply.services import orders

from accounts.models import CompanyMember, CustomUser
from accounts.testing import as_platform_employee
from crm.models import Deal
from crm.services import contract_remarks, outbox, public_page, request_executor, user_handover
from crm.services.assignment import claim_deal
from crm.services.documents import rt_documents
from crm.tests.projects_world import pw  # noqa: F401 — used by the remarks `world`
from crm.tests.test_calc import _api, _staff, world  # noqa: F401 — the calc `world`
from crm.tests.test_client_remarks_on_behalf import record
from crm.tests.test_contract_remarks import world as remarks_world  # noqa: F401
from notifications.models import Notification

pytestmark = pytest.mark.django_db

SELL = ["quote.send", "quote.build", "deal.read"]
KINDS = ["service", "disabled", "erponly"]


def _record(seller, kind, permissions=SELL):
    crm_id = {"service": 7001, "disabled": 7002, "erponly": None, "normal": 7003}[kind]
    user = _staff(seller, f"{kind}@demo.test", permissions, crm_user_id=crm_id)
    CustomUser.objects.filter(pk=user.pk).update(
        is_service=kind == "service", is_active=kind != "disabled", first_name=kind.title(), phone="+998900000000"
    )
    return CustomUser.objects.get(pk=user.pk)


def _led_by(world, user):  # noqa: F811
    Deal.objects.filter(pk=world["deal"].pk).update(manager=user, assigned_to=None)
    return Deal.objects.select_related("manager", "assigned_to", "company").get(pk=world["deal"].pk)


def _client_facing(deal, monkeypatch) -> dict:
    """What each of the five places says about «ours» on the request."""
    sent = {}
    monkeypatch.setattr(
        "notifications.emails.send_templated_email", lambda template, ctx, **kw: sent.update(ctx=ctx, kw=kw)
    )
    quote = deal.quotes.create(version=1, seller_company=None)
    public_page._send_accepted_next_step_email(quote, "client@demo.test")
    quote.delete()
    return {
        "document": bool(rt_documents._executor_rows(rt_documents._deal_executor(deal))),
        "accept letter": bool(sent["ctx"]["manager_name"] or sent["ctx"]["manager_email"]),
        "send window": bool(outbox.sender_of(deal)["from_name"]),
        "signature": request_executor.signature_request(deal)["executor_id"] is not None,
        "reply to": bool(request_executor.reply_to_for(deal)),
    }


@pytest.mark.parametrize("kind", [*KINDS, "normal"])
def test_every_client_facing_place_shows_the_same_person_or_nobody(world, kind, monkeypatch):  # noqa: F811
    deal = _led_by(world, _record(world["seller"], kind))
    shown = _client_facing(deal, monkeypatch)
    assert set(shown.values()) == {kind == "normal"}, shown


@pytest.mark.parametrize("kind", KINDS)
def test_a_request_led_by_such_a_record_is_free_to_take(world, kind):  # noqa: F811
    seller = _staff(world["seller"], "seller2@demo.test", SELL, crm_user_id=7101)
    who = _record(world["seller"], kind)
    deal = _led_by(world, who)
    assert deal.pk in {row["id"] for row in user_handover.list_orphans(seller)}
    response = _api(seller).post(f"/api/v1/calc/{deal.pk}/executor/", {"executor": seller.pk}, format="json")
    assert response.status_code == 200, response.content
    Deal.objects.filter(pk=deal.pk).update(assigned_to=who, manager=None)
    claimed, error = claim_deal(deal.pk, seller)
    assert error is None and claimed.assigned_to_id == seller.pk


@pytest.mark.parametrize("kind", KINDS)
def test_a_new_request_is_not_assigned_to_such_an_owner(world, kind):  # noqa: F811
    company = world["deal"].company
    record_ = _record(world["seller"], kind)
    if kind == "erponly":
        return  # the CRM owner is found by the mapping: such a record is never an owner
    CrmClientMapping.objects.create(
        company=company, crm_client_id=9, owner_crm_user_id=record_.crm_user_mapping.crm_user_id
    )
    assert working_owner(company) is None
    normal = _record(world["seller"], "normal")
    CrmClientMapping.objects.filter(company=company).update(owner_crm_user_id=7003)
    assert working_owner(company) == normal


@pytest.mark.parametrize("kind", KINDS)
def test_partner_cards_of_such_a_responsible_go_to_the_reviewers(world, kind):  # noqa: F811
    reviewer = _staff(world["seller"], "reviewer@demo.test", ["catalog.publish"], crm_user_id=7200)
    company = world["deal"].company
    CompanyRelationship.objects.create(
        company=company, role=RelationshipRole.PARTNER, responsible=_record(world["seller"], kind)
    )
    notify_submitted(company, 2)
    assert list(
        Notification.objects.filter(event_code="portal.partner_products_submitted").values_list("user", flat=True)
    ) == [reviewer.pk]


@pytest.mark.parametrize("kind", [*KINDS, "normal"])
def test_partner_request_notices_go_to_a_working_responsible_else_to_the_administrators(world, kind):  # noqa: F811
    company = world["deal"].company
    responsible = _record(world["seller"], kind)
    CompanyRelationship.objects.create(company=company, role=RelationshipRole.PARTNER, responsible=responsible)
    _notify_unrouted_partner_request(company, world["deal"], "Bearings")
    partner_client._notify_conflict(company, 5, None)
    partner_client._notify_unverified(company, 5)
    rows = Notification.objects.filter(
        event_code__in=["portal.partner_request_unrouted", "partner.crm_conflict", "partner.crm_unverified"]
    )
    expected = responsible.pk if kind == "normal" else None
    assert list(rows.values_list("user", flat=True)) == [expected] * 3


@pytest.mark.parametrize("kind", ["service", "erponly"])
def test_an_overdue_order_with_nobody_to_tell_reaches_the_administrators(world, kind):  # noqa: F811
    for member in CompanyMember.objects.all():
        member.company_roles.clear()
    only = _record(world["seller"], kind, ["supply.manage"])
    order = SupplierOrder.objects.create(
        number="SO-RESP2",
        number_year=2026,
        number_seq=1,
        supplier=world["seller"],
        created_by=only,
        status="sent",
        expected_date=timezone.localdate() - datetime.timedelta(days=3),
    )
    assert orders.notify_overdue() == 1
    row = Notification.objects.get(event_code="supplier_order.overdue")
    assert row.user_id is None and row.audience == Notification.AUDIENCE_PLATFORM_ADMIN
    order.refresh_from_db()
    assert order.overdue_notified_at is not None


def test_an_erp_only_holder_still_objects_and_is_counted_but_not_named_or_told(remarks_world):  # noqa: F811
    world = remarks_world  # noqa: F811
    CrmUserMapping.objects.filter(user=world.legal).delete()
    for user in (world.director, world.accountant):
        as_platform_employee(user)
    assert record(world)[1] is None
    assert not Notification.objects.filter(user=world.legal, event_code="contract.remark_received").exists()
    assert contract_remarks.vote(world.contract.id, world.legal, agree=False, comment="Нет")[1] is None
    for user in (world.director, world.accountant):
        contract_remarks.vote(world.contract.id, user, agree=True)
    world.contract.refresh_from_db()
    assert world.contract.status.code == "PENDING_CLIENT"
    assert world.contract.remarks.get().votes.filter(agree=False).count() == 1
