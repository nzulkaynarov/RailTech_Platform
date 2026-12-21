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


def test_nobody_holds_the_right_names_who_can_assign_it_not_admins(pw, grant):  # noqa: F811
    """Права не держит никто — отказ называет тех, кто может его назначить (`team.manage`), с `assign: true`; пустого списка
    без выхода нет. Администратор платформы (суперпользователь) не назван."""
    CompanyRole.objects.filter(company=pw.own).update(permissions=[])
    grant(pw.supply, "team.manage")
    _name(pw.supply, "Олег", "Снабженцев")
    contract = contract_in(pw, S.DRAFT)
    response = _send(pw.manager, contract)
    assert response.status_code == 403
    who = response.json()["who_can"]
    assert [(p["name"], p["assign"]) for p in who] == [("Олег Снабженцев", True)]
    assert "own.test" not in response.content.decode()


def test_zone_without_holders_names_who_can_assign_it(pw, grant):  # noqa: F811
    CompanyRole.objects.filter(company=pw.own).update(permissions=[])
    grant(pw.supply, "team.manage")
    _name(pw.supply, "Олег", "Снабженцев")
    assert zone_access.who_can("quote.build") == [{"name": "Олег Снабженцев", "position": None, "assign": True}]
    grant(pw.accountant, "quote.build", "quote.send")  # новая роль: прежние обнулены выше
    _name(pw.accountant, "Вера", "Бухгалтерова")
    assert [p["name"] for p in zone_access.who_can("quote.build")] == ["Вера Бухгалтерова"]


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
