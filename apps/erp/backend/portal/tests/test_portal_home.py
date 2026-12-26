"""CAB-HOME-1: `GET /home` — «Что от вас нужно». Только свои данные и открытые сессии разделы, счёт — только переданный клиенту,
срок и сумма — только если они есть (ничего не выдумывается). Компании и номера вымышленные."""

import datetime
from decimal import Decimal

import pytest
from django.utils import timezone
from integration.models import CrmClientMapping, CrmUserMapping
from parties.models import CompanyRelationship, PartnerApplication, PartnerApplicationStatus, RelationshipRole
from portal.tests.conftest import join_own_company
from portal.tests.partner_world import client_for, make_card, make_offer, make_partner
from portal.tests.test_partner_orders_flow import make_order, make_rfq
from portal.tests.test_portal_isolation import isolation_data  # noqa: F401  (мир двух компаний: А и Б)
from supply.models import OrderStatus, PriceRequest

from accounts.models import CustomUser
from catalog.models import SupplierOffer
from crm.models import Deal, DealStage, Invoice, InvoiceStatus, Quote, QuoteStatus
from master_data.models import Currency

pytestmark = pytest.mark.django_db

URL = "/api/portal/v1/home"


def kinds(body):
    return sorted(action["kind"] for action in body["actions"])


def test_client_sees_own_actions_and_never_the_other_company(portal_client, isolation_data):  # noqa: F811
    body = portal_client.get(URL).json()

    assert kinds(body) == ["act_accept", "contract_accept", "invoice_pay", "quote_accept"]
    numbers = {action["number"] for action in body["actions"]}
    assert "INV-TEST-A-001" in numbers and "CT-TEST-A-001" in numbers
    assert not any("-B-" in (number or "") for number in numbers)  # чужие номера
    ids = {(action["kind"], action["id"]) for action in body["actions"]}
    assert ("quote_accept", isolation_data["quote_b"].pk) not in ids
    assert ("invoice_pay", isolation_data["invoice_b"].pk) not in ids
    assert body["can_act"] is True


def test_invoice_not_sent_to_client_is_not_an_action(portal_client, isolation_data):  # noqa: F811
    invoice = isolation_data["invoice_a"]
    invoice.sent_to_client_at = None
    invoice.save(update_fields=["sent_to_client_at"])

    assert "invoice_pay" not in kinds(portal_client.get(URL).json())

    invoice.sent_to_client_at = datetime.date(2026, 1, 1)
    invoice.save(update_fields=["sent_to_client_at"])
    assert "invoice_pay" in kinds(portal_client.get(URL).json())


def test_invoice_action_carries_remaining_amount_and_real_due_date(portal_client, isolation_data):  # noqa: F811
    invoice = isolation_data["invoice_a"]
    invoice.amount_paid = Decimal("400000")
    invoice.due_date = datetime.date(2030, 3, 15)
    invoice.save(update_fields=["amount_paid", "due_date"])

    action = next(a for a in portal_client.get(URL).json()["actions"] if a["kind"] == "invoice_pay")
    assert action["amount"]["amount"] == "600000.00"
    assert action["due_date"] == "2030-03-15"


def test_paid_invoice_is_not_an_action(portal_client, isolation_data):  # noqa: F811
    invoice = isolation_data["invoice_a"]
    invoice.status = InvoiceStatus.objects.get_or_create(code="PAID", defaults={"name": "Оплачен"})[0]
    invoice.save(update_fields=["status"])

    assert "invoice_pay" not in kinds(portal_client.get(URL).json())


def test_no_deadline_or_amount_is_invented(portal_client, isolation_data):  # noqa: F811
    actions = {a["kind"]: a for a in portal_client.get(URL).json()["actions"]}

    # у КП без срока действия, договора и акта срока нет — `null`, а не «сегодня + N»
    assert actions["quote_accept"]["due_date"] is None
    assert actions["contract_accept"]["due_date"] is None and actions["contract_accept"]["amount"] is None
    assert actions["act_accept"]["due_date"] is None and actions["act_accept"]["amount"] is None


def test_actions_are_sorted_by_deadline_without_deadline_last(portal_client, isolation_data):  # noqa: F811
    quote = isolation_data["quote_a"]
    quote.valid_until = timezone.localdate() + datetime.timedelta(days=30)
    quote.save(update_fields=["valid_until"])
    invoice = isolation_data["invoice_a"]
    invoice.due_date = timezone.localdate() + datetime.timedelta(days=3)
    invoice.save(update_fields=["due_date"])

    body = portal_client.get(URL).json()
    assert [a["kind"] for a in body["actions"]][:2] == ["invoice_pay", "quote_accept"]
    assert body["actions"][-1]["due_date"] is None


def test_expired_quote_is_not_an_action(portal_client, isolation_data):  # noqa: F811
    quote = isolation_data["quote_a"]
    quote.valid_until = timezone.localdate() - datetime.timedelta(days=1)
    quote.save(update_fields=["valid_until"])

    assert "quote_accept" not in kinds(portal_client.get(URL).json())


def test_contact_without_right_to_act_gets_no_actions(
    readonly_portal_client,
    isolation_data,  # noqa: F811
    readonly_contact,
):
    readonly_contact.company = isolation_data["deal_a"].company
    body = readonly_portal_client.get(URL).json()

    assert body["can_act"] is False and body["actions"] == []


def test_only_sections_open_to_the_session(isolation_data):  # noqa: F811
    """Партнёр без клиентских модулей не видит КП, счетов и договоров, даже если у его компании они есть."""
    company, contact = make_partner("Завод Север", "300000111", "north@plant-north.example")
    deal = Deal.objects.create(
        company=company, contact=contact, title="Сделка", stage=DealStage.objects.get(code="DRAFT")
    )
    sent = QuoteStatus.objects.get(code="SENT")
    Quote.objects.create(deal=deal, version=1, status=sent, public_access_token="t" * 32, total_incl_vat=Decimal("10"))
    invoice_status = InvoiceStatus.objects.get(code="ISSUED")
    Invoice.objects.create(
        deal=deal,
        number="INV-P-1",
        status=invoice_status,
        sent_to_client_at=datetime.date(2026, 1, 1),
        issued_at=datetime.date.today(),
        total_incl_vat=Decimal("5"),
    )

    body = client_for(contact).get(URL).json()
    assert body["actions"] == []


def test_partner_actions_order_and_rfq(partner_world):
    w = partner_world
    uzs, _ = Currency.objects.get_or_create(code="UZS", defaults={"name": "UZS"})
    order = make_order(
        w["a"], OrderStatus.SENT, expected=timezone.localdate() + datetime.timedelta(days=4), currency=uzs
    )
    rfq = make_rfq(w["a"])
    other_order = make_order(w["b"], OrderStatus.SENT)

    body = w["client_a"].get(URL).json()
    by_kind = {a["kind"]: a for a in body["actions"]}
    assert by_kind["order_confirm"]["id"] == order.pk
    # «что и сколько»: первая позиция, количество, сумма заказа (10 шт × 5.00)
    confirm = by_kind["order_confirm"]
    assert (confirm["subject"], confirm["quantity"], confirm["unit"], confirm["lines_count"]) == ("Болт", "10", "шт", 1)
    assert confirm["amount"] == {"amount": "50.00", "currency": "UZS"}
    # `expected_date` — дата поставки, а не срок подтверждения: срока ответа партнёру в данных нет
    assert by_kind["order_confirm"]["due_date"] is None
    assert by_kind["price_request_answer"]["id"] == rfq.pk
    assert by_kind["price_request_answer"]["due_date"] is None  # у запроса цены срока в данных нет
    assert other_order.pk not in {a["id"] for a in body["actions"] if a["kind"] == "order_confirm"}


def test_in_progress_and_contact(
    portal_client, isolation_data, client_company, client_contact, seller_company  # noqa: F811
):
    manager = CustomUser.objects.create_user(
        email="m1@staff.example",
        username="m1",
        password="x",
        first_name="Анна",
        last_name="Тестова",
        phone="+998712000000",
    )
    join_own_company(manager, seller_company)
    CrmUserMapping.objects.create(crm_user_id=501, user=manager)
    CrmClientMapping.objects.update_or_create(
        company=client_company, defaults={"crm_client_id": 71, "owner_crm_user_id": 501}
    )
    deal = Deal.objects.create(
        company=client_company,
        contact=client_contact,
        title="Насосы, 6 шт.",
        stage=DealStage.objects.get(code="DRAFT"),
        manager=manager,
    )

    body = portal_client.get(URL).json()
    work = [w for w in body["in_progress"] if w["id"] == deal.pk]
    assert work and work[0]["step"] == "received" and work[0]["next_date"] is None
    assert body["contact"] == {"name": "Анна Тестова", "phone": "+998712000000"}
    # дело, по которому уже есть действие (КП на решении), в «В работе» не дублируется
    assert isolation_data["deal_a"].pk not in {w["id"] for w in body["in_progress"]}


def test_contact_is_null_when_nobody_is_assigned(portal_client, isolation_data):  # noqa: F811
    assert portal_client.get(URL).json()["contact"] is None


def test_partner_contact_is_the_responsible_of_the_relationship(partner_world, seller_company):
    w = partner_world
    staff = CustomUser.objects.create_user(
        email="resp@staff.example", username="resp", password="x", first_name="Борис", last_name="Иванов"
    )
    join_own_company(staff, seller_company)
    CompanyRelationship.objects.filter(company=w["a"], role=RelationshipRole.PARTNER).update(responsible=staff)

    # телефона в данных нет — его не выдумываем
    assert w["client_a"].get(URL).json()["contact"] == {"name": "Борис Иванов", "phone": None}


def test_home_requires_a_session(anon_portal_client):
    assert anon_portal_client.get(URL).status_code == 401


def test_partner_contract_draft_waits_for_candidate_only(isolation_data, portal_client, client_company):  # noqa: F811
    """Проект партнёрского договора — действие кандидата (заявка в статусе contract_sent); у отклонённой заявки его нет."""
    app = PartnerApplication.objects.create(
        company=client_company,
        company_name=client_company.name,
        country=client_company.country,
        kind="supplier",
        categories_description="Клапаны",
        contact_name="Тест",
        email="cand@example.test",
        phone="+998900000000",
        consent=True,
        status=PartnerApplicationStatus.CONTRACT_SENT,
    )
    actions = portal_client.get(URL).json()["actions"]
    assert [(a["kind"], a["id"]) for a in actions if a["kind"] == "partner_contract_accept"] == [
        ("partner_contract_accept", app.pk)
    ]

    PartnerApplication.objects.filter(pk=app.pk).update(status=PartnerApplicationStatus.REJECTED)
    assert "partner_contract_accept" not in {a["kind"] for a in portal_client.get(URL).json()["actions"]}


def test_partner_in_progress_has_own_orders_and_answered_price_requests(partner_world):
    """«В работе у нас» партнёра — его заказы (подтверждён, отгружен) и запросы цены, на которые он ответил."""
    w = partner_world
    confirmed = make_order(w["a"], OrderStatus.CONFIRMED, expected=timezone.localdate() + datetime.timedelta(days=9))
    answered = make_rfq(w["a"], answered=True)
    waiting = make_rfq(w["a"])  # ответа ещё нет — это действие, не «в работе»
    foreign = make_rfq(w["b"], answered=True)

    body = w["client_a"].get(URL).json()
    work = {(item["kind"], item["id"]): item for item in body["in_progress"]}
    assert work[("order", confirmed.pk)]["step"] == "order_confirmed"
    assert work[("order", confirmed.pk)]["subject"] == "Болт"
    assert work[("order", confirmed.pk)]["next_date"] == (timezone.localdate() + datetime.timedelta(days=9)).isoformat()
    assert work[("price_request", answered.pk)]["step"] == "rfq_comparing"
    assert work[("price_request", answered.pk)]["next_date"] is None  # срока действия ответа в данных нет
    assert ("price_request", waiting.pk) not in work
    assert ("price_request", foreign.pk) not in work


def test_answered_price_request_with_validity_shows_the_date(partner_world):
    w = partner_world
    rfq = make_rfq(w["a"], answered=True)
    valid = timezone.localdate() + datetime.timedelta(days=12)
    PriceRequest.objects.filter(pk=rfq.pk).update(answer_valid_until=valid)

    work = [i for i in w["client_a"].get(URL).json()["in_progress"] if i["kind"] == "price_request"]
    assert work[0]["next_date"] == valid.isoformat()


def test_price_request_action_has_no_deadline_field_in_data(partner_world):
    """У запроса цены срока ответа в данных нет (`answer_valid_until` — срок действия ответа партнёра): не выдумываем."""
    w = partner_world
    make_rfq(w["a"])
    actions = [a for a in w["client_a"].get(URL).json()["actions"] if a["kind"] == "price_request_answer"]
    assert actions and all(a["due_date"] is None for a in actions)


def test_prices_update_action_takes_the_validity_date_from_the_offer(partner_world):
    """«Обновите цены»: срок — реальный `valid_until` цены; нет цен под внимание — нет и действия."""
    w = partner_world
    SupplierOffer.objects.filter(supplier=w["a"]).delete()
    assert "prices_update" not in {a["kind"] for a in w["client_a"].get(URL).json()["actions"]}

    soon = timezone.localdate() + datetime.timedelta(days=5)
    make_offer(make_card("Задвижка", "PUBLISHED", source=w["a"]), w["a"], valid_until=soon)
    action = next(a for a in w["client_a"].get(URL).json()["actions"] if a["kind"] == "prices_update")
    assert action["count"] == 1 and action["due_date"] == soon.isoformat()

    past = timezone.localdate() - datetime.timedelta(days=3)
    make_offer(make_card("Фланец", "PUBLISHED", source=w["a"]), w["a"], valid_until=past)
    action = next(a for a in w["client_a"].get(URL).json()["actions"] if a["kind"] == "prices_update")
    assert action["due_date"] == past.isoformat()  # просрочено — дата в прошлом, на экране красным
