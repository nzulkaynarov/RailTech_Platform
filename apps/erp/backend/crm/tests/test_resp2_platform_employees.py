"""RESP-2: «who can», «hand over to» and «is told» name only working Platform employees.

A record that is a service one, disabled or known to ERP only (never provisioned by CRM, so it cannot sign in) is in
none of the lists; an ordinary employee stays.
"""

from __future__ import annotations

import pytest
from integration.models import CrmClientMapping, CrmUserMapping
from parties.models import CompanyRelationship, RelationshipRole
from portal.desk import service as desk
from portal.serializers import ClientRequestSerializer
from portal.services.client_manager import client_manager_card
from portal.services.mail_context import responsible_manager_email
from portal.services.partner_products import catalog_reviewers

from accounts.models import CompanyMember, CustomUser
from crm.models import Deal
from crm.services import contract_remarks, contract_templates, deal_recipients, request_executor, zone_access
from crm.services.assignment import assign_deal
from crm.services.quotes.access import quote_senders
from crm.tests.test_calc import _staff, world  # noqa: F401 — the `world` fixture

pytestmark = pytest.mark.django_db

PERMISSIONS = ["quote.send", "contract.sign", "fulfillment.act", "catalog.publish"]


@pytest.fixture
def people(world):  # noqa: F811
    seller = world["seller"]
    made = {
        kind: _staff(seller, f"{kind}@demo.test", PERMISSIONS, crm_user_id=crm_id)
        for kind, crm_id in (("normal", 9001), ("service", 9002), ("disabled", 9003), ("erponly", None))
    }
    CustomUser.objects.filter(pk=made["service"].pk).update(is_service=True)
    CustomUser.objects.filter(pk=made["disabled"].pk).update(is_active=False)
    for user in made.values():
        user.refresh_from_db()
    return made


def _assert_only_normal(found_ids, people):
    found = set(found_ids)
    assert people["normal"].pk in found
    assert not found & {people[kind].pk for kind in ("service", "disabled", "erponly")}


LISTS = {
    "rights holders (who_can of the project card: «Выпускает акт»)": lambda _: (
        deal_recipients.permission_holder_user_ids("fulfillment.act")
    ),
    "signals: the step's holders": lambda _: deal_recipients.doer_or_holders(None, "fulfillment.act"),
    "hand over to a colleague": lambda _: [u.pk for u in zone_access.holders_of("quote.send")],
    "contract deviation holders": lambda _: [
        u.pk for u in contract_remarks.told(contract_remarks._holders(contract_remarks.DECIDE_PERMISSION))
    ],
    "catalog reviewers": lambda _: [u.pk for u in catalog_reviewers()],
    "responsible for a supplier": lambda _: [u.pk for u in desk.responsible_options()],
}


@pytest.mark.parametrize("name", LISTS)
def test_a_list_names_only_working_platform_employees(world, people, name):  # noqa: F811
    _assert_only_normal(LISTS[name](world), people)


def test_template_deviation_is_told_to_platform_employees_only(world, people):  # noqa: F811
    for user in people.values():
        role = CompanyMember.objects.get(user=user).company_roles.first()
        role.permissions = [*role.permissions, contract_templates.APPROVE_PERMISSION]
        role.save(update_fields=["permissions"])
    _assert_only_normal([u.pk for u in contract_templates._holders_to_notify(world["seller"].pk)], people)


def test_who_may_send_a_quote_names_platform_employees_only(world, people):  # noqa: F811
    quote = world["deal"].quotes.create(version=1, prepared_by=people["normal"])
    Deal.objects.filter(pk=world["deal"].pk).update(manager=None)
    for user in people.values():
        role = CompanyMember.objects.get(user=user).company_roles.first()
        role.permissions = [*role.permissions, "quote.review"]
        role.save(update_fields=["permissions"])
    names = {row["name"] for row in quote_senders(quote)}
    assert names == {"Normal"}


def test_an_erp_only_or_service_lead_is_not_told_and_the_appointers_are(world, people):  # noqa: F811
    head = _staff(world["seller"], "head@demo.test", ["deal.assign"], crm_user_id=9010)
    for kind in ("service", "disabled", "erponly"):
        Deal.objects.filter(pk=world["deal"].pk).update(manager=people[kind], assigned_to=None)
        deal = Deal.objects.get(pk=world["deal"].pk)
        assert deal_recipients.responsible_seller_ids(deal) == []
        assert deal_recipients.deal_event_recipients(deal, event="test") == [head.pk]


@pytest.mark.parametrize("kind", ["service", "disabled", "erponly"])
def test_such_a_record_is_not_a_hand_over_or_assignment_target(world, people, kind):  # noqa: F811
    assert request_executor._eligible(people[kind]) is False
    head = _staff(world["seller"], "head@demo.test", ["deal.assign"], crm_user_id=9010)
    _, error = assign_deal(world["deal"].pk, head, people[kind].pk)
    assert error == "ASSIGNEE_NOT_IN_OWN_COMPANY"


@pytest.mark.parametrize("kind", ["service", "disabled", "erponly"])
def test_the_client_of_such_a_manager_has_no_personal_manager(world, people, kind):  # noqa: F811
    client = world["deal"].company
    record = people[kind]
    if kind != "erponly":  # the CRM owner is found by the mapping, an ERP-only record cannot be one
        CrmClientMapping.objects.create(
            company=client, crm_client_id=501, owner_crm_user_id=record.crm_user_mapping.crm_user_id
        )
    Deal.objects.filter(pk=world["deal"].pk).update(manager=record, assigned_to=None)
    deal = Deal.objects.get(pk=world["deal"].pk)
    assert client_manager_card(client) is None
    assert ClientRequestSerializer().get_manager_name(deal) is None
    Deal.objects.filter(company=client).exclude(pk=deal.pk).delete()
    assert responsible_manager_email(client.pk) is None
    signature = request_executor.signature_request(deal)
    assert signature["executor_id"] is None and request_executor.reply_to_for(deal) == []


def test_an_erp_only_responsible_of_a_partner_is_not_the_clients_manager(world, people):  # noqa: F811
    client = world["deal"].company
    relation = CompanyRelationship.objects.create(
        company=client, role=RelationshipRole.PARTNER, responsible=people["erponly"]
    )
    assert client_manager_card(client) is None
    relation.responsible = people["normal"]
    relation.save(update_fields=["responsible"])
    assert client_manager_card(client)["name"] == "Normal"


def test_a_normal_lead_stays_the_clients_manager(world, people):  # noqa: F811
    client = world["deal"].company
    CrmClientMapping.objects.create(company=client, crm_client_id=501, owner_crm_user_id=9001)
    assert client_manager_card(client)["name"] == "Normal"
    assert CrmUserMapping.objects.get(user=people["normal"]).crm_user_id == 9001
