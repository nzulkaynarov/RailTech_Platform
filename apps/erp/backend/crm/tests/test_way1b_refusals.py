"""WAY-1b: отказ ERP на пути сделки называет, кто может (`who_can`), по правилу ACCESS-HINT и выдачи CRM.

Один отказ роли (`ROLE_NOT_PERMITTED`) несёт имена и должности держателей права; контактов нет; клиент и посторонний имён не
получают; суперпользователь и служебная запись в списке не стоят. «Кто выдаст» — держатель `team.manage`, у которого есть
и выдаваемое право (не выше своего уровня, ADR-0033 п. 6), а не любой держатель `admin`.
"""

import pytest
from accounts.models import CompanyRole

from crm.constants import ContractStatusCode as S
from crm.services import zone_access
from crm.tests.projects_world import api, contract_in, pw  # noqa: F401

pytestmark = pytest.mark.django_db


def _name(user, first, last):
    user.first_name, user.last_name = first, last
    user.save(update_fields=["first_name", "last_name"])
    return f"{first} {last}"


def _send(user, contract):
    return api(user).post(f"/api/v1/crm/contracts/{contract.id}/send-to-client/", {}, format="json")


def test_role_refusal_names_who_holds_the_right_without_contacts(pw):  # noqa: F811
    names = {_name(pw.director, "Дарья", "Директорова"), _name(pw.accountant, "Вера", "Бухгалтерова")}
    contract = contract_in(pw, S.DRAFT)
    response = _send(pw.manager, contract)
    assert response.status_code == 403 and response.json()["detail"] == "ROLE_NOT_PERMITTED"
    who = response.json()["who_can"]
    assert {p["name"] for p in who} == names
    assert all(set(p) == {"name", "position"} for p in who)
    assert "own.test" not in response.content.decode()  # ни почты сотрудников, ни администратора


def test_outsider_and_client_get_the_refusal_without_names(pw):  # noqa: F811
    contract = contract_in(pw, S.DRAFT)
    for user in (pw.outsider, pw.stranger):
        response = _send(user, contract)
        assert response.status_code == 403
        assert "who_can" not in response.json()


def test_nobody_holds_the_right_gives_an_empty_list_not_admins(pw):  # noqa: F811
    CompanyRole.objects.filter(company=pw.own).update(permissions=[])
    contract = contract_in(pw, S.DRAFT)
    response = _send(pw.manager, contract)
    assert response.status_code == 403 and response.json()["who_can"] == []


def test_grantors_follow_the_crm_grant_rule(pw, grant):  # noqa: F811
    """Кто выдаст право: `team.manage` и само право. Держатель одного `team.manage` без права не назван."""
    grant(pw.supply, "quote.build", "team.manage")  # админ без права: выдать `contract.manage` не может
    grant(pw.accountant, "contract.manage", "contract.sign", "team.manage")
    # accountant держит contract.manage и team.manage: может выдать contract.manage; supply (только team.manage + quote.build) — нет
    names = [p["name"] for p in zone_access.who_can_grant("contract.manage")]
    assert names == [pw.accountant.email]
    assert zone_access.who_can_grant("quote.visa_goods") == []
    # несколько прав: может выдать любое из них
    assert names == [p["name"] for p in zone_access.who_can_grant("contract.manage", "quote.visa_goods")]
