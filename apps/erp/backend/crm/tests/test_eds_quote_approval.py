"""EDS-03: одобрение КП директором — маршрут EDS (волна 12, runbook §2.4–§2.5, решение архитектора §4 п. 3).

* КП готово к одобрению (визы собраны или проверяющих нет) → ERP публикует `quote.ready_for_approval` в транзакции
  изменения: снимок КП, визы по зонам резолюции, порог маржи и срок из задания расчёта; откат — события нет.
* `eds.approval.decided` по КП: approve — ИСХ-номер EDS на КП и «Готово к отправке» (отправка разрешена); return —
  черновик с комментарием директора, повторная отправка — новая редакция и новое событие; reject — КП отклонено.
  Решение по устаревшей редакции не применяется (запись в журнал), повтор решения — без изменений.
* Своей цепочки одобрения директором в ERP нет: ни шага «Руководитель», ни права финального утверждения КП.
"""

from __future__ import annotations

import copy
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from django.db import transaction
from integration.models import CrmClientMapping, CrmUserMapping
from integration.services import eds_inbound
from integration.tests import bus_support

from accounts.constants import ALL_PERMISSIONS, Permission
from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from crm.models import ActivityLog, Deal, DealStage, Quote, QuoteStatus
from crm.models.approvals import StepParticipation, StepStatus
from crm.services import calc_tasks
from crm.services.approvals import act_on_step
from crm.services.quotes import QuoteLifecycleService as QLS
from master_data.models import Country

pytestmark = pytest.mark.django_db

EVENTS_DIR = Path(os.environ.get("RT_BUS_CONTRACTS_DIR", "/opt/rt/contracts/events"))


def _user(email, crm_user_id=None):
    user = CustomUser.objects.create_user(
        email=email, username=email, password="pw", is_active=True, first_name=email.split("@")[0].title()
    )
    if crm_user_id is not None:
        CrmUserMapping.objects.create(crm_user_id=crm_user_id, user=user)
    return user


def _member(company, user, roles):
    return CompanyMember.objects.create(
        user=user,
        company=company,
        role=WorkspaceRole.objects.get_or_create(code="MEMBER", defaults={"name": "MEMBER", "sort_order": 10})[0],
        company_roles=list(roles),
        is_primary=True,
        is_active=True,
        can_sell=False,
    )


@pytest.fixture
def world(db):
    Country.objects.get_or_create(code="UZ", defaults={"name": "Uzbekistan", "sort_order": 10})
    supplier_type = CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})[
        0
    ]
    client_type = CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client", "sort_order": 10})[0]
    seller = Company.objects.create(name="ООО РельсТех Демо", inn="7700000101")
    seller.types.add(supplier_type)
    build = CompanyRole.objects.create(
        company=seller,
        name="Расчёт КП",
        permissions=[
            Permission.QUOTE_BUILD.value,
            Permission.QUOTE_SEND.value,
            Permission.QUOTE_VISA_GOODS.value,
            Permission.QUOTE_VISA_SERVICES.value,
        ],
    )
    calc = _user("calc@railtech.test", crm_user_id=21)
    _member(seller, calc, [build])
    buyer = _user("buyer@client.test")
    client = Company.objects.create(name="ООО Пример Логистик", inn="6600000101")
    client.types.add(client_type)
    CrmClientMapping.objects.create(company=client, crm_client_id=42)
    deal = Deal.objects.create(
        title="Поставка стрелочных переводов",
        company=client,
        client=buyer,
        manager=calc,
        stage=DealStage.objects.get(code="CALCULATING"),
    )
    return {"seller": seller, "calc": calc, "deal": deal, "client": client}


def _quote(world):
    return Quote.objects.create(
        deal=world["deal"],
        version=1,
        status=QuoteStatus.objects.get(code="DRAFT"),
        prepared_by=world["calc"],
        seller_company=world["seller"],
        tax_country=Country.objects.get(code="UZ"),
        vat_rate=Decimal("12.00"),
        subtotal_excl_vat=Decimal("100.00"),
        vat_amount=Decimal("12.00"),
        total_incl_vat=Decimal("112.00"),
    )


def _resolution(deal, assignees=((11, "goods"), (12, "services"))):
    from datetime import date, datetime, timezone

    return calc_tasks.apply_resolution(
        deal,
        eds_letter_id=uuid.UUID("e2b7a5e9-37c3-5a33-948a-7a999c5e7ec9"),
        letter_number="ВХ-104/26",
        letter_subject="Запрос КП",
        text="Подготовить расчёт и КП",
        due=date(2026, 10, 29),
        min_margin_pct=Decimal("15"),
        decided_by_crm_user_id=3,
        decided_by_name="Рустам Директоров",
        decided_at=datetime(2026, 10, 26, 6, 30, tzinfo=timezone.utc),
        assignees=[calc_tasks.Assignment(c, z) for c, z in assignees],
    ).task


def _staff(world, email, crm_user_id, permissions=()):
    """Сотрудник своей компании с сопоставлением CRM; права роли — только перечисленные (для визы не нужны)."""
    # исполнитель зоны — держатель её права по роли (RESP-CALC): сотрудник получает права обеих зон
    zones = [Permission.QUOTE_VISA_GOODS.value, Permission.QUOTE_VISA_SERVICES.value]
    role = CompanyRole.objects.create(company=world["seller"], name=f"Роль {email}", permissions=[*permissions, *zones])
    user = _user(email, crm_user_id=crm_user_id)
    _member(world["seller"], user, [role])
    return user


def _status(quote):
    quote.refresh_from_db()
    return quote.status.code


def decided(quote, decision="approve", *, version=None, comment=None, outgoing="ИСХ-082/26") -> dict:
    data = copy.deepcopy(
        json.loads((EVENTS_DIR / "eds" / "examples" / "approval.decided.v1.json").read_text(encoding="utf-8"))["data"]
    )
    data["approval"]["object"].update(
        {
            "erp_quote_id": quote.pk,
            "quote_version": version or quote.version,
            "quote_number": quote.number,
            "erp_deal_id": quote.deal_id,
        }
    )
    route = {"approve": "approved", "return": "returned", "reject": "rejected"}[decision]
    data.update(
        {
            "decision": decision,
            "route_status": route,
            "comment": comment,
            "outgoing_number": outgoing if decision == "approve" else None,
        }
    )
    if decision != "approve":
        data.pop("channels", None)
    return data


# ── quote.ready_for_approval ────────────────────────────────────────────────────────────────────────


def test_author_as_the_only_assignee_sends_the_quote_to_the_director_in_eds(world):
    _resolution(world["deal"], assignees=((21, "goods"),))  # автор (calc, crm 21) — единственный исполнитель
    quote = _quote(world)

    _, err = QLS.submit_for_review(quote.id, world["calc"])

    assert err is None and _status(quote) == "PENDING_APPROVAL"
    assert quote.number and quote.eds_revision == 1
    assert not quote.approval_steps.exists(), "шага директора в ERP нет"
    event = bus_support.only("quote.ready_for_approval")
    bus_support.assert_matches_contract(event)
    assert event["source"] == "rt://erp" and event["subject"] == quote.number
    data = event["data"]
    assert data["erp_company_id"] == world["client"].pk and data["crm_client_id"] == 42
    assert data["deal"]["erp_deal_id"] == world["deal"].pk and data["deal"]["stage"] == "quoting"
    payload = data["payload"]
    assert payload["erp_quote_id"] == quote.pk and payload["number"] == quote.number and payload["version"] == 1
    assert payload["total"] == "112.00" and payload["currency"] == "UZS"
    assert payload["min_margin_pct"] == "15.00" and payload["due"] == "2026-10-29"
    assert payload["required_zones"] == ["goods"]
    assert [(v["zone"], v["by"]["crm_user_id"]) for v in payload["visas"]] == [("goods", 21)]
    assert payload["eds_letter_id"] == "e2b7a5e9-37c3-5a33-948a-7a999c5e7ec9"
    assert payload["client_name"] == "ООО Пример Логистик"
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.sent_to_director").count() == 1


def test_zone_without_an_erp_assignee_blocks_the_submit(world):
    """Исполнитель зоны не заведён в ERP — визировать некому: VISA_ASSIGNEE_NOT_IN_ERP (409), КП остаётся черновиком,
    в EDS ничего не уходит (иначе чек-лист был бы заведомо красным)."""
    from crm.tests.test_quote_approval_chain import _api

    _resolution(world["deal"])  # 11 и 12 в ERP не заведены
    quote = _quote(world)

    _, err = QLS.submit_for_review(quote.id, world["calc"])
    assert err == "VISA_ASSIGNEE_NOT_IN_ERP" and _status(quote) == "DRAFT"
    response = _api(world["calc"]).post(f"/api/v1/crm/quotes/{quote.id}/submit-for-review/")
    assert response.status_code == 409 and response.data["detail"] == "VISA_ASSIGNEE_NOT_IN_ERP"
    # WAY-OUT: отказ несёт причину и тех, кто может выдать право (имя и должность, без контактов)
    assert response.data["reason"] == "visa_assignee_not_in_erp" and isinstance(response.data["who_can"], list)
    assert bus_support.published("quote.ready_for_approval") == []


def test_assignee_outside_the_owner_company_blocks_the_submit(world):
    """Пользователь ERP есть, но без членства в компании-владельце КП — шага визы нет, зона не покрыта."""
    outsider = _user("outsider@railtech.test", crm_user_id=12)
    other = Company.objects.create(name="ООО Другая", inn="7700000202")
    _member(other, outsider, [])
    from crm.models import CalcTaskAssignee

    task = _resolution(world["deal"], assignees=())
    # строка исполнителя, оставшаяся с прежних данных (по новому правилу такого исполнителя не назначают)
    CalcTaskAssignee.objects.create(task=task, crm_user_id=12, zone="services", user=outsider)
    _, err = QLS.submit_for_review(_quote(world).id, world["calc"])
    assert err == "VISA_ASSIGNEE_NOT_IN_ERP"


def test_assignee_without_active_membership_cannot_visa(world):
    engineer = _staff(world, "engineer@railtech.test", 12)
    _resolution(world["deal"], assignees=((12, "services"),))
    quote = _quote(world)
    QLS.submit_for_review(quote.id, world["calc"])
    (step,) = quote.approval_steps.all()
    CompanyMember.objects.filter(user=engineer, company=world["seller"]).update(is_active=False)

    assert act_on_step(step.id, engineer, "APPROVE")[1] == "ROLE_NOT_PERMITTED"
    assert _status(quote) == "PENDING_APPROVAL"


def test_preview_does_not_write_the_assignee_binding(world):
    from crm.models import CalcTaskAssignee
    from crm.services.approvals import preview_approval_chain

    _resolution(world["deal"], assignees=((12, "services"),))  # инженер заведён в ERP позже резолюции
    engineer = _staff(world, "engineer@railtech.test", 12)
    data, err = preview_approval_chain(_quote(world).id, world["calc"])
    assert err is None and [s["user_id"] for s in data["steps"]] == [engineer.pk]
    assert CalcTaskAssignee.objects.get(crm_user_id=12).user_id is None, "превью только читает"


def test_gate_scenario_supply_builds_engineer_visas_and_the_snapshot_covers_required_zones(world):
    """Гейт C1: goods — снабженцу, services — инженеру; КП собирает снабженец, инженер визирует в ERP (без
    quote.review) → visas = [goods, services] покрывает required_zones (чек-лист EDS зелёный)."""
    _resolution(world["deal"])  # исполнители заведены в ERP позже резолюции — привязка по CrmUserMapping при отправке
    supply = _staff(world, "supply@railtech.test", 11, [Permission.QUOTE_BUILD.value])
    engineer = _staff(world, "engineer@railtech.test", 12)
    quote = _quote(world)
    quote.prepared_by = supply
    quote.save(update_fields=["prepared_by"])

    QLS.submit_for_review(quote.id, supply)
    assert bus_support.published("quote.ready_for_approval") == [], "виза инженера ещё не стоит"
    (step,) = quote.approval_steps.select_related("approver")
    assert step.approver.user_id == engineer.pk and step.participation == StepParticipation.APPROVER

    assert act_on_step(step.id, engineer, "APPROVE")[1] is None

    assert _status(quote) == "PENDING_APPROVAL", "после виз КП ждёт директора, а не «Готово к отправке»"
    event = bus_support.only("quote.ready_for_approval")
    bus_support.assert_matches_contract(event)
    payload = event["data"]["payload"]
    visas = {(v["zone"], v["by"]["crm_user_id"]) for v in payload["visas"]}
    assert visas == {("goods", 11), ("services", 12)}
    assert {zone for zone, _ in visas} >= set(payload["required_zones"]) == {"goods", "services"}


def test_director_gets_no_visa_step_and_cannot_visa(world):
    from accounts.services.roles import ensure_default_company_roles

    director = _user("director@railtech.test", crm_user_id=3)
    _member(world["seller"], director, [ensure_default_company_roles(world["seller"])["HEAD"]])
    engineer = _staff(world, "engineer@railtech.test", 12)
    _resolution(world["deal"], assignees=((12, "services"),))
    quote = _quote(world)

    QLS.submit_for_review(quote.id, world["calc"])

    (step,) = quote.approval_steps.all()
    assert step.approver.user_id == engineer.pk, "директор (quote.review) визы в ERP не получает"
    assert act_on_step(step.id, director, "APPROVE")[1] == "ROLE_NOT_PERMITTED"


def test_company_without_crm_client_still_reaches_eds(world):
    CrmClientMapping.objects.filter(company=world["client"]).delete()
    quote = _quote(world)
    QLS.submit_for_review(quote.id, world["calc"])
    event = bus_support.only("quote.ready_for_approval")
    bus_support.assert_matches_contract(event)
    assert event["data"]["crm_client_id"] is None
    assert event["data"]["payload"]["min_margin_pct"] is None and event["data"]["payload"]["required_zones"] == []


def test_rollback_publishes_nothing(world):
    quote = _quote(world)
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            _, err = QLS.submit_for_review(quote.id, world["calc"])
            assert err is None
            raise RuntimeError("сбой после отправки на согласование")
    assert bus_support.published("quote.ready_for_approval") == []
    assert _status(quote) == "DRAFT" and quote.eds_revision == 0


def test_calculator_draft_without_client_is_not_sent_to_the_director(world):
    deal = Deal.objects.create(title="Калькулятор", company=None, stage=DealStage.objects.get(code="DRAFT"))
    quote = _quote(world)
    quote.deal = deal
    quote.save(update_fields=["deal"])
    _, err = QLS.submit_for_review(quote.id, world["calc"])
    assert err == "QUOTE_CLIENT_REQUIRED" and _status(quote) == "DRAFT"


# ── eds.approval.decided ──────────────────────────────────────────────────────────────────────────────


def _submitted(world):
    quote = _quote(world)
    QLS.submit_for_review(quote.id, world["calc"])
    quote.refresh_from_db()
    return quote


def test_approve_stores_the_outgoing_number_and_unlocks_sending(world):
    quote = _submitted(world)
    director = _user("director@railtech.test", crm_user_id=3)

    outcome = eds_inbound.apply_approval_decided(decided(quote, "approve"))

    assert outcome.applied
    quote.refresh_from_db()
    assert quote.status.code == "READY_TO_SEND"
    assert quote.outgoing_number == "ИСХ-082/26" and quote.send_channels == ["telegram", "cabinet"]
    assert quote.director_decision == "approve" and quote.director_decided_at is not None
    entry = ActivityLog.objects.get(entity_id=quote.pk, event_code="quote.director_approved")
    assert entry.user_id == director.pk and entry.event_params["outgoing_number"] == "ИСХ-082/26"

    sent = QLS.send_to_client(quote.id, world["calc"])
    assert sent.status.code == "SENT" and sent.number == quote.number, "отправка клиенту разблокирована"


def test_sending_is_blocked_until_the_director_approves(world):
    quote = _submitted(world)
    with pytest.raises(ValueError):
        QLS.send_to_client(quote.id, world["calc"])


def test_repeated_approval_changes_nothing(world):
    quote = _submitted(world)
    eds_inbound.apply_approval_decided(decided(quote, "approve"))
    again = eds_inbound.apply_approval_decided(decided(quote, "approve", outgoing="ИСХ-999/26"))
    quote.refresh_from_db()
    assert again.reason == "duplicate" and quote.outgoing_number == "ИСХ-082/26"
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.director_approved").count() == 1


def test_return_sends_the_quote_back_to_draft_with_the_comment_and_resubmit_is_a_new_version(world):
    from notifications.models import Notification

    quote = _submitted(world)
    outcome = eds_inbound.apply_approval_decided(decided(quote, "return", comment="Пересчитать логистику"))

    assert outcome.applied
    quote.refresh_from_db()
    assert quote.status.code == "DRAFT" and quote.director_comment == "Пересчитать логистику"
    assert quote.director_decision == "return" and not quote.outgoing_number
    note = Notification.objects.get(user=world["calc"], event_code="quote.approval_returned")
    assert note.event_params["comment"] == "Пересчитать логистику"

    _, err = QLS.submit_for_review(quote.id, world["calc"])
    assert err is None
    events = bus_support.published("quote.ready_for_approval")
    assert [e["data"]["payload"]["version"] for e in events] == [1, 2]
    assert events[0]["data"]["payload"]["number"] == events[1]["data"]["payload"]["number"]
    quote.refresh_from_db()
    assert quote.director_decision == "" and quote.director_comment == ""


def test_decision_on_a_stale_version_is_ignored_and_journaled(world):
    quote = _submitted(world)
    eds_inbound.apply_approval_decided(decided(quote, "return", comment="Доработать"))
    QLS.submit_for_review(quote.id, world["calc"])
    quote.refresh_from_db()
    assert quote.eds_revision == 2

    outcome = eds_inbound.apply_approval_decided(decided(quote, "approve", version=1))

    assert not outcome.applied and outcome.reason == "stale"
    assert _status(quote) == "PENDING_APPROVAL" and quote.outgoing_number == ""
    entry = ActivityLog.objects.get(entity_id=quote.pk, event_code="quote.director_decision_stale")
    assert entry.event_params["version"] == 1 and entry.event_params["current_revision"] == 2


def test_author_cannot_recall_a_quote_handed_to_the_director(world):
    from crm.services.approvals import recall_quote

    quote = _submitted(world)
    _, err = recall_quote(quote.id, world["calc"])
    assert err == "QUOTE_AWAITING_DIRECTOR" and _status(quote) == "PENDING_APPROVAL"


def test_decision_on_a_quote_not_awaiting_approval_is_not_applied(world):
    quote = _submitted(world)
    Quote.objects.filter(pk=quote.pk).update(status=QuoteStatus.objects.get(code="DRAFT"))
    outcome = eds_inbound.apply_approval_decided(decided(quote, "approve"))
    assert outcome.reason == "ignored" and _status(quote) == "DRAFT"
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.director_decision_ignored").exists()


def test_reject_marks_the_quote_rejected_by_the_director(world):
    quote = _submitted(world)
    outcome = eds_inbound.apply_approval_decided(decided(quote, "reject", comment="Маржа ниже порога"))
    assert outcome.applied
    quote.refresh_from_db()
    assert quote.status.code == "REJECTED" and quote.director_comment == "Маржа ниже порога"
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.director_rejected").exists()


def test_open_route_and_non_quote_objects_are_not_applied(world):
    quote = _submitted(world)
    data = decided(quote, "approve")
    data["route_status"] = "open"
    assert eds_inbound.apply_approval_decided(data).reason == "route_open"

    memo = decided(quote, "approve")
    memo["approval"]["template"] = "memo"
    memo["approval"]["object"] = {
        "kind": "memo",
        "eds_document_id": str(uuid.uuid4()),
        "number": "СЗ-2026/001",
    }
    assert eds_inbound.apply_approval_decided(memo).reason == "not_a_quote"
    assert _status(quote) == "PENDING_APPROVAL"


def test_unknown_quote_is_skipped(world):
    quote = _submitted(world)
    data = decided(quote, "approve")
    data["approval"]["object"]["erp_quote_id"] = 999999
    assert eds_inbound.apply_approval_decided(data).reason == "unknown_quote"


# ── прежней цепочки одобрения директором нет ─────────────────────────────────────────────────────────


def test_there_is_no_director_step_and_no_final_approval_permission():
    assert "HEAD" not in StepParticipation.values
    assert not any(code.startswith("quote.approve") for code in ALL_PERMISSIONS)
    assert {name for name in Permission.names if name.startswith("QUOTE_")} == {
        "QUOTE_BUILD",
        "QUOTE_EDIT_PRICING",
        "QUOTE_VIEW_COST_MARGIN",
        "QUOTE_SEND",
        "QUOTE_REVIEW",
        # D2-1: визы строки расчёта по типу позиции (ADR-0012 п. 6) — не одобрение КП.
        "QUOTE_VISA_GOODS",
        "QUOTE_VISA_SERVICES",
    }
    assert StepStatus.PENDING  # шаги виз остаются


# ── C1-G-4, C1-G-5 (решения архитектора 2026-10-26): кто отправляет одобренное КП; решение директора в API КП ──────────


def _api(user):
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _approved_by_supply(world):
    """КП снабженца (автор, права расчёта без `quote.send` — как у шаблона «Снабженец» каталога), одобренное в EDS."""
    supply = _staff(
        world,
        "supply@railtech.test",
        11,
        [Permission.QUOTE_BUILD.value, Permission.QUOTE_EDIT_PRICING.value, Permission.QUOTE_VIEW_COST_MARGIN.value],
    )
    quote = _quote(world)
    quote.prepared_by = supply
    quote.save(update_fields=["prepared_by"])
    QLS.submit_for_review(quote.id, supply)
    quote.refresh_from_db()
    assert eds_inbound.apply_approval_decided(decided(quote, "approve")).applied
    return quote, supply


def test_manager_with_quote_send_sends_the_approved_quote_and_the_author_without_it_gets_403(world):
    """Менеджер заявки — `quote.send` из раздела `crm.clients` full каталога (C1-G-4) и владелец сделки (B-008);
    снабженец-автор без `quote.send` и менеджер чужой заявки — 403."""
    quote, supply = _approved_by_supply(world)
    manager = _staff(world, "manager@railtech.test", 5, [Permission.DEAL_MANAGE.value, Permission.QUOTE_SEND.value])
    other = _staff(world, "other-manager@railtech.test", 6, [Permission.DEAL_MANAGE.value, Permission.QUOTE_SEND.value])
    world["deal"].manager = manager
    world["deal"].save(update_fields=["manager"])

    denied = _api(supply).post(f"/api/v1/crm/quotes/{quote.pk}/send-to-client/", {}, format="json")
    assert denied.status_code == 403, denied.content
    foreign = _api(other).post(f"/api/v1/crm/quotes/{quote.pk}/send-to-client/", {}, format="json")
    assert foreign.status_code == 403 and foreign.json()["detail"] == "ROLE_NOT_PERMITTED", foreign.content
    # отзыв публичной ссылки — та же объектная проверка (B-008)
    revoke = _api(other).post(f"/api/v1/crm/quotes/{quote.pk}/revoke-public-link/", {}, format="json")
    assert revoke.status_code == 403, revoke.content
    assert _status(quote) == "READY_TO_SEND"

    sent = _api(manager).post(f"/api/v1/crm/quotes/{quote.pk}/send-to-client/", {}, format="json")
    assert sent.status_code == 200, sent.content
    assert sent.json()["status_code"] == "SENT" and sent.json()["outgoing_number"] == "ИСХ-082/26"
    assert _status(quote) == "SENT"


def test_quote_api_shows_the_outgoing_number_and_the_directors_return_comment(world):
    """C1-G-5: ИСХ-номер, решение и комментарий директора, каналы — в API КП ERP (только чтение)."""
    quote = _submitted(world)
    eds_inbound.apply_approval_decided(decided(quote, "return", comment="Поднять маржу до 18 %"))
    staff = _api(world["calc"])

    returned = staff.get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert returned["status_code"] == "DRAFT"
    assert (returned["director_decision"], returned["director_comment"]) == ("return", "Поднять маржу до 18 %")
    assert returned["outgoing_number"] == "" and returned["send_channels"] == []

    QLS.submit_for_review(quote.id, world["calc"])
    quote.refresh_from_db()
    eds_inbound.apply_approval_decided(decided(quote, "approve"))
    approved = staff.get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert (approved["outgoing_number"], approved["director_decision"]) == ("ИСХ-082/26", "approve")
    assert approved["send_channels"] == ["telegram", "cabinet"]

    # поля только для чтения: пишет их обработчик `eds.approval.decided`, не PATCH КП
    staff.patch(f"/api/v1/crm/quotes/{quote.pk}/", {"outgoing_number": "ИСХ-999/26"}, format="json")
    quote.refresh_from_db()
    assert quote.outgoing_number == "ИСХ-082/26"


def test_approved_late_mark_reaches_the_quote_journal(world):
    """C1-G-1: директор одобрил КП, готовое позже срока резолюции, — отметка в журнале КП ERP."""
    quote = _submitted(world)
    data = decided(quote, "approve")
    data["approved_late"] = True
    assert eds_inbound.apply_approval_decided(data).applied
    entry = ActivityLog.objects.get(entity_id=quote.pk, event_code="quote.director_approved")
    assert entry.event_params["approved_late"] is True and "с опозданием" in entry.action


def test_buyer_sees_the_outgoing_number_but_not_the_directors_decision(world):
    """C1-G-5, инвариант 5: решение, комментарий и каналы директора — внутренняя кухня продавца; покупатель (пользователь
    компании-клиента) своего КП их не получает, ИСХ-номер (он печатается на КП) — получает."""
    quote = _submitted(world)
    eds_inbound.apply_approval_decided(decided(quote, "approve", comment="Согласовано с опозданием"))
    _member(world["client"], world["deal"].client, [])

    response = _api(world["deal"].client).get(f"/api/v1/crm/quotes/{quote.pk}/")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["outgoing_number"] == "ИСХ-082/26"
    assert not {"director_decision", "director_comment", "send_channels"} & set(body)

    staff = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert staff["director_comment"] == "Согласовано с опозданием" and staff["send_channels"] == ["telegram", "cabinet"]


# ── ERP-11 (решение архитектора 2026-10-28, W16-D1-2): автоотправка по каналам директора ─────────────────────────────


def _invite_mail(email, status):
    from core.models import EmailLog

    return EmailLog.objects.create(
        template="portal_invitation",
        subject="Приглашение",
        from_email="noreply@example.test",
        to_emails=[email],
        status=status,
    )


def _contact(world, *, telegram=None, email="", invited=False, invite_mail=None, logged_in=False, company=None):
    """Контакт сделки клиента (офлайн, без входа в ERP): Telegram, e-mail и кабинет — по аргументам.

    Кабинет доступен по факту: `logged_in` (был вход) или `invite_mail="SENT"` (письмо-приглашение доставлено).
    `invite_mail` — письмо-приглашение этому контакту: ставит и `invited_at` (письмо создаётся до отметки).
    `invited` без письма — только `invited_at`, приглашение в очереди, доставкой не считается."""
    from django.utils import timezone
    from parties.models import Contact

    if invite_mail:
        _invite_mail(email, invite_mail)
    contact = Contact.objects.create(
        company=company or world["client"],
        name="Бахтиёр Каримов",
        email=email,
        telegram_user_id=telegram,
        is_primary=True,
        invited_at=timezone.now() if (invited or invite_mail) else None,
        last_login_at=timezone.now() if logged_in else None,
    )
    if company is None:
        world["deal"].contact, world["deal"].client = contact, None
        world["deal"].save(update_fields=["contact", "client"])
    return contact


def _approve_with(world, channels):
    quote = _submitted(world)
    data = decided(quote, "approve")
    data["channels"] = channels
    assert eds_inbound.apply_approval_decided(data).applied
    quote.refresh_from_db()
    return quote, data


def test_approval_with_available_channels_sends_the_quote_to_the_client(world):
    """Директор выбрал Telegram, кабинет и почту — все доступны: КП «Отправлено», `quote.sent` несёт каналы."""
    _contact(world, telegram=700100, email="client@example.test", invite_mail="SENT")

    quote, _ = _approve_with(world, ["telegram", "cabinet", "email"])

    assert quote.status.code == "SENT" and quote.frozen_at is not None
    assert quote.send_report["sent_via"] == ["telegram", "cabinet", "email"] and quote.send_report["skipped"] == []
    sent = bus_support.only("quote.sent")
    bus_support.assert_matches_contract(sent)
    assert sent["data"]["payload"]["channels"] == ["telegram", "cabinet", "email"]
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.auto_sent").exists()
    # СЦ-7: the bell names channels in words, not codes
    from core.models import Notification
    from notifications.tests.human_text import assert_human_text

    message = Notification.objects.get(event_code="quote.director_approved", user_id=quote.prepared_by_id).message
    assert_human_text(message)
    assert "в Telegram, в Кабинет, на почту" in message


def test_unavailable_channel_is_skipped_with_a_reason_and_the_approval_stands(world):
    """Почта выбрана, но e-mail у контакта нет: КП уходит в Telegram, почта — в итоге с причиной, письма нет."""
    _contact(world, telegram=700101, email="")

    quote, _ = _approve_with(world, ["telegram", "email"])

    assert quote.status.code == "SENT" and quote.director_decision == "approve"
    assert quote.send_report["sent_via"] == ["telegram"]
    assert quote.send_report["skipped"] == [{"channel": "email", "reason": "CONTACT_EMAIL_REQUIRED"}]
    assert bus_support.only("quote.sent")["data"]["payload"]["channels"] == ["telegram"]


def test_no_available_channel_leaves_the_quote_ready_for_the_manager(world):
    """Ни один выбранный канал не доступен: одобрение в силе, КП «Готово к отправке», причины — в итоге и журнале."""
    _contact(world, telegram=None, email="")

    quote, _ = _approve_with(world, ["telegram", "cabinet"])

    assert quote.status.code == "READY_TO_SEND" and quote.outgoing_number == "ИСХ-082/26"
    assert quote.send_report["sent_via"] == []
    assert quote.send_report["skipped"] == [
        {"channel": "telegram", "reason": "CONTACT_TELEGRAM_REQUIRED"},
        {"channel": "cabinet", "reason": "CABINET_NOT_INVITED"},
    ]
    assert bus_support.published("quote.sent") == []
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.auto_send_skipped").exists()


def test_cabinet_is_not_a_channel_when_the_invitation_mail_failed(world):
    """Приглашение поставлено в очередь (`invited_at`), но письмо не ушло (FAILED): кабинет недоступен — КП «Готово к
    отправке», `quote.sent` нет, менеджеру — уведомление с причиной."""
    from notifications.models import Notification

    _contact(world, telegram=None, email="client@example.test", invited=True, invite_mail="FAILED")

    quote, _ = _approve_with(world, ["cabinet"])

    assert quote.status.code == "READY_TO_SEND"
    assert quote.send_report["skipped"] == [{"channel": "cabinet", "reason": "CABINET_NOT_INVITED"}]
    assert bus_support.published("quote.sent") == []
    note = Notification.objects.get(user=world["calc"], event_code="quote.auto_send_failed")
    assert note.event_params["channels"] == "cabinet"


def test_cabinet_is_not_a_channel_while_the_invitation_is_only_queued(world):
    _contact(world, email="client@example.test", invited=True, invite_mail="QUEUED")

    quote, _ = _approve_with(world, ["cabinet"])

    assert quote.status.code == "READY_TO_SEND" and bus_support.published("quote.sent") == []


def test_cabinet_is_a_channel_when_the_invitation_mail_was_sent(world):
    _contact(world, email="client@example.test", invite_mail="SENT")

    quote, _ = _approve_with(world, ["cabinet"])

    assert quote.status.code == "SENT" and quote.send_report["sent_via"] == ["cabinet"]
    assert bus_support.only("quote.sent")["data"]["payload"]["channels"] == ["cabinet"]


def test_another_contacts_invitation_to_the_same_address_does_not_open_the_cabinet(world):
    """Тот же адрес у контакта другой компании: приглашён тот, а не контакт нашего клиента — канал закрыт, `quote.sent`
    нет (ссылка приглашения выпущена тому контакту, войти по ней в кабинет этого клиента нельзя)."""
    from parties.models import Company

    other = Company.objects.create(name="Другая компания")
    _contact(world, email="shared@example.test", invite_mail="SENT", company=other)
    _contact(world, email="shared@example.test")

    quote, _ = _approve_with(world, ["cabinet"])

    assert quote.status.code == "READY_TO_SEND"
    assert quote.send_report["skipped"] == [{"channel": "cabinet", "reason": "CABINET_NOT_INVITED"}]
    assert bus_support.published("quote.sent") == []


def test_cabinet_is_a_channel_when_the_client_has_logged_in(world):
    """Вход в кабинет — факт сам по себе, письмо не нужно (даже если последнее приглашение не ушло)."""
    _contact(world, email="client@example.test", invite_mail="FAILED", logged_in=True)

    quote, _ = _approve_with(world, ["cabinet"])

    assert quote.status.code == "SENT" and quote.send_report["sent_via"] == ["cabinet"]


def test_the_latest_invitation_mail_decides(world):
    """Раньше письмо ушло, но повторное приглашение не доставлено — по последнему канал недоступен."""
    from django.utils import timezone

    contact = _contact(world, email="client@example.test", invite_mail="SENT")
    _invite_mail("client@example.test", "FAILED")
    contact.invited_at = timezone.now()  # повторное приглашение: письмо создано до отметки, но не доставлено
    contact.save(update_fields=["invited_at"])

    quote, _ = _approve_with(world, ["cabinet"])

    assert quote.status.code == "READY_TO_SEND"


def test_telegram_needs_a_client_known_to_crm(world):
    """Telegram доставляет бот CRM: клиент без сопоставления с CRM — канал недоступен."""
    _contact(world, telegram=700102, email="")
    CrmClientMapping.objects.filter(company=world["client"]).delete()

    quote, _ = _approve_with(world, ["telegram"])

    assert quote.status.code == "READY_TO_SEND"
    assert quote.send_report["skipped"] == [{"channel": "telegram", "reason": "CLIENT_NOT_IN_CRM"}]


def test_repeated_delivery_of_the_decision_does_not_send_twice(world):
    _contact(world, telegram=700103, email="", logged_in=True)
    quote, data = _approve_with(world, ["telegram", "cabinet"])
    assert quote.status.code == "SENT"

    again = eds_inbound.apply_approval_decided(data)

    assert not again.applied
    assert len(bus_support.published("quote.sent")) == 1
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.auto_sent").count() == 1


def test_a_send_gate_stops_the_auto_send_without_undoing_the_approval(world, monkeypatch):
    """Гейт отправки (здесь — убыточное КП) останавливает автоотправку: одобрение в силе, код — в итоге."""
    from crm.services.quotes import lifecycle

    _contact(world, telegram=700104, email="", logged_in=True)
    quote = _submitted(world)
    monkeypatch.setattr(
        lifecycle,
        "compute_quote_economics",
        lambda quote: {"fx_missing": False, "below_cost": True, "below_floor": False},
    )
    data = decided(quote, "approve")
    data["channels"] = ["cabinet"]
    assert eds_inbound.apply_approval_decided(data).applied
    quote.refresh_from_db()

    assert quote.status.code == "READY_TO_SEND" and quote.director_decision == "approve"
    assert quote.send_report["sent_via"] == [] and quote.send_report["error"] == "QUOTE_BELOW_COST"
    assert bus_support.published("quote.sent") == []


def test_approval_without_channels_does_not_auto_send(world):
    _contact(world, telegram=700105, email="client2@example.test")

    quote, _ = _approve_with(world, [])

    assert quote.status.code == "READY_TO_SEND" and quote.send_report == {}


def test_any_send_failure_keeps_the_approval_and_tells_the_request_manager(world, monkeypatch):
    """Любое исключение внутри отправки откатывает только точку сохранения: решение применено, КП «Готово к
    отправке», в итоге `SEND_FAILED` с причиной, менеджеру заявки — уведомление «отправьте вручную»."""
    from crm.services.quotes import QuoteLifecycleService
    from notifications.models import Notification

    _contact(world, telegram=700106, email="", logged_in=True)
    quote = _submitted(world)

    def broken(*args, **kwargs):
        raise RuntimeError("smtp is on fire")

    monkeypatch.setattr(QuoteLifecycleService, "send_to_client", staticmethod(broken))
    data = decided(quote, "approve")
    data["channels"] = ["cabinet"]

    assert eds_inbound.apply_approval_decided(data).applied
    quote.refresh_from_db()
    assert quote.status.code == "READY_TO_SEND" and quote.director_decision == "approve"
    assert quote.outgoing_number == "ИСХ-082/26"
    assert quote.send_report["error"] == "SEND_FAILED" and "smtp is on fire" in quote.send_report["error_detail"]
    note = Notification.objects.get(user=world["calc"], event_code="quote.auto_send_failed")
    assert note.message.startswith("Кабинет — сбой отправки") and "карточке КП" in note.message
    assert note.event_params["channels"] == "cabinet" and note.event_params["error"] == "SEND_FAILED"


def test_unavailable_channels_are_reported_to_the_request_manager(world):
    from notifications.models import Notification

    _contact(world, telegram=700107, email="")

    quote, _ = _approve_with(world, ["telegram", "email"])

    assert quote.status.code == "SENT"
    note = Notification.objects.get(user=world["calc"], event_code="quote.auto_send_failed")
    assert note.event_params["channels"] == "email"
    # D17G-2: причина словами и куда идти, а не «отправьте вручную» с кодом канала
    assert note.title == f"{quote.number}: не отправлено — Почта"
    assert note.message == "Почта — у контакта клиента нет e-mail. Отправка и «Передано клиенту» — в карточке КП."
    assert note.event_params["reasons"] == {"email": "CONTACT_EMAIL_REQUIRED"}


# ── D17G-2 (гейт D1-7): доступность каналов заранее и «Отправить» по каналу из карточки КП ─────────────────────────


def test_quote_api_gives_channel_availability_by_the_clients_real_contact(world):
    """Панель одобрения берёт доступность из ERP: контакт сделки с Telegram, без e-mail и без кабинета."""
    contact = _contact(world, telegram=700200, email="")
    quote = _submitted(world)

    from crm.services.request_executor import signature_request

    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()

    assert body["channel_availability"] == {
        "contact_name": "Бахтиёр Каримов",
        "company_id": world["client"].pk,
        "contact_id": contact.pk,
        "contact_archived": False,
        # OUTBOX: те же строки окна «Отправка», что у счёта и договора
        "from_name": body["channel_availability"]["from_name"],
        # SIG-3: кто подпишет письмо — тот же, кого ERP назовёт CRM при отправке
        "signature_executor_id": signature_request(world["deal"])["executor_id"],
        "language": "ru",
        "contact_email": "",
        "reply_to": body["channel_availability"]["reply_to"],
        "reply_to_company_mailbox": True,
        "channels": [
            {"channel": "telegram", "available": True, "reason": None},
            {"channel": "cabinet", "available": False, "reason": "CABINET_NOT_INVITED"},
            {"channel": "email", "available": False, "reason": "CONTACT_EMAIL_REQUIRED"},
        ],
    }
    assert body["can_send"] is True  # менеджер заявки с `quote.send`
    # в списках — без расчёта на строку
    listed = _api(world["calc"]).get("/api/v1/crm/quotes/", {"deal": world["deal"].pk}).json()
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert all(row["channel_availability"] is None for row in rows)


def test_buyer_gets_no_channel_availability(world):
    _contact(world, telegram=700201, email="client@example.test")
    quote = _submitted(world)
    buyer = _user("buyer2@client.test")
    _member(world["client"], buyer, [])
    world["deal"].client = buyer
    world["deal"].save(update_fields=["client"])

    body = _api(buyer).get(f"/api/v1/crm/quotes/{quote.pk}/").json()

    assert not {"channel_availability", "can_send"} & set(body)


def _deliver(user, quote, channel):
    return _api(user).post(f"/api/v1/crm/quotes/{quote.pk}/deliver/", {"channel": channel}, format="json")


def test_manager_sends_a_ready_quote_by_the_channel_that_now_works(world, django_capture_on_commit_callbacks):
    """Директор одобрил без доступных каналов → КП «Готово к отправке»; контакт подключил Telegram — менеджер
    отправляет по Telegram: КП «Отправлено», `quote.sent` только с Telegram, итог и журнал."""
    contact = _contact(world, telegram=None, email="")
    quote, _ = _approve_with(world, ["telegram"])
    assert quote.status.code == "READY_TO_SEND"
    contact.telegram_user_id = 700202
    contact.save(update_fields=["telegram_user_id"])

    with django_capture_on_commit_callbacks(execute=True):
        response = _deliver(world["calc"], quote, "telegram")

    assert response.status_code == 200, response.content
    quote.refresh_from_db()
    assert quote.status.code == "SENT"
    assert quote.send_report["sent_via"] == ["telegram"] and quote.send_report["skipped"] == []
    assert quote.send_report["error"] is None
    assert bus_support.only("quote.sent")["data"]["payload"]["channels"] == ["telegram"]
    assert ActivityLog.objects.filter(entity_id=quote.pk, event_code="quote.delivered").count() == 1


def test_sent_quote_is_emailed_again_once_the_contact_has_an_email(
    world, django_capture_on_commit_callbacks, monkeypatch
):
    """КП ушло в Telegram, почта пропущена (нет e-mail). Менеджер дописал e-mail и отправляет по почте: письмо ставится
    заново, второго `quote.sent` нет, пропуск почты снят, отметки прошлого итога письма сброшены."""
    from crm import tasks

    queued = []
    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda quote_id: queued.append(quote_id))
    contact = _contact(world, telegram=700203, email="")
    quote, _ = _approve_with(world, ["telegram", "email"])
    assert quote.send_report["skipped"] == [{"channel": "email", "reason": "CONTACT_EMAIL_REQUIRED"}]
    quote.send_report["email_failed_at"] = "2026-11-01T10:00:00Z"
    quote.save(update_fields=["send_report"])
    contact.email = "client@example.test"
    contact.save(update_fields=["email"])

    with django_capture_on_commit_callbacks(execute=True):
        response = _deliver(world["calc"], quote, "email")

    assert response.status_code == 200, response.content
    quote.refresh_from_db()
    assert queued == [quote.pk]
    assert quote.send_report["sent_via"] == ["telegram", "email"] and quote.send_report["skipped"] == []
    assert "email_failed_at" not in quote.send_report
    assert len(bus_support.published("quote.sent")) == 1


def test_telegram_is_sent_again_with_a_new_quote_sent_event(world):
    _contact(world, telegram=700204, email="")
    quote, _ = _approve_with(world, ["telegram"])

    response = _deliver(world["calc"], quote, "telegram")

    assert response.status_code == 200, response.content
    sent = bus_support.published("quote.sent")
    assert len(sent) == 2 and sent[-1]["data"]["payload"]["channels"] == ["telegram"]


def test_repeated_deliver_with_the_same_idempotency_key_sends_once(world):
    """Повторное нажатие в том же окне: повтор с тем же ключом не даёт второго `quote.sent` и возвращает первый ответ."""
    _contact(world, telegram=700210, email="")
    quote, _ = _approve_with(world, ["telegram"])
    assert len(bus_support.published("quote.sent")) == 1
    url = f"/api/v1/crm/quotes/{quote.pk}/deliver/"
    client = _api(world["calc"])
    same = {"HTTP_IDEMPOTENCY_KEY": "send-attempt-0001"}

    first = client.post(url, {"channel": "telegram"}, format="json", **same)
    again = client.post(url, {"channel": "telegram"}, format="json", **same)

    assert first.status_code == again.status_code == 200
    assert again.headers["Idempotent-Replay"] == "true"
    assert len(bus_support.published("quote.sent")) == 2, "после одобрения — одно повторное, не два"
    other = client.post(url, {"channel": "telegram"}, format="json", HTTP_IDEMPOTENCY_KEY="send-attempt-0002")
    assert other.status_code == 200 and len(bus_support.published("quote.sent")) == 3


def test_window_names_the_one_who_gets_the_email(world):
    """Сделка из Кабинета: зарегистрированный покупатель с e-mail и нет контакта сделки. Окно называет того, кому уйдёт
    письмо (`resolve_quote_recipient`), а не основной контакт компании."""
    from crm.services.quotes import resolve_quote_recipient

    _contact(world, telegram=None, email="other@example.test", company=world["client"])
    assert world["deal"].contact is None and world["deal"].client is not None
    quote = _submitted(world)

    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()

    email, name = resolve_quote_recipient(quote)
    assert email == "buyer@client.test"
    assert body["channel_availability"]["contact_name"] == name != "Бахтиёр Каримов"
    assert {c["channel"]: c["available"] for c in body["channel_availability"]["channels"]}["email"] is True


def test_no_substitute_recipient_two_contacts_without_primary(world):
    """Без подстановок: у сделки нет контакта и покупателя, у компании два контакта без «главного» — получателя нет
    (не «первый по алфавиту»): имя пустое, каналы недоступны, отправка отказана с кодом."""
    from parties.models import Contact

    for number, name in enumerate(("Аброр Алиев", "Бахтиёр Каримов")):
        Contact.objects.create(
            company=world["client"],
            name=name,
            email=f"x{number}@example.test",
            telegram_user_id=700300 + number,
            is_primary=False,
        )
    world["deal"].contact = world["deal"].client = None
    world["deal"].save(update_fields=["contact", "client"])
    quote, _ = _approve_with(world, ["telegram", "email"])
    assert quote.status.code == "READY_TO_SEND"

    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()

    assert body["channel_availability"]["contact_name"] is None
    assert body["channel_availability"]["contact_id"] is None
    by = {c["channel"]: c for c in body["channel_availability"]["channels"]}
    assert by["email"]["reason"] == "CONTACT_EMAIL_REQUIRED"
    assert by["telegram"]["reason"] == "CONTACT_TELEGRAM_REQUIRED"
    for channel, code in (("email", "CONTACT_EMAIL_REQUIRED"), ("telegram", "CONTACT_TELEGRAM_REQUIRED")):
        refused = _deliver(world["calc"], quote, channel)
        assert refused.status_code == 400 and refused.json()["detail"] == code


def _two_contacts(world, *, primary_email):
    from parties.models import Contact

    Contact.objects.create(company=world["client"], name="Аброр Алиев", email="other@example.test", is_primary=False)
    Contact.objects.create(company=world["client"], name="Бахтиёр Каримов", email=primary_email, is_primary=True)
    world["deal"].contact = world["deal"].client = None
    world["deal"].save(update_fields=["contact", "client"])


def test_recipient_is_the_primary_contact_with_email_when_deal_has_none(world):
    """Одно правило для всех каналов: контакта и покупателя сделки нет — почта уходит главному контакту компании."""
    from crm.services.quotes import resolve_quote_recipient

    _two_contacts(world, primary_email="primary@example.test")
    quote = _submitted(world)

    assert resolve_quote_recipient(quote) == ("primary@example.test", "Бахтиёр Каримов")
    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert body["channel_availability"]["contact_name"] == "Бахтиёр Каримов"


def test_buyer_wins_over_deal_contact_for_mail(world):
    """Прежний порядок не меняется: есть и покупатель, и контакт сделки с e-mail — письмо покупателю."""
    from crm.services.quotes import resolve_quote_recipient

    contact = _contact(world, telegram=700401, email="contact@client.test", company=world["client"])
    world["deal"].contact = contact
    world["deal"].save(update_fields=["contact"])
    assert world["deal"].client is not None
    quote = _submitted(world)

    email, _name = resolve_quote_recipient(quote)
    assert email == world["deal"].client.email != "contact@client.test"


def test_two_primary_contacts_leave_no_recipient_instead_of_the_first_one(world):
    """Страховка: «главный» один. Если по какой-то причине их двое, КП не уходит «первому по номеру» — получателя нет."""
    from crm.services.quotes import resolve_quote_recipient
    from crm.services.quotes._shared import resolve_quote_contact

    _two_contacts(world, primary_email="primary@example.test")
    from parties.models import Contact

    Contact.objects.filter(company=world["client"], name="Аброр Алиев").update(is_primary=True)
    quote = _submitted(world)

    assert resolve_quote_contact(quote) is None
    assert resolve_quote_recipient(quote) is None
    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert body["channel_availability"]["contact_name"] is None


def test_primary_contact_without_email_leaves_no_recipient(world):
    """Главный без e-mail — получателя нет: не берём другого контакта вместо него."""
    from crm.services.quotes import resolve_quote_recipient

    _two_contacts(world, primary_email="")
    quote = _submitted(world)

    assert resolve_quote_recipient(quote) is None


def test_unavailable_channel_cannot_be_sent_and_says_why(world):
    _contact(world, telegram=700205, email="")
    quote, _ = _approve_with(world, ["telegram"])

    response = _deliver(world["calc"], quote, "email")

    assert response.status_code == 400 and response.json()["detail"] == "CONTACT_EMAIL_REQUIRED"
    cabinet = _deliver(world["calc"], quote, "cabinet")
    assert cabinet.status_code == 400 and cabinet.json()["detail"] == "UNKNOWN_CHANNEL"
    quote.refresh_from_db()
    assert quote.send_report["sent_via"] == ["telegram"]


def test_only_who_sends_the_quote_can_deliver_it(world):
    _contact(world, telegram=700206, email="")
    quote, _ = _approve_with(world, ["telegram"])
    other = _staff(world, "other@railtech.test", 7, [Permission.DEAL_MANAGE.value, Permission.QUOTE_SEND.value])

    response = _deliver(other, quote, "telegram")

    assert response.status_code == 403, response.content
    assert len(bus_support.published("quote.sent")) == 1


def test_draft_quote_cannot_be_delivered(world):
    _contact(world, telegram=700207, email="")
    quote = _quote(world)

    response = _deliver(world["calc"], quote, "telegram")

    assert response.status_code == 400 and response.json()["detail"] == "INVALID_STATUS"


def test_archived_deal_contact_is_no_recipient_and_nobody_is_put_in_his_place(world):
    """Контакт сделки удалён (в архиве): получателя нет — как «Получатель не выбран», отправка отказана, главного
    контакта компании вместо него не подставляем."""
    from django.utils import timezone

    from crm.services.quotes import resolve_quote_recipient
    from crm.services.quotes._shared import resolve_quote_contact

    gone = _contact(world, telegram=700501, email="gone@example.test", company=world["client"])
    _two_contacts(world, primary_email="primary@example.test")
    world["deal"].contact = gone
    world["deal"].save(update_fields=["contact"])
    gone.archived_at = timezone.now()
    gone.save(update_fields=["archived_at"])
    quote, _ = _approve_with(world, ["telegram", "email"])

    assert resolve_quote_contact(quote) is None
    assert resolve_quote_recipient(quote) is None
    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert body["channel_availability"]["contact_name"] is None
    assert body["channel_availability"]["contact_id"] is None
    for channel, code in (("email", "CONTACT_EMAIL_REQUIRED"), ("telegram", "CONTACT_TELEGRAM_REQUIRED")):
        refused = _deliver(world["calc"], quote, channel)
        assert refused.status_code == 400 and refused.json()["detail"] == code


def test_archived_deal_contact_with_the_buyers_email_is_never_the_link_contact_or_gets_telegram(world):
    """Адрес покупателя совпал с адресом архивного контакта заявки: ссылка Кабинета и личное сообщение в Telegram не
    уходят удалённому человеку (контакт не выбирается, пока он в архиве)."""
    from django.utils import timezone
    from integration.models import CrmContactMapping
    from portal.services.doc_links import mint_quote_link, quote_link_telegram_user_id

    gone = _contact(world, telegram=700999, email="buyer@client.test", company=world["client"])
    CrmContactMapping.objects.create(crm_contact_id=9901, contact=gone)
    world["deal"].contact = gone
    world["deal"].save(update_fields=["contact"])
    gone.archived_at = timezone.now()
    gone.save(update_fields=["archived_at"])
    quote, _ = _approve_with(world, [])

    assert quote_link_telegram_user_id(quote, ["email"]) is None
    link, _raw = mint_quote_link(quote)
    assert link.contact is None or link.contact.archived_at is None


def test_window_says_the_deal_contact_is_deleted_instead_of_pointing_to_the_primary(world):
    """Контакт заявки удалён: окно получает прямой признак `contact_archived`; при удалённом контакте нет получателя,
    при обычной «пустой» заявке признака нет (там «Получатель не выбран» и ссылка «Отметить главный»)."""
    from django.utils import timezone

    _two_contacts(world, primary_email="primary@example.test")
    gone = _contact(world, telegram=700502, email="gone@example.test", company=world["client"])
    world["deal"].contact = gone
    world["deal"].save(update_fields=["contact"])
    quote = _submitted(world)
    plain = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()["channel_availability"]
    assert plain["contact_archived"] is False and plain["contact_name"] == gone.name

    gone.archived_at = timezone.now()
    gone.save(update_fields=["archived_at"])

    archived = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()["channel_availability"]
    assert archived["contact_archived"] is True
    assert archived["contact_name"] is None and archived["contact_id"] is None
