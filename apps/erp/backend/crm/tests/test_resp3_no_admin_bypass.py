"""RESP-3: администратора платформы в правилах «кто действует вместо ведущего» нет (DECISIONS 2026-12-16, п. 2).

Суперпользователь без роли получает отказ, который называет тех, кто может; держатель возможности по роли проходит;
заявка, чей ведущий — служебная, отключённая или вышедшая из компании запись, свободна: берёт любой, кто отправляет КП.
"""

from __future__ import annotations

import pytest
from integration.models import CrmUserMapping

from accounts.models import CompanyMember, CustomUser
from accounts.services.permissions import holds_by_role, is_seller
from crm.models import Deal
from crm.services import assignment
from crm.services import calculation as calc
from crm.services import request_executor, zone_access
from crm.tests.test_calc import _api, _staff, _started, _url, world  # noqa: F401 — фикстура world

pytestmark = pytest.mark.django_db

SELLERS = ["quote.send", "quote.build"]


def _superuser(email="root@demo.test"):
    return CustomUser.objects.create_user(
        email=email,
        username=email,
        password="pw",
        is_active=True,
        is_superuser=True,
        first_name="Root",
    )


def test_a_superuser_without_a_role_is_not_among_the_holders(world):  # noqa: F811
    root = _superuser()
    assert root.pk not in zone_access.holder_ids("deal.manage")
    assert root.pk not in zone_access.holder_ids("quote.send")
    assert zone_access.holders_of("deal.manage") == [
        u for u in zone_access.holders_of("deal.manage") if u.pk != root.pk
    ]


def test_holder_ids_has_no_way_to_add_administrators():
    import inspect

    assert list(inspect.signature(zone_access.holder_ids).parameters) == ["perm"]


def test_a_superuser_without_a_role_does_not_close_hand_over_or_remind(world):  # noqa: F811
    _started(world)
    root = _superuser()
    assert calc.may_act_on_request(world["deal"], root) is False
    assert calc.can_close_request(world["deal"], root) is False
    assert request_executor.can_hand_over(world["deal"], root) is False
    for response in (
        _api(root).post(_url(world, "remind/")),
        _api(root).post(_url(world, "executor/"), {"executor": world["supply"].pk}, format="json"),
    ):
        body = response.json()
        assert response.status_code == 403 and body["detail"] == "ROLE_NOT_PERMITTED"
        # отказ с выходом: называет держателей возможности по имени и должности, без почты и телефона
        assert {p["name"] for p in body["who_can"]} >= {"Engineer"}
        assert all(set(p) == {"name", "position"} for p in body["who_can"])
    card = _api(root).get(_url(world, "request/"))
    assert card.status_code == 200 and card.json()["close"]["allowed"] is False
    assert card.json()["can_hand_over"] is False


def test_a_holder_of_the_capability_passes_and_may_remind(world):  # noqa: F811
    _started(world)
    holder = _staff(world["seller"], "head@demo.test", ["deal.manage"])  # держатель по роли, не ведущий заявки
    assert calc.may_act_on_request(world["deal"], holder) is True
    assert _api(holder).post(_url(world, "remind/")).status_code == 200


def test_a_superuser_who_also_holds_the_role_acts_by_the_role(world):  # noqa: F811
    holder = _staff(world["seller"], "owner-dir@demo.test", ["deal.manage"])
    holder.is_superuser = True
    holder.save(update_fields=["is_superuser"])
    assert calc.may_act_on_request(world["deal"], holder) is True


def test_a_request_of_a_service_or_inactive_leader_is_free(world):  # noqa: F811
    deal = Deal.objects.get(pk=world["deal"].pk)
    taker = _staff(world["seller"], "taker@demo.test", SELLERS)
    reader = world["accountant"]  # deal.read: не работает с заявками
    assert calc.may_act_on_request(deal, taker) is False  # ведущий (supply) действует: чужая заявка не свободна
    for change in (
        {"is_service": True},
        {"is_active": False},
    ):
        CustomUser.objects.filter(pk=world["supply"].pk).update(**change)
        deal = Deal.objects.get(pk=world["deal"].pk)
        assert calc.request_is_free(deal) is True
        assert calc.may_act_on_request(deal, taker) is True
        assert calc.may_act_on_request(deal, reader) is False
        CustomUser.objects.filter(pk=world["supply"].pk).update(is_service=False, is_active=True)


def test_a_leader_who_left_the_company_frees_the_request(world):  # noqa: F811
    taker = _staff(world["seller"], "taker2@demo.test", SELLERS)
    CompanyMember.objects.filter(user=world["supply"]).update(is_active=False)
    assert calc.request_is_free(Deal.objects.get(pk=world["deal"].pk)) is True
    assert calc.may_act_on_request(Deal.objects.get(pk=world["deal"].pk), taker) is True


def test_claim_takes_a_deal_whose_leader_cannot_act_and_refuses_a_live_one(world):  # noqa: F811
    taker = _staff(world["seller"], "taker3@demo.test", [*SELLERS, "deal.manage"])
    Deal.objects.filter(pk=world["deal"].pk).update(assigned_to=world["engineer"])
    deal, error = assignment.claim_deal(world["deal"].pk, taker)
    assert deal is None and error == "DEAL_ALREADY_CLAIMED"
    CustomUser.objects.filter(pk=world["engineer"].pk).update(is_active=False)
    deal, error = assignment.claim_deal(world["deal"].pk, taker)
    assert error is None and deal.assigned_to_id == taker.pk


def test_a_superuser_without_a_role_does_not_manage_the_queue(world):  # noqa: F811
    root = _superuser()
    assert assignment._may_manage_queue(root) is False
    holder = _staff(world["seller"], "queue@demo.test", ["deal.assign"])
    assert assignment._may_manage_queue(holder) is True


# --- возврат ревьюера (RESP-3, часть 1): владелец-директор и суперпользователь-участник через провижининг ---

ADMIN_ONLY = ["team.manage", "settings.edit"]  # набор ADMIN без DIRECTOR: настройки и выдача, заявок нет
WITH_DIRECTOR = [*ADMIN_ONLY, "deal.manage", "quote.send", "quote.review"]


def _provision(perms, *, role="backoffice", superuser=None, crm_user_id=9001, email="owner@demo.test"):
    """Тот же путь, что у CRM: `POST /integration/v1/users` → `provision_crm_user` с участием в компании."""
    from integration.services.provision import provision_crm_user

    body = {
        "crm_user_id": crm_user_id,
        "email": email,
        "name": "Владелец Платформы",
        "role": role,
        "permissions": perms,
    }
    if superuser is not None:
        body["superuser"] = superuser
    result, _ = provision_crm_user(body)
    return CustomUser.objects.get(pk=result["erp_user_id"])


def test_the_owner_keeps_the_rights_of_his_sets_and_is_a_superuser_only_for_settings(world):  # noqa: F811
    _started(world)
    owner = _provision(ADMIN_ONLY, superuser=True)
    assert owner.is_superuser and CompanyMember.objects.filter(user=owner, is_active=True).exists()
    # ADMIN без DIRECTOR: суперпользователь не даёт прав по чужой заявке, отказ называет тех, кто может
    assert calc.may_act_on_request(world["deal"], owner) is False
    assert calc.can_close_request(world["deal"], owner) is False
    refused = _api(owner).post(_url(world, "remind/"))
    assert refused.status_code == 403 and refused.json()["detail"] == "ROLE_NOT_PERMITTED"
    assert refused.json()["who_can"]
    # тот же человек с ADMIN+DIRECTOR (повторный провижининг): права директора сохранены
    again = _provision(WITH_DIRECTOR, superuser=True)
    assert again.pk == owner.pk and again.is_superuser
    assert calc.may_act_on_request(world["deal"], again) is True
    assert _api(again).post(_url(world, "remind/")).status_code == 200


def test_a_superuser_member_without_the_role_is_refused_by_the_object_rules(world):  # noqa: F811
    """Суперпользователь — участник компании без роли, заведённый провижинингом `role=admin` (старый CRM)."""
    _started(world)
    root = _provision([], role="admin", crm_user_id=9002, email="root-member@demo.test")
    assert root.is_superuser and CompanyMember.objects.filter(user=root, is_active=True).exists()
    assert is_seller(root) is True  # участник: отсекает не «не участник», а правило объекта
    assert calc.may_act_on_request(world["deal"], root) is False
    assert calc.can_close_request(world["deal"], root) is False
    refused = _api(root).post(_url(world, "remind/"))
    assert refused.status_code == 403 and refused.json()["who_can"]


def test_the_owner_is_a_backoffice_member_with_a_sync_role_not_all_rights(world):  # noqa: F811
    owner = _provision(ADMIN_ONLY, superuser=True, crm_user_id=9003, email="owner3@demo.test")
    member = CompanyMember.objects.get(user=owner)
    assert [set(r.permissions) for r in member.company_roles.filter(managed_by_crm=True)] == [set(ADMIN_ONLY)]
    assert CrmUserMapping.objects.get(user=owner).provision_snapshot["superuser"] is True


def test_claim_and_quote_sending_follow_the_object_rule_for_a_superuser(world):  # noqa: F811
    root = _provision([], role="admin", crm_user_id=9004, email="root4@demo.test")
    Deal.objects.filter(pk=world["deal"].pk).update(assigned_to=None)
    response = _api(root).post(f"/api/v1/crm/deals/{world['deal'].pk}/claim/")
    assert response.status_code == 403 and response.json()["detail"] == "ROLE_NOT_PERMITTED"
    assert response.json()["who_can"]
    assert Deal.objects.get(pk=world["deal"].pk).assigned_to_id is None
    # КП чужой заявки: суперпользователь без роли не отправляет (то же правило объекта)
    from types import SimpleNamespace

    from crm.services.quotes.access import can_send_quote_to_client

    quote = SimpleNamespace(seller_company_id=world["seller"].pk, prepared_by_id=None, deal=world["deal"])
    assert can_send_quote_to_client(root, quote) is False
    director = _staff(world["seller"], "dir-send@demo.test", ["quote.send", "quote.review"])
    assert can_send_quote_to_client(director, quote) is True


def test_a_service_account_does_not_hold_by_role(world):  # noqa: F811
    svc = _staff(world["seller"], "svc-holder@demo.test", ["deal.manage"])
    assert holds_by_role(svc, "deal.manage") is True
    CustomUser.objects.filter(pk=svc.pk).update(is_service=True)
    svc.refresh_from_db()
    assert holds_by_role(svc, "deal.manage") is False
