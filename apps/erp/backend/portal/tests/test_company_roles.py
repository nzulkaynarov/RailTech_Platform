"""КОНТР-1б: роли контрагента — правда на экране и исправление ошибки на месте.

Случай: письмо от будущего партнёра завело компанию КЛИЕНТОМ (тип, связь с клиентом CRM, заявка, вход в кабинет), а заявка
в партнёры висит на рассмотрении. Роли — список с состояниями (`portal.desk.company_roles`); «Не клиент» снимает ошибочную
роль; одобрение заявки переиспользует компанию и контакт. Названия выдуманы.
"""

import json
from datetime import timedelta

import pytest
from django.utils import timezone
from integration.models import CrmClientMapping, CrmContactMapping
from integration.tests import bus_support
from parties.models import (
    Company,
    CompanyRelationship,
    CompanyType,
    Contact,
    PartnerApplication,
    PartnerApplicationSource,
    PartnerApplicationStatus,
    PartnerKind,
    RelationshipRole,
    RelationshipStatus,
)
from portal.desk import company_roles
from portal.tests.conftest import PortalAPIClient, make_portal_session
from portal.tests.partner_contract_helpers import prepare, with_scan
from sales.models import Deal, DealStage

from catalog.tests.desk_world import build_world
from crm.constants import DealStageCode
from crm.models import ActivityLog

pytestmark = pytest.mark.django_db

ORG = "/api/v1/parties/organizations/"
PEOPLE = "/api/v1/parties/people/"
APPS = "/api/v1/catalog/partner-applications/"


def _stage(code):
    return DealStage.objects.get_or_create(code=code, defaults={"name": code})[0]


def _portal(contact):
    from django.conf import settings

    session = make_portal_session(contact, contact.company, "magic_link")
    client = PortalAPIClient()
    client.cookies[settings.PORTAL_SESSION_COOKIE_NAME] = session.raw_token
    client.credentials(HTTP_X_PORTAL_SESSION=session.raw_token)
    return client


@pytest.fixture
def world():
    world = build_world()
    client_type = CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0]
    company = Company.objects.create(name="ООО Демо-Письмо", inn="300000555")
    company.types.add(client_type)
    contact = Contact.objects.create(
        company=company,
        name="Демо Контактов",
        email="demo@letter-sender.example",
        phone="+998900000001",
        can_act=True,
        is_admin=True,
        is_primary=True,
        last_login_at=timezone.now() - timedelta(hours=3),
    )
    CrmClientMapping.objects.create(crm_client_id=900, company=company)
    deal = Deal.objects.create(
        company=company, contact=contact, title="Заявка по письму", stage=_stage(DealStageCode.DRAFT)
    )
    app = prepare(
        PartnerApplication.objects.create(
            source=PartnerApplicationSource.LETTER,
            company=company,
            company_name=company.name,
            inn=company.inn,
            contact_name=contact.name,
            email=contact.email,
            phone=contact.phone,
            kind=PartnerKind.SUPPLIER,
            categories_description="Крепёж",
            status=PartnerApplicationStatus.SUBMITTED,
        )
    )
    world.update(company=company, contact=contact, deal=deal, app=app)
    return world


def card(world, who="supply"):
    return world["clients"][who].get(f"{ORG}{world['company'].pk}/")


def states(response):
    return [(s["role"], s["state"], s["kind"]) for s in response.json()["role_states"]]


def test_roles_are_a_list_with_a_state_per_role(world):
    body = card(world).json()
    assert [(s["role"], s["state"]) for s in body["role_states"]] == [
        ("client", "active"),
        ("partner", "application"),
    ]
    assert body["role_states"][1]["kind"] == "supplier"
    # правда о кабинете: вошёл как клиент, виден раздел клиента, последний вход есть
    assert body["cabinet"]["opened"] is True and body["cabinet"]["sees"] == "client"
    assert body["cabinet"]["roles"] == ["client"] and body["cabinet"]["last_login_at"] is not None


def test_partner_states_follow_the_relationship(world):
    company = world["company"]
    rel = CompanyRelationship.objects.create(
        company=company, role=RelationshipRole.PARTNER, status=RelationshipStatus.ACTIVE, kind="manufacturer"
    )
    world["app"].status = PartnerApplicationStatus.APPROVED
    world["app"].save()
    assert states(card(world))[1] == ("partner", "active", "manufacturer")
    rel.status = RelationshipStatus.SUSPENDED
    rel.save()
    assert states(card(world))[1][1] == "suspended"
    rel.status = RelationshipStatus.INVITED
    rel.save()
    assert states(card(world))[1][1] == "invited"


@pytest.mark.parametrize(
    ("mail", "logged_in", "expected"),
    [
        ("failed", False, True),  # письмо не ушло — «приглашён» писать нельзя
        ("queued", False, False),
        ("sent", False, False),
        ("failed", True, False),  # человек вошёл: ждущих контактов нет, письмо уже не причина
    ],
)
def test_invited_partner_is_unsent_only_when_the_letter_did_not_go(world, mail, logged_in, expected):
    """Тег «приглашён» в шапке карточки и в списках — по тому же факту, что блок «Доступ в кабинет»."""
    from core.models import EmailLog

    company = world["company"]
    world["app"].status = PartnerApplicationStatus.APPROVED
    world["app"].save()
    CompanyRelationship.objects.create(
        company=company, role=RelationshipRole.PARTNER, status=RelationshipStatus.INVITED, kind="supplier"
    )
    Contact.objects.filter(company=company).update(
        email="invitee@example.org", invited_at=timezone.now(), last_login_at=timezone.now() if logged_in else None
    )
    status = {"failed": EmailLog.STATUS_FAILED, "queued": EmailLog.STATUS_QUEUED, "sent": EmailLog.STATUS_SENT}[mail]
    EmailLog.objects.create(
        template="portal_invitation",
        channel="transactional",
        subject="s",
        to_emails=["invitee@example.org"],
        status=status,
        error="smtp_not_configured: no host" if mail == "failed" else "",
    )
    partner = card(world).json()["role_states"][1]
    assert partner["state"] == "invited" and partner.get("invite_unsent", False) is expected
    assert company_roles.role_states(company)[1].get("invite_unsent", False) is expected


def test_not_client_dry_run_changes_nothing_and_names_no_one(world):
    plan = world["clients"]["supply"].get(f"{ORG}{world['company'].pk}/not-client/")
    assert plan.status_code == 200, plan.content
    body = plan.json()
    assert body["requests_to_close"] == [world["deal"].number] and body["has_history"] is False
    assert body["contacts"] == 1 and body["contacts_with_cabinet"] == 1
    world["deal"].refresh_from_db()
    assert world["deal"].close_reason_id is None and world["company"].types.filter(code="CLIENT").exists()
    # то же из оболочки: ничего не меняется, в выводе нет имён, почты, телефона
    shell = company_roles.remove_client_role(world["company"], dry_run=True)
    text = json.dumps(shell, ensure_ascii=False, default=str)
    for secret in ("Демо Контактов", "demo@letter-sender.example", "+998900000001", "ООО Демо-Письмо"):
        assert secret not in text
    assert shell["dry_run"] is True and world["company"].types.filter(code="CLIENT").exists()


def test_not_client_removes_the_mistaken_role_end_to_end(world):
    company, contact, deal = world["company"], world["contact"], world["deal"]
    portal = _portal(contact)
    assert portal.get("/api/portal/v1/me").json()["roles"] == ["client"]

    response = world["clients"]["supply"].post(f"{ORG}{company.pk}/not-client/")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["result"]["requests_closed"] == [deal.number]
    # компания больше не клиент: роли — только партнёр, заявка на подключение рассматривается
    assert [(s["role"], s["state"]) for s in body["card"]["role_states"]] == [("partner", "application")]
    assert body["card"]["roles"]["client"] is False and body["card"]["roles"]["partner"] is True
    # заявка закрыта «по ошибке»: запись и журнал на месте, из списков она скрыта
    deal.refresh_from_db()
    assert deal.close_reason.code == "ERROR" and deal.hidden_in_lists is True and deal.stage.code == "CLOSED_LOST"
    assert ActivityLog.objects.filter(deal=deal, event_code="calc.closed").exists()
    # кто и когда
    company.refresh_from_db()
    assert company.client_role_removed_at is not None and company.client_role_removed_by is not None
    assert ActivityLog.objects.filter(
        entity_type="company", entity_id=company.pk, event_code="admin.company.client_role_removed"
    ).exists()
    # контакт остался, а запись клиента в CRM снята: сопоставления нет, CRM получила событие (NOT-CLIENT-TAIL)
    assert (
        Contact.objects.filter(pk=contact.pk).exists() and not CrmClientMapping.objects.filter(company=company).exists()
    )
    event = bus_support.only("company.client_role_removed")
    bus_support.assert_matches_contract(event)
    assert event["data"]["erp_company_id"] == company.pk and event["data"]["crm_client_id"] == 900
    assert not company.types.filter(code="CLIENT").exists()
    # кабинет следует оставшимся ролям: тот же человек видит заявку, а не пустой клиентский кабинет
    me = portal.get("/api/portal/v1/me")
    assert me.status_code == 200 and me.json()["roles"] == ["partner"]
    application = portal.get("/api/portal/v1/company/partner-application").json()
    assert application["has_application"] is True and application["application"]["status"] == "submitted"
    # «Люди»: человек идёт по ролям компании — только «партнёры»
    clients = world["clients"]["supply"].get(PEOPLE, {"kind": "client"}).json()["results"]
    partners = world["clients"]["supply"].get(PEOPLE, {"kind": "partner"}).json()["results"]
    assert contact.pk not in [p["id"] for p in clients]
    assert [p["roles"] for p in partners if p["id"] == contact.pk] == [["partner"]]
    # повтор безопасен
    stamp = company.client_role_removed_at
    entries = ActivityLog.objects.filter(entity_type="company", entity_id=company.pk).count()
    again = world["clients"]["supply"].post(f"{ORG}{company.pk}/not-client/")
    assert again.status_code == 200 and again.json()["result"]["requests_closed"] == []
    assert len(bus_support.published("company.client_role_removed")) == 1  # повтор не шлёт событие второй раз
    # повтор не двигает дату и не пишет второй записи в журнал
    company.refresh_from_db()
    assert company.client_role_removed_at == stamp
    assert ActivityLog.objects.filter(entity_type="company", entity_id=company.pk).count() == entries


def test_not_client_still_works_when_the_role_is_already_off_but_a_request_is_left(
    world,
):
    """NOT-CLIENT-TAIL: роль уже выключена, а открытая клиентская заявка осталась — действие доступно и доводит дело."""
    company, deal = world["company"], world["deal"]
    company.types.remove(*company.types.filter(code="CLIENT"))
    company.client_role_removed_at = timezone.now() + timedelta(hours=1)  # заявка заведена до снятия роли
    company.save(update_fields=["client_role_removed_at"])
    assert "client" not in [s["role"] for s in company_roles.role_states(company)]

    plan = world["clients"]["supply"].get(f"{ORG}{company.pk}/not-client/").json()
    assert plan["is_client"] is False and plan["has_client_record"] is True
    assert plan["requests_to_close"] == [deal.number]

    stamp = company.client_role_removed_at
    response = world["clients"]["supply"].post(f"{ORG}{company.pk}/not-client/")
    assert response.status_code == 200, response.content
    assert response.json()["result"]["requests_closed"] == [deal.number]
    deal.refresh_from_db()
    assert deal.close_reason.code == "ERROR" and deal.hidden_in_lists is True and deal.stage.code == "CLOSED_LOST"
    company.refresh_from_db()
    assert company.client_role_removed_at == stamp  # дата первого снятия не двигается
    # контакты и партнёрская заявка на месте, запись клиента CRM снята; больше делать нечего — след пропал
    assert (
        Contact.objects.filter(pk=world["contact"].pk).exists()
        and not CrmClientMapping.objects.filter(company=company).exists()
    )
    assert [(s["role"], s["state"]) for s in company_roles.role_states(company)] == [("partner", "application")]
    after = world["clients"]["supply"].get(f"{ORG}{company.pk}/not-client/").json()
    assert after["has_client_record"] is False and after["requests_to_close"] == []


def test_the_plan_reports_no_client_record_for_a_pure_supplier(world):
    company = world["company"]
    company.types.remove(*company.types.filter(code="CLIENT"))
    company.client_role_removed_at = timezone.now()
    company.save(update_fields=["client_role_removed_at"])
    world["deal"].delete()
    CrmClientMapping.objects.filter(company=company).delete()
    plan = world["clients"]["supply"].get(f"{ORG}{company.pk}/not-client/").json()
    assert plan["has_client_record"] is False and plan["is_client"] is False


def test_real_history_warns_but_does_not_block(world):
    from portal.tests.contract_world import make_quote

    from master_data.models import Currency

    deal = world["deal"]
    sent = Deal.objects.create(
        company=world["company"], title="Настоящая заявка", stage=_stage(DealStageCode.QUOTE_SENT)
    )
    uzs = Currency.objects.get_or_create(code="UZS", defaults={"name": "Сум", "iso_numeric": "860"})[0]
    make_quote(sent, 1, "SENT", uzs=uzs, items=False)
    plan = world["clients"]["supply"].get(f"{ORG}{world['company'].pk}/not-client/").json()
    assert plan["has_history"] is True and plan["history"]["quotes_sent"] == 1
    assert plan["requests_kept"] == [sent.number] and plan["requests_to_close"] == [deal.number]
    response = world["clients"]["supply"].post(f"{ORG}{world['company'].pk}/not-client/")
    assert response.status_code == 200
    sent.refresh_from_db()
    assert sent.close_reason_id is None and sent.stage.code == "QUOTE_SENT"
    # роль снята, хотя история есть: решает сотрудник; новая заявка сделала бы компанию клиентом снова
    assert [(s["role"]) for s in response.json()["card"]["role_states"]] == ["partner"]
    Deal.objects.create(company=world["company"], title="Новая настоящая", stage=_stage(DealStageCode.DRAFT))
    assert states(card(world))[0][:2] == ("client", "active")


def test_company_isolation_and_rights(world):
    stranger = Company.objects.create(name="ООО Посторонняя", inn="300000556")
    other = Company.objects.create(name="ООО Другой Клиент", inn="300000557")
    other.types.add(CompanyType.objects.get(code="CLIENT"))
    supply = world["clients"]["supply"]
    # компания вне контрагентов — 404, как и у остальных действий карточки
    assert supply.post(f"{ORG}{stranger.pk}/not-client/").status_code == 404
    assert supply.get(f"{ORG}{stranger.pk}/not-client/").status_code == 404
    # без права вести заявки и поставки — 403, и ничего не меняется
    assert world["clients"]["viewer"].post(f"{ORG}{world['company'].pk}/not-client/").status_code == 403
    assert world["company"].types.filter(code="CLIENT").exists()
    # действие над одной компанией не трогает другую
    supply.post(f"{ORG}{world['company'].pk}/not-client/")
    assert other.types.filter(code="CLIENT").exists()
    other.refresh_from_db()
    assert other.client_role_removed_at is None


def test_both_roles_show_under_both_tabs(world):
    CompanyRelationship.objects.create(
        company=world["company"], role=RelationshipRole.PARTNER, status=RelationshipStatus.ACTIVE
    )
    world["app"].status = PartnerApplicationStatus.APPROVED
    world["app"].save()
    supply = world["clients"]["supply"]
    ids = {tab: [p["id"] for p in supply.get(PEOPLE, {"kind": tab}).json()["results"]] for tab in ("client", "partner")}
    assert world["contact"].pk in ids["client"] and world["contact"].pk in ids["partner"]
    everyone = supply.get(PEOPLE).json()["results"]
    assert [p["roles"] for p in everyone if p["id"] == world["contact"].pk] == [["client", "partner"]]
    assert ids["client"].count(world["contact"].pk) == 1


def test_approval_reuses_company_and_contact_and_opens_the_partner_section(world):
    company, contact, app = world["company"], world["contact"], world["app"]
    with_scan(app)
    app.status = PartnerApplicationStatus.CANDIDATE_AGREED
    app.candidate_agreed_at = timezone.now()
    app.save()
    contacts_before, companies_before = Contact.objects.count(), Company.objects.count()
    portal = _portal(contact)

    response = world["clients"]["supply"].post(
        f"{APPS}{app.pk}/approve/",
        {"contract_number": "PD-KONTR-1", "contract_date": "2026-11-26", "company_id": company.pk},
        format="json",
    )
    assert response.status_code == 200, response.content
    # ни второй компании, ни второго контакта
    assert Contact.objects.count() == contacts_before and Company.objects.count() == companies_before
    app.refresh_from_db()
    assert app.company_id == company.pk and app.applicant_contact_id == contact.pk
    rel = CompanyRelationship.objects.get(company=company, role=RelationshipRole.PARTNER)
    # человек уже входил в кабинет — партнёрский раздел открыт сразу, «первого входа» ждать не нужно
    assert rel.status == RelationshipStatus.ACTIVE and rel.activated_at is not None
    me = portal.get("/api/portal/v1/me").json()
    assert me["roles"] == ["client", "partner"] and "my_products" in me["modules"]
    assert [(s["role"], s["state"]) for s in card(world).json()["role_states"]] == [
        ("client", "active"),
        ("partner", "active"),
    ]


def test_approval_finds_the_same_person_by_phone(world):
    """Контакт по письму получил другую почту: тот же человек по телефону не заводится вторым."""
    company, contact, app = world["company"], world["contact"], world["app"]
    contact.email = "other@letter-sender.example"
    contact.save()
    with_scan(app)
    app.status = PartnerApplicationStatus.CANDIDATE_AGREED
    app.candidate_agreed_at = timezone.now()
    app.save()
    before = Contact.objects.filter(company=company).count()
    response = world["clients"]["supply"].post(
        f"{APPS}{app.pk}/approve/", {"contract_number": "PD-KONTR-2", "company_id": company.pk}, format="json"
    )
    assert response.status_code == 200, response.content
    assert Contact.objects.filter(company=company).count() == before
    app.refresh_from_db()
    assert app.applicant_contact_id == contact.pk


def test_contract_sent_to_an_existing_company_keeps_the_candidate_entry(world):
    """Компания уже была, отношения нет: отправка договора даёт вход кандидата (иначе без клиентской роли — тупик)."""
    company = world["company"]
    company_roles.remove_client_role(company, actor=world["users"]["director"])
    CompanyRelationship.objects.filter(company=company).delete()  # как до исправления: входа нет
    response = world["clients"]["director"].post(
        f"{APPS}{world['app'].pk}/send-contract/", {"company_id": company.pk}, format="json"
    )
    assert response.status_code == 200, response.content
    rel = CompanyRelationship.objects.get(company=company, role=RelationshipRole.PARTNER)
    assert rel.status == RelationshipStatus.INVITED and rel.modules == []


def test_organization_gets_the_client_role_in_one_action_and_the_cabinet_opens(world):
    """Компания, заведённая письмом или мастером «организацией», без роли: «+ Клиент» открывает ей кабинет клиента."""
    org = Company.objects.create(name="ООО Демо-Организация", inn="300000888")
    org.types.add(CompanyType.objects.get_or_create(code="ORGANIZATION", defaults={"name": "Организация"})[0])
    contact = Contact.objects.create(company=org, name="Демо Орг", email="org@demo-org.example", can_act=True)
    supply = world["clients"]["supply"]
    assert supply.get(f"{ORG}{org.pk}/").json()["role_states"] == []
    assert _portal(contact).get("/api/portal/v1/me").status_code == 401  # кабинет закрыт

    response = supply.post(f"{ORG}{org.pk}/roles/", {"role": "client", "on": True}, format="json")
    assert response.status_code == 200, response.content
    assert [s["role"] for s in response.json()["role_states"]] == ["client"]
    assert _portal(contact).get("/api/portal/v1/me").json()["roles"] == ["client"]
    # снять так нельзя — для этого «Не клиент»
    refused = supply.post(f"{ORG}{org.pk}/roles/", {"role": "client", "on": False}, format="json")
    assert refused.status_code == 400


def test_not_client_is_offered_and_removes_the_crm_record_when_only_that_is_left(world):
    """NOT-CLIENT-TAIL: роль снята раньше, заявок нет, а клиентская запись CRM осталась — кнопка есть, действие её убирает."""
    company = world["company"]
    company.types.remove(*company.types.filter(code="CLIENT"))
    company.client_role_removed_at = timezone.now()
    company.save(update_fields=["client_role_removed_at"])
    world["deal"].delete()
    CrmContactMapping.objects.create(contact=world["contact"], crm_contact_id=77)
    bus_support.reset()

    plan = world["clients"]["supply"].get(f"{ORG}{company.pk}/not-client/").json()
    assert plan["is_client"] is False and plan["has_crm_link"] is True
    assert plan["has_client_record"] is True  # кнопка «Не клиент» видна, пока запись клиента CRM есть

    response = world["clients"]["supply"].post(f"{ORG}{company.pk}/not-client/")
    assert response.status_code == 200, response.content
    assert not CrmClientMapping.objects.filter(company=company).exists()
    assert not CrmContactMapping.objects.filter(contact=world["contact"]).exists()
    assert Contact.objects.filter(pk=world["contact"].pk).exists()
    event = bus_support.only("company.client_role_removed")
    bus_support.assert_matches_contract(event)
    assert event["data"]["crm_client_id"] == 900
    after = world["clients"]["supply"].get(f"{ORG}{company.pk}/not-client/").json()
    assert after["has_client_record"] is False and after["has_crm_link"] is False
    # повтор безопасен: нет записи — нет события
    assert world["clients"]["supply"].post(f"{ORG}{company.pk}/not-client/").status_code == 200
    assert len(bus_support.published("company.client_role_removed")) == 1


def test_dry_run_keeps_the_crm_record_and_publishes_nothing(world):
    company = world["company"]
    bus_support.reset()
    plan = company_roles.remove_client_role(company, dry_run=True)
    assert plan["has_client_record"] is True
    assert CrmClientMapping.objects.filter(company=company).exists()
    assert bus_support.published("company.client_role_removed") == []


def test_client_only_company_card_and_plan_stay_open_after_not_client(world):
    """NOT-CLIENT-TAIL: у компании была только роль клиента (ни партнёра, ни заявки) — после «Не клиент» карточка и план
    открываются без 404, плана действий нет, кнопки «Не клиент» экран не покажет."""
    company = world["company"]
    PartnerApplication.objects.filter(company=company).delete()
    CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER).delete()
    api = world["clients"]["supply"]

    assert api.post(f"{ORG}{company.pk}/not-client/").status_code == 200
    assert not CrmClientMapping.objects.filter(company=company).exists()

    plan = api.get(f"{ORG}{company.pk}/not-client/")
    assert plan.status_code == 200, plan.content
    body = plan.json()
    assert body["is_client"] is False and body["has_client_record"] is False and body["requests_to_close"] == []
    assert api.get(f"{ORG}{company.pk}/").status_code == 200
    # повтор безопасен и тоже не даёт 404
    assert api.post(f"{ORG}{company.pk}/not-client/").status_code == 200


def test_role_states_tell_who_is_in_the_cabinet_by_the_one_rule(world):
    """GUEST-TRUTH: «в кабинете» — приглашён или входил; гость документа (ни того, ни другого) не в счёт."""
    company, contact = world["company"], world["contact"]
    url = f"{ORG}role-states/?ids={company.pk}"
    assert world["clients"]["supply"].get(url).json()["in_cabinet"] == {str(company.pk): True}  # входил

    Contact.objects.filter(pk=contact.pk).update(last_login_at=None)
    assert world["clients"]["supply"].get(url).json()["in_cabinet"] == {str(company.pk): False}  # гость документа

    Contact.objects.filter(pk=contact.pk).update(invited_at=timezone.now())
    assert world["clients"]["supply"].get(url).json()["in_cabinet"] == {str(company.pk): True}  # приглашён


def test_role_states_give_the_last_cabinet_sign_in(world):
    """LOGIN-TRUTH: дата последнего входа контакта — только если входил сам; приглашение входом не считается."""
    company, contact = world["company"], world["contact"]
    url = f"{ORG}role-states/?ids={company.pk}"
    signed = timezone.now() - timedelta(days=2)
    Contact.objects.filter(pk=contact.pk).update(last_login_at=signed, invited_at=None)
    got = world["clients"]["supply"].get(url).json()["last_login_at"]
    assert list(got) == [str(company.pk)]
    assert abs(timezone.datetime.fromisoformat(got[str(company.pk)]) - signed) < timedelta(seconds=1)

    Contact.objects.filter(pk=contact.pk).update(last_login_at=None, invited_at=timezone.now())
    assert world["clients"]["supply"].get(url).json()["last_login_at"] == {}
