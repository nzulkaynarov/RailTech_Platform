"""RESP-OWNER-1: the platform owner (an ERP superuser) acts on a request, calculation, quote, payment and catalogue card
by the rights of his own roles, like everyone else (DECISIONS 2026-12-21, RESP-3). Sections, settings and granting of
rights stay his without a role. Every refusal names who can; system calls (no actor) keep working.
"""

from __future__ import annotations

import pytest
from ai import views_imports as ai_imports
from finance import views_receivables
from finance.services import receivables
from inventory import access as inventory_access
from portal.desk import service_bank_changes
from portal.desk import views as partner_views
from sales.services import delivery_progress

from accounts.constants import Permission
from accounts.models import CompanyMember, CustomUser
from accounts.services import permissions
from accounts.services.permissions import SUPERUSER_PERMISSIONS
from catalog import publishing
from core.permissions import require_action_right
from crm.models import Quote, QuoteApprovalStep
from crm.models.approvals import StepTrigger
from crm.services import act_flow, approvals, calculation, contract_flow, contracts, deals, draft_quote, zone_access
from crm.services.quotes import access, client_decision
from crm.tests.test_calc import _api, _staff, _started, world  # noqa: F401 — fixture

pytestmark = pytest.mark.django_db

OBJECT_CODES = sorted(set(Permission.values) - SUPERUSER_PERMISSIONS - {Permission.CATALOG_OWN_ONLY.value})


def _root(world, permissions_=None, email="root@demo.test"):  # noqa: F811
    """A superuser who is a member of the own company; `permissions_` — the rights of his roles (none by default)."""
    user = _staff(world["seller"], email, permissions_ or [])
    CustomUser.objects.filter(pk=user.pk).update(is_superuser=True, is_staff=True)
    return CustomUser.objects.get(pk=user.pk)


def _quote(world):  # noqa: F811
    _started(world)
    return Quote.objects.get(deal=world["deal"])


# rule -> (right it asks for, check(user, quote) -> bool)
OBJECT_RULES = {
    "calc goods visa": ("quote.visa_goods", lambda u, q: calculation.has_perm(u, "quote.visa_goods")),
    "calc services visa": ("quote.visa_services", lambda u, q: calculation.has_perm(u, "quote.visa_services")),
    "stock": ("supply.manage", lambda u, q: inventory_access.can_manage_supply(u)),
    "shipments": ("fulfillment.manage", lambda u, q: inventory_access.can_manage_fulfillment(u)),
    "quote pricing": ("quote.edit_pricing", lambda u, q: permissions.can_edit_quote_pricing(u)),
    "manual rate": ("finance.rates", lambda u, q: permissions.can_manage_quote_rates(u)),
    "purchase actuals": ("finance.rates", lambda u, q: permissions.can_record_purchase_actuals(u)),
    "client decision": ("deal.manage", lambda u, q: client_decision.may_record(u)),
    "delivery mark": ("fulfillment.manage", lambda u, q: delivery_progress.may_mark(u)),
    "act": ("fulfillment.act", lambda u, q: act_flow.may_issue_acts(u)),
    "quote copy": ("quote.build", lambda u, q: access.can_duplicate_quote(u, q)),
    "contract": ("contract.manage", lambda u, q: contract_flow.may(u, "contract.manage")),
    "contract signature": ("contract.sign", lambda u, q: contracts.viewer_can_sign_manager(u, None)),
    "deal stage": ("deal.manage", lambda u, q: deals.assert_user_may_change_stage(q.deal, u, "SOURCING") is None),
    "payment": ("finance.payment", lambda u, q: receivables._may_pay(u) and receivables._forbidden(u) is None),
    "payment button": ("finance.payment", lambda u, q: views_receivables._can_pay(u)),
    "bank change": ("finance.payment", lambda u, q: service_bank_changes.can_decide(u)),
    "partner card": ("supply.manage", lambda u, q: partner_views._can_manage(u)),
    "partner invite": ("supply.manage", lambda u, q: partner_views._can_invite(u)),
    "price list": ("supply.manage", lambda u, q: ai_imports._holds(u, ("supply.manage",))),
    "catalogue publish": ("catalog.publish", lambda u, q: publishing.holds(u, "catalog.publish")),
}


@pytest.mark.parametrize("rule", sorted(OBJECT_RULES))
def test_an_object_rule_asks_the_superuser_for_the_right_of_his_roles(world, rule):  # noqa: F811
    right, check = OBJECT_RULES[rule]
    quote = _quote(world)
    assert check(_root(world), quote) is False
    assert check(_root(world, [right], "root-holder@demo.test"), quote) is True
    assert check(_staff(world["seller"], "holder@demo.test", [right]), quote) is True


@pytest.mark.parametrize("code", OBJECT_CODES)
def test_no_object_right_without_a_role(world, code):  # noqa: F811
    root = _root(world)
    assert permissions.staff_has_permission(root, code) is False
    assert permissions.member_has_permission(root, world["seller"].pk, code) is False


def test_sections_settings_and_granting_stay_without_a_role(world):  # noqa: F811
    root = _root(world)
    for code in SUPERUSER_PERMISSIONS:
        assert permissions.member_has_permission(root, world["seller"].pk, code), code
    assert permissions.can_view_quote_costs(root) is True
    # no membership at all: the first setup still works
    CompanyMember.objects.filter(user=root).delete()
    assert permissions.staff_has_permission(CustomUser.objects.get(pk=root.pk), "team.manage") is True


def test_system_calls_keep_working(world):  # noqa: F811
    quote = _quote(world)
    assert contract_flow.may(None, "contract.manage") is True
    assert contract_flow.is_staff(None) is True
    assert act_flow.may_issue_acts(None) is True
    assert deals.assert_user_may_change_stage(quote.deal, None, "SOURCING") is None


def test_the_gate_of_a_prepare_window_names_who_can(world):  # noqa: F811
    with pytest.raises(Exception) as refusal:
        require_action_right(_root(world), "quote.send")
    assert refusal.value.refused_rule == "quote.send"
    require_action_right(_root(world, ["quote.send"], "root-sender@demo.test"), "quote.send")
    require_action_right(_root(world, email="root-settings@demo.test"), "settings.edit")


def test_the_visa_of_a_line_refuses_the_superuser_and_names_the_holders(world):  # noqa: F811
    goods, _services = _started(world)
    url = f"/api/v1/calc/{world['deal'].pk}/lines/{goods}/visa/"
    response = _api(_root(world)).post(url, {}, format="json")
    body = response.json()
    assert response.status_code == 403, body
    assert body["who_can"], body


def test_a_quote_step_is_closed_by_its_executor_not_by_the_superuser(world):  # noqa: F811
    quote = _quote(world)
    member = CompanyMember.objects.get(user=world["engineer"])
    step = QuoteApprovalStep.objects.create(
        quote=quote, approver=member, order=1, trigger_reason=StepTrigger.CALC_VISA, is_auto=True
    )
    root = _root(world)
    assert approvals.may_act_on_step(step, root, world["seller"].pk) is False
    assert approvals.may_act_on_step(step, world["engineer"], world["seller"].pk) is True
    response = _api(root).post(
        f"/api/v1/crm/quotes/{quote.pk}/approval-act/", {"step_id": step.pk, "decision": "APPROVE"}, format="json"
    )
    assert response.status_code == 403, response.json()
    assert response.json()["who_can"] == zone_access.people([world["engineer"]])


def test_recall_is_the_authors_and_the_refusal_names_him(world):  # noqa: F811
    quote = _quote(world)
    builder = _root(world, ["quote.build"])  # passes the gate of the screen, still not the author
    response = _api(builder).post(f"/api/v1/crm/quotes/{quote.pk}/recall/", {}, format="json")
    assert response.status_code == 403, response.json()
    assert response.json()["who_can"] == zone_access.people([quote.prepared_by])


def test_a_member_superuser_without_a_role_is_refused_at_the_payment_endpoint(world):  # noqa: F811
    _staff(world["seller"], "cashier@demo.test", ["finance.payment"], 7001)  # provisioned: may be named
    response = _api(_root(world)).post("/api/v1/crm/invoices/1/record-payment/", {}, format="json")
    body = response.json()
    assert response.status_code == 403 and body["detail"] == "ROLE_NOT_PERMITTED", body
    assert body["who_can"] == zone_access.who_can_any(["finance.payment"]) and not body["who_can"][0].get(
        "assign"
    ), body


def test_a_service_of_the_seller_asks_for_a_member(world):  # noqa: F811
    root = _root(world)
    CompanyMember.objects.filter(user=root).delete()
    outsider = CustomUser.objects.get(pk=root.pk)
    assert draft_quote._run_draft_quote_gates(world["deal"].pk, outsider)[3] == "ONLY_SELLER_CAN_BUILD_QUOTE"


def test_a_card_of_nobody_stays_with_the_superuser(world):  # noqa: F811
    root = _root(world)
    rail = world["rail"]
    rail.owner_company = None
    assert publishing.can_manage(root, rail) is True
    rail.owner_company = world["seller"]
    assert publishing.can_manage(root, rail, permission="catalog.publish") is False
