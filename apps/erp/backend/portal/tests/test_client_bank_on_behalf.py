# flake8: noqa: F811
"""КЛИЕНТ-ЗАМЕЧАНИЯ: новый банковский счёт клиента без Кабинета сотрудник вносит «со слов» — тот же путь, что у партнёра.

Защиты, без которых тесты краснеют (мутационная проверка в PR): право по `party` (клиент — `deal.manage` и компания из
«Клиентов», партнёр — `supply.manage`), счёт не действует до подтверждения бухгалтером, пометка «чьи слова» в очереди.
"""

import pytest
from integration.models import CrmClientMapping
from parties.models import Company, CompanyBankAccount
from portal.models import BankDetailsChangeRequest
from portal.tests.test_bank_change import NEW_ACC
from portal.tests.test_partner_contract_pd1 import supply, world  # noqa: F401
from portal.tests.test_partner_on_behalf import CHANGES, ORGS, who

from accounts.services.bank_accounts import set_uzs_account

pytestmark = pytest.mark.django_db


@pytest.fixture
def client_company(world):
    company = Company.objects.create(name="Клиент без кабинета", inn="309100777")
    CrmClientMapping.objects.create(company=company, crm_client_id=78)
    set_uzs_account(company, "20208000123456789002", "00440", bank_name="АКИБ Ипотека Банк")
    return company


def record(client, company, **extra):
    return client.post(
        f"{ORGS}/{company.pk}/bank-account-on-behalf/", {**who(), **NEW_ACC, "party": "client", **extra}, format="json"
    )


def test_client_account_waits_for_the_accountant_and_the_queue_says_whose_words(world, supply, client_company):
    before = list(CompanyBankAccount.objects.filter(company=client_company).values_list("account", flat=True))

    response = record(supply, client_company)

    assert response.status_code == 201, response.content
    row = response.json()
    assert row["status"] == "pending" and row["on_behalf"]["party"] == "client"
    assert list(CompanyBankAccount.objects.filter(company=client_company).values_list("account", flat=True)) == before
    item = BankDetailsChangeRequest.objects.get(company=client_company)
    assert item.source_party == "client" and item.recorded_by.email == world["users"]["supply"].email
    accountant = world["clients"]["accountant"]
    assert accountant.get(f"{CHANGES}/?status=pending").json()["items"][0]["on_behalf"]["party"] == "client"
    assert accountant.post(f"{CHANGES}/{item.pk}/approve/").status_code == 200
    assert CompanyBankAccount.objects.get(company=client_company, is_default=True).account == NEW_ACC["account"]


def test_a_partner_record_without_party_is_still_the_partners(world, supply, client_company):
    response = supply.post(
        f"{ORGS}/{client_company.pk}/bank-account-on-behalf/", {**who(), **NEW_ACC}, format="json"
    )

    assert response.status_code == 201 and response.json()["on_behalf"]["party"] == "partner"


def test_rights_follow_the_party(world, supply, client_company):
    from catalog.tests.desk_world import client_for, make_staff

    engineer = client_for(make_staff(world["own"], "engineer", ["deal.manage"], label="dealonly"))  # без supply.manage
    accountant = world["clients"]["accountant"]

    assert record(accountant, client_company).status_code == 403
    assert record(engineer, client_company).status_code == 201
    BankDetailsChangeRequest.objects.all().delete()
    partner = engineer.post(
        f"{ORGS}/{client_company.pk}/bank-account-on-behalf/", {**who(), **NEW_ACC, "party": "partner"}, format="json"
    )
    assert partner.status_code == 403
    assert not BankDetailsChangeRequest.objects.exists()


def test_client_account_needs_deal_manage_and_a_company_from_the_client_book(world, supply, client_company):
    from catalog.tests.desk_world import client_for, make_staff

    supply_only = client_for(make_staff(world["own"], "supply", ["supply.manage"], label="supplyonly"))
    assert record(supply_only, client_company).status_code == 403  # снабжение клиента не ведёт

    from parties.models.relationships import CompanyRelationship, RelationshipRole

    partner = Company.objects.create(name="Только партнёр", inn="309100999")  # не в «Клиентах»: счёт клиента внести нельзя
    CompanyRelationship.objects.create(company=partner, role=RelationshipRole.PARTNER)
    assert record(supply, partner).status_code == 403
    assert not BankDetailsChangeRequest.objects.exists()
