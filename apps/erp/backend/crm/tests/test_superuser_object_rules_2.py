"""RESP-OWNER-2: the places where «is the platform owner» still replaced a rule of the object — deleting a request,
accepting goods, the back-office gate of a calculation, sending a quote nobody issues and company charge templates."""

from __future__ import annotations

import pytest
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory

from accounts.models import CompanyMember, CustomUser
from crm.constants import DealStageCode, FulfillmentStatusCode, QuoteStatusCode
from crm.models import ActivityLog, Deal, DealStage, QuoteStatus
from crm.services import calculation, fulfillment
from crm.services.quotes.lifecycle_gates import assert_sendable
from crm.tests.test_calc import _api, world  # noqa: F401 — fixture
from crm.tests.test_superuser_object_rules import _quote, _root
from crm.views.quotes.charges import ChargeTemplateViewSet

pytestmark = pytest.mark.django_db


def _delete(user, deal):
    return _api(user).delete(f"/api/v1/crm/deals/{deal.pk}/")


def _without_membership(user):
    CompanyMember.objects.filter(user=user).delete()
    return CustomUser.objects.get(pk=user.pk)


def test_a_request_past_draft_is_not_deleted_by_the_owner_even_with_the_right(world):  # noqa: F811
    response = _delete(_root(world, ["deal.manage"]), world["deal"])
    assert response.status_code == 403 and response.json()["detail"] == "DEAL_DELETE_ONLY_DRAFT", response.json()
    assert Deal.objects.filter(pk=world["deal"].pk).exists()


def test_deleting_a_draft_asks_for_the_right_and_is_journaled(world):  # noqa: F811
    deal = world["deal"]
    Deal.objects.filter(pk=deal.pk).update(stage=DealStage.objects.get(code=DealStageCode.DRAFT))
    refused = _delete(_root(world), deal)
    assert refused.status_code == 403 and refused.json()["detail"] == "ROLE_NOT_PERMITTED", refused.json()
    assert not ActivityLog.objects.filter(event_code="deal.deleted").exists()

    root = _root(world, ["deal.manage"], "root-manager@demo.test")
    assert _delete(root, deal).status_code == 204
    assert not Deal.objects.filter(pk=deal.pk).exists()
    entry = ActivityLog.objects.get(event_code="deal.deleted")
    assert (entry.user, entry.entity_type, entry.entity_id, entry.company_id) == (
        root,
        "deal",
        deal.pk,
        deal.company_id,
    )
    assert entry.before_data["title"] == deal.title


@pytest.mark.parametrize("status", [FulfillmentStatusCode.ACCEPTED, FulfillmentStatusCode.DISPUTED])
def test_nobody_marks_the_acceptance_without_a_source(world, status):  # noqa: F811
    root = _root(world, ["fulfillment.manage"])
    fulfillment.ensure_fulfillment(world["deal"])
    obj, error = fulfillment.update_fulfillment_status(world["deal"].pk, root, status)
    assert (obj, error) == (None, "FULFILLMENT_ACCEPTANCE_IS_BUYER_STEP")


def test_the_calculation_screens_ask_the_owner_to_be_an_employee(world):  # noqa: F811
    root = _root(world)
    assert calculation.request_card(world["deal"].pk, root)
    with pytest.raises(calculation.CalcError) as refusal:
        calculation.request_card(world["deal"].pk, _without_membership(root))
    assert refusal.value.code == "BACKOFFICE_ONLY"


def test_a_quote_nobody_issues_is_not_sent_by_the_owner_either(world):  # noqa: F811
    quote = _quote(world)
    quote.status = QuoteStatus.objects.get(code=QuoteStatusCode.READY_TO_SEND)
    quote.seller_company, quote.prepared_by = None, None
    with pytest.raises(ValueError, match="QUOTE_NOT_CLAIMED"):
        assert_sendable(quote, _root(world, ["quote.send"]), channels=["telegram"])
    quote.seller_company = world["seller"]
    assert assert_sendable(quote, _root(world, ["quote.send"], "root-sender@demo.test"), channels=["telegram"])


def test_charge_templates_stay_a_setting_of_the_company_the_owner_belongs_to(world):  # noqa: F811
    root = _root(world)

    def check(user):
        request = APIRequestFactory().post("/")
        request.user = user
        view = ChargeTemplateViewSet()
        view.request = request
        view._assert_company_admin(view._seller_company_id())

    check(root)  # settings are his without a role
    with pytest.raises(PermissionDenied, match="NO_SELLER_COMPANY"):
        check(_without_membership(root))
