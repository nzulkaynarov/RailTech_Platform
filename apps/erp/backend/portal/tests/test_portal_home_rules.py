"""CAB-HOME-1: правила «Что от вас нужно», которые не должны врать клиенту, и постоянное число запросов `GET /home`.

Каждое правило проверено так, чтобы тест краснел, если убрать правило (ревью #1311). Компании и номера вымышленные."""

import datetime
import itertools
import re
import uuid
from decimal import Decimal

import pytest
from django.db import connection
from django.db.models import F
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from finance.models import Payment, PaymentConfirmation
from integration.models import CrmClientMapping, CrmUserMapping
from parties.models import CompanyRelationship, PartnerApplication, PartnerApplicationStatus, RelationshipRole
from portal.models import PortalMessage
from portal.tests.conftest import join_own_company
from portal.tests.test_portal_isolation import isolation_data  # noqa: F401  (мир двух компаний: А и Б)
from sales.models import ContractRemark, DeliveryLine

from accounts.models import CustomUser
from crm.constants import ActStatusCode, ContractStatusCode, DealStageCode, InvoiceStatusCode, QuoteStatusCode
from crm.models import (
    Act,
    ActStatus,
    Contract,
    ContractStatus,
    Deal,
    DealStage,
    Fulfillment,
    FulfillmentStatus,
    Invoice,
    InvoiceStatus,
    Quote,
    QuoteItem,
    QuoteStatus,
)

pytestmark = pytest.mark.django_db

URL = "/api/portal/v1/home"
SENT_ON = datetime.date(2026, 1, 1)
_seq = itertools.count(1)


def status_of(model, code, name="x"):
    return model.objects.get_or_create(code=code, defaults={"name": name})[0]


def make_world_deals(company, contact, count: int) -> None:
    """`count` проектов компании: КП на решении, договор на подписи, счёт, акт и поставка к приёмке в каждом."""
    stage = status_of(DealStage, DealStageCode.DRAFT)
    sent = status_of(QuoteStatus, QuoteStatusCode.SENT)
    approved = status_of(QuoteStatus, QuoteStatusCode.APPROVED)
    pending = status_of(ContractStatus, ContractStatusCode.PENDING_CLIENT)
    issued_invoice = status_of(InvoiceStatus, InvoiceStatusCode.ISSUED)
    issued_act = status_of(ActStatus, ActStatusCode.ISSUED)
    for _ in range(count):
        i = next(_seq)
        deal = Deal.objects.create(company=company, contact=contact, title=f"Проект {i}", stage=stage)
        quote = Quote.objects.create(
            public_access_token=uuid.uuid4().hex, deal=deal, version=1, status=sent, total_incl_vat=Decimal("1000")
        )
        QuoteItem.objects.create(quote=quote, imported_raw_name=f"Позиция {i}", quantity=2, unit="шт")
        contract = Contract.objects.create(
            deal=deal, quote=quote, number=f"CT-Q-{i}", status=pending, total_amount=Decimal("1000")
        )
        invoice = Invoice.objects.create(
            deal=deal,
            contract=contract,
            number=f"INV-Q-{i}",
            status=issued_invoice,
            sent_to_client_at=SENT_ON,
            issued_at=datetime.date.today(),
            total_incl_vat=Decimal("1000"),
        )
        Act.objects.create(
            sent_to_client_at=SENT_ON,
            deal=deal,
            contract=contract,
            invoice=invoice,
            number=f"ACT-Q-{i}",
            status=issued_act,
            total_amount=Decimal("1"),
        )
        won = Quote.objects.create(public_access_token=uuid.uuid4().hex, deal=deal, version=2, status=approved)
        item = QuoteItem.objects.create(quote=won, imported_raw_name=f"Поставка {i}", quantity=3, unit="м")
        DeliveryLine.objects.create(
            deal=deal, quote_item=item, line_no=1, title=f"Поставка {i}", quantity=3, unit="м", status="delivered"
        )


def count_queries(client) -> tuple[int, dict[str, int]]:
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(URL)
    assert response.status_code == 200
    shapes: dict[str, int] = {}
    for query in ctx.captured_queries:
        shape = re.sub(r"\d+", "N", query["sql"])[:160]
        shapes[shape] = shapes.get(shape, 0) + 1
    return len(ctx), shapes


def test_number_of_queries_does_not_grow_with_the_number_of_projects(
    portal_client, client_company, client_contact, isolation_data  # noqa: F811
):
    """`GET /home` идёт при каждом показе меню: запросов столько же при 2 проектах и при 12."""
    make_world_deals(client_company, client_contact, 2)
    count_queries(portal_client)  # первый запрос прогревает кэши (сессия, справочники): считаем со второго
    few, _ = count_queries(portal_client)
    make_world_deals(client_company, client_contact, 10)
    many, shapes = count_queries(portal_client)
    repeated = "\n".join(f"{n}x {sql}" for sql, n in sorted(shapes.items(), key=lambda x: -x[1]) if n > 3)
    assert many == few, f"{few} запросов при 2 проектах, {many} при 12; повторяются:\n{repeated}"


# ── Правила строк ───────────────────────────────────────────────────────────────────────────────────


def actions_of(client, kind=None):
    body = client.get(URL).json()
    return [a for a in body["actions"] if kind is None or a["kind"] == kind]


def work_of(client, kind=None):
    return [w for w in client.get(URL).json()["in_progress"] if kind is None or w["kind"] == kind]


def test_response_has_no_internal_deal_id(portal_client, isolation_data):  # noqa: F811
    body = portal_client.get(URL).json()
    assert body["actions"]
    assert all("deal_id" not in a for a in body["actions"])


def test_already_signed_contract_is_not_an_action(portal_client, isolation_data):  # noqa: F811
    contract = isolation_data["contract_a"]
    assert actions_of(portal_client, "contract_accept")
    Contract.objects.filter(pk=contract.pk).update(client_signed_at=timezone.now())
    assert not actions_of(portal_client, "contract_accept")


def test_contract_with_open_remark_waits_in_work_not_in_actions(portal_client, isolation_data):  # noqa: F811
    contract = isolation_data["contract_a"]
    remark = ContractRemark.objects.create(contract=contract, comment="Уточните срок оплаты", author_name="Тест")
    assert not actions_of(portal_client, "contract_accept")
    row = work_of(portal_client, "contract")[0]
    assert (row["id"], row["step"]) == (contract.pk, "contract_remark")

    ContractRemark.objects.filter(pk=remark.pk).update(resolution=ContractRemark.ACCEPTED)  # компания ответила
    assert actions_of(portal_client, "contract_accept")
    assert not work_of(portal_client, "contract")


@pytest.mark.parametrize("claimed", [None, "1000000.00"])
def test_invoice_with_proof_on_check_is_not_asked_again(portal_client, isolation_data, claimed):  # noqa: F811
    invoice = isolation_data["invoice_a"]
    PaymentConfirmation.objects.create(
        invoice=invoice, source=PaymentConfirmation.Source.CABINET, claimed_amount=claimed, file="proof.pdf"
    )
    assert not actions_of(portal_client, "invoice_pay")
    row = work_of(portal_client, "invoice")[0]
    assert (row["id"], row["step"]) == (invoice.pk, "proof_checking")


def test_partial_proof_leaves_the_rest_to_pay(portal_client, isolation_data):  # noqa: F811
    invoice = isolation_data["invoice_a"]
    PaymentConfirmation.objects.create(
        invoice=invoice, source=PaymentConfirmation.Source.CABINET, claimed_amount=Decimal("400000.00"), file="p.pdf"
    )
    action = actions_of(portal_client, "invoice_pay")[0]
    assert action["amount"]["amount"] == "600000.00"
    assert not work_of(portal_client, "invoice")


def test_confirmed_proof_does_not_hide_an_unpaid_invoice(portal_client, isolation_data):  # noqa: F811
    """Платёжка уже разобрана (не `PENDING`): деньги учёл счёт, на проверке ничего нет — остаток платит клиент."""
    invoice = isolation_data["invoice_a"]
    PaymentConfirmation.objects.create(
        invoice=invoice,
        source=PaymentConfirmation.Source.CABINET,
        claimed_amount=Decimal("1000000.00"),
        file="p.pdf",
        status=PaymentConfirmation.Status.CONFIRMED,
    )
    assert actions_of(portal_client, "invoice_pay")


def test_expired_quote_stays_on_the_home_as_work(portal_client, isolation_data):  # noqa: F811
    quote = isolation_data["quote_a"]
    Quote.objects.filter(deal=isolation_data["deal_a"], version=2).delete()  # версия 1 — последняя из видимых
    assert actions_of(portal_client, "quote_accept")
    Quote.objects.filter(pk=quote.pk).update(valid_until=timezone.localdate() - datetime.timedelta(days=2))
    assert not actions_of(portal_client, "quote_accept")
    row = work_of(portal_client, "quote")[0]
    assert (row["id"], row["step"]) == (quote.pk, "quote_expired")


@pytest.mark.parametrize("code", [ActStatusCode.SIGNED, ActStatusCode.DRAFT])
def test_accepted_or_returned_act_is_not_an_action(portal_client, isolation_data, code):  # noqa: F811
    act = isolation_data["act_a"]
    assert actions_of(portal_client, "act_accept")
    Act.objects.filter(pk=act.pk).update(status=status_of(ActStatus, code), rejection_reason="Не те позиции")
    assert not actions_of(portal_client, "act_accept")


def test_delivered_line_is_an_action_and_a_finished_project_is_not(portal_client, isolation_data):  # noqa: F811
    deal = isolation_data["deal_a"]
    Fulfillment.objects.filter(deal=deal).update(status=status_of(FulfillmentStatus, "DELIVERED"))  # склад отдал
    portal_client.get(URL)  # строки поставки рождаются и обновляются при чтении
    line = DeliveryLine.objects.filter(deal=deal).first()
    action = actions_of(portal_client, "delivery_accept")[0]
    assert (action["id"], action["subject"]) == (line.pk, line.title or action["subject"])
    assert action["quantity"] and "deal_id" not in action

    # проект выполнен: счёт оплачен, акт принят — приёмка строк ему не нужна
    Invoice.objects.filter(deal=deal).update(status=status_of(InvoiceStatus, InvoiceStatusCode.PAID))
    Act.objects.filter(deal=deal).update(status=status_of(ActStatus, ActStatusCode.SIGNED))
    Deal.objects.filter(pk=deal.pk).update(stage=status_of(DealStage, DealStageCode.CLOSED_WON))
    assert not actions_of(portal_client, "delivery_accept")


def test_partner_contract_is_not_asked_of_an_active_partner(
    portal_client, isolation_data, client_company  # noqa: F811
):  # noqa: F811
    PartnerApplication.objects.create(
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
    assert actions_of(portal_client, "partner_contract_accept")
    CompanyRelationship.objects.update_or_create(
        company=client_company, role=RelationshipRole.PARTNER, defaults={"status": "active"}
    )
    assert not actions_of(portal_client, "partner_contract_accept")


# ── «Ваш менеджер» ──────────────────────────────────────────────────────────────────────────────────


def user(email, **extra):
    return CustomUser.objects.create_user(
        email=email, username=email.split("@")[0], password="x", first_name=extra.pop("first", "Имя"), **extra
    )


def owns(company, person, crm_id=601):
    """`person` owns the client in CRM."""
    CrmUserMapping.objects.update_or_create(user=person, defaults={"crm_user_id": crm_id})
    CrmClientMapping.objects.update_or_create(
        company=company, defaults={"crm_client_id": crm_id, "owner_crm_user_id": crm_id}
    )


def test_contact_is_the_owner_of_this_client_only(portal_client, isolation_data, seller_company):  # noqa: F811
    foreign = join_own_company(user("alien@staff.example", first="Чужой"), seller_company)
    owns(isolation_data["deal_b"].company, foreign)
    assert portal_client.get(URL).json()["contact"] is None


def test_contact_is_the_owner_not_who_leads_the_project(portal_client, isolation_data, seller_company):  # noqa: F811
    owner = join_own_company(user("own@staff.example", first="Ответственный"), seller_company)
    lead = join_own_company(user("lead@staff.example", first="Ведущий"), seller_company)
    Deal.objects.filter(pk=isolation_data["deal_a"].pk).update(assigned_to=lead, manager=lead)
    owns(isolation_data["deal_a"].company, owner)
    assert portal_client.get(URL).json()["contact"]["name"].startswith("Ответственный")


@pytest.mark.parametrize(
    ("extra", "member"),
    [({"is_active": False}, True), ({"is_service": True}, True), ({}, False), (None, False)],
    ids=["disabled", "service", "not_a_member", "no_owner"],
)
def test_nobody_is_substituted_for_an_owner_who_cannot_act(
    portal_client, isolation_data, seller_company, extra, member  # noqa: F811
):
    lead = join_own_company(user("lead@staff.example", first="Ведущий"), seller_company)
    Deal.objects.filter(pk=isolation_data["deal_a"].pk).update(assigned_to=lead, manager=lead)
    if extra is not None:
        bad = user("bad@staff.example", first="Владелец", **extra)
        if member:
            join_own_company(bad, seller_company)
        owns(isolation_data["deal_a"].company, bad)
    assert portal_client.get(URL).json()["contact"] is None


# ── Непрочитанное от менеджера ──────────────────────────────────────────────────────────────────────


def manager_says(company, text="Уточните, пожалуйста, размер"):
    return PortalMessage.objects.create(company=company, direction=PortalMessage.DIRECTION_MANAGER, text=text)


def test_unread_manager_message_is_the_first_action_and_a_counter(
    portal_client, isolation_data, client_company  # noqa: F811
):  # noqa: F811
    body = portal_client.get(URL).json()
    assert body["unread"] == 0 and not actions_of(portal_client, "messages_unread")
    manager_says(client_company)
    manager_says(client_company, "И ещё вопрос")
    body = portal_client.get(URL).json()
    assert body["unread"] == 2
    assert body["actions"][0]["kind"] == "messages_unread" and body["actions"][0]["count"] == 2


def test_viewer_sees_the_counter_but_gets_no_message_action(
    readonly_portal_client, isolation_data, client_company  # noqa: F811
):  # noqa: F811
    manager_says(client_company)
    body = readonly_portal_client.get(URL).json()
    assert body["unread"] == 1 and body["actions"] == []


# ── Истёкшее КП не заслоняет настоящий статус проекта ───────────────────────────────────────────────


def expire(quote):
    Quote.objects.filter(pk=quote.pk).update(valid_until=timezone.localdate() - datetime.timedelta(days=3))


def set_stage(deal, code):
    Deal.objects.filter(pk=deal.pk).update(stage=status_of(DealStage, code))


def quiet(world, *, keep_invoice=False, approve_quote=False):
    """Оставить проект без чужих действий (договор подписан, акт снят, счёт оплачен), чтобы видна была его собственная строка."""
    deal = world["deal_a"]
    Act.objects.filter(deal=deal).delete()
    Contract.objects.filter(deal=deal).update(status=status_of(ContractStatus, ContractStatusCode.SIGNED))
    if not keep_invoice:
        Invoice.objects.filter(deal=deal).update(status=status_of(InvoiceStatus, InvoiceStatusCode.PAID))
    if approve_quote:
        Quote.objects.filter(deal=deal).update(status=status_of(QuoteStatus, QuoteStatusCode.APPROVED))


def request_row(client, deal):
    return [w for w in work_of(client, "request") if w["id"] == deal.pk]


def test_expired_quote_of_a_closed_deal_has_no_row(portal_client, isolation_data):  # noqa: F811
    """(a) Проект закрыт без продажи: истёкшее КП — не «ждём вас»."""
    expire(isolation_data["quote_a"])
    set_stage(isolation_data["deal_a"], DealStageCode.CLOSED_LOST)
    assert not work_of(portal_client, "quote")
    assert not actions_of(portal_client, "quote_accept")


def test_old_expired_version_does_not_hide_goods_on_the_way(portal_client, isolation_data):  # noqa: F811
    """(b) Продано по версии 2, груз в пути, версия 1 истекла: строка проекта — «В пути», а не «КП истекло»."""
    deal = isolation_data["deal_a"]
    quiet(isolation_data)
    expire(isolation_data["quote_a"])  # версия 1; версия 2 одобрена (мир сторожа)
    set_stage(deal, DealStageCode.CLOSED_WON)
    Fulfillment.objects.filter(deal=deal).update(status=status_of(FulfillmentStatus, "IN_TRANSIT"))
    assert not work_of(portal_client, "quote")
    row = request_row(portal_client, deal)[0]
    assert row["step"] == "delivery"


def test_old_expired_version_is_silent_while_the_new_one_waits_for_an_answer(
    portal_client, isolation_data  # noqa: F811
):  # noqa: F811
    """(c) Версия 1 истекла, версия 2 ждёт ответа: только действие по версии 2."""
    deal, old = isolation_data["deal_a"], isolation_data["quote_a"]
    expire(old)
    Quote.objects.filter(deal=deal, version=2).update(
        status=status_of(QuoteStatus, QuoteStatusCode.SENT),
        valid_until=timezone.localdate() + datetime.timedelta(days=9),
    )
    assert not work_of(portal_client, "quote")
    assert [a["number"] for a in actions_of(portal_client, "quote_accept")] != []
    assert old.pk not in {a["id"] for a in actions_of(portal_client, "quote_accept")}


def test_expired_quote_of_a_deal_back_in_calculation_shows_the_calculation(portal_client, isolation_data):  # noqa: F811
    """(d) Версия 1 истекла, проект вернулся на расчёт: «Считаем цену», а не «КП истекло»."""
    deal = isolation_data["deal_a"]
    quiet(isolation_data)
    Fulfillment.objects.filter(deal=deal).delete()  # на новом расчёте поставки ещё нет
    DeliveryLine.objects.filter(deal=deal).delete()
    Contract.objects.filter(deal=deal).update(status=status_of(ContractStatus, ContractStatusCode.DRAFT))
    expire(isolation_data["quote_a"])
    set_stage(deal, DealStageCode.CALCULATING)
    assert not work_of(portal_client, "quote")
    assert request_row(portal_client, deal)[0]["step"] == "preparing"


def test_delivery_on_the_way_stays_visible_while_an_invoice_proof_is_checked(
    portal_client, isolation_data  # noqa: F811
):  # noqa: F811
    deal = isolation_data["deal_a"]
    quiet(isolation_data, keep_invoice=True, approve_quote=True)
    set_stage(deal, DealStageCode.CLOSED_WON)
    Fulfillment.objects.filter(deal=deal).update(status=status_of(FulfillmentStatus, "IN_TRANSIT"))
    PaymentConfirmation.objects.create(
        invoice=isolation_data["invoice_a"], source=PaymentConfirmation.Source.CABINET, file="p.pdf"
    )
    assert work_of(portal_client, "invoice")
    assert request_row(portal_client, deal)[0]["step"] == "delivery"


# ── Мелочи правил ───────────────────────────────────────────────────────────────────────────────────


def test_unread_is_zero_and_no_action_when_the_messages_section_is_closed(
    isolation_data, client_company, client_contact  # noqa: F811
):  # noqa: F811
    from portal.services.home import build_home

    manager_says(client_company)
    modules = ["quotes", "invoices"]  # без «Сообщений»
    body = build_home(client_company, client_contact, modules)
    assert body["unread"] == 0
    assert all(a["kind"] != "messages_unread" for a in body["actions"])
    assert build_home(client_company, client_contact, [*modules, "messages"])["unread"] == 1


def test_contract_signed_by_client_is_not_an_action_even_without_the_signature_time(
    portal_client, isolation_data  # noqa: F811
):  # noqa: F811
    contract = isolation_data["contract_a"]
    Contract.objects.filter(pk=contract.pk).update(
        status=status_of(ContractStatus, ContractStatusCode.SIGNED), client_signed_at=None
    )
    assert not actions_of(portal_client, "contract_accept")


def proof(invoice, claimed, **extra):
    return PaymentConfirmation.objects.create(
        invoice=invoice, source=PaymentConfirmation.Source.CABINET, claimed_amount=claimed, file="p.pdf", **extra
    )


def pay(invoice, amount):
    payment = Payment.objects.create(invoice=invoice, amount=Decimal(amount), paid_at=datetime.date.today())
    Invoice.objects.filter(pk=invoice.pk).update(amount_paid=F("amount_paid") + Decimal(amount))
    return payment


def test_unlinked_later_payment_makes_the_amount_unknown_so_no_amount_is_asked(
    portal_client,
    isolation_data,  # noqa: F811
):
    """Платёжка A на 300 000, потом бухгалтер записал другой платёж на 200 000 без привязки: покрывает ли он A, неизвестно.
    Сумму не называем ни «остаток минус A» (клиент заплатит лишнее), ни «остаток» (недоплатит): только «платёжка на проверке».
    """
    invoice = isolation_data["invoice_a"]
    proof(invoice, Decimal("300000.00"))
    pay(invoice, "200000.00")
    assert not actions_of(portal_client, "invoice_pay")
    row = work_of(portal_client, "invoice")[0]
    assert (row["id"], row["step"]) == (invoice.pk, "proof_checking")


def test_payment_linked_to_another_proof_is_not_ambiguous(portal_client, isolation_data):  # noqa: F811
    """Платёж привязан к другой, уже подтверждённой платёжке: понятно, что A он не покрывает — вычитаем A как обычно."""
    invoice = isolation_data["invoice_a"]
    proof(invoice, Decimal("300000.00"))  # A, на проверке
    payment = pay(invoice, "200000.00")
    proof(
        invoice,
        Decimal("200000.00"),
        status=PaymentConfirmation.Status.CONFIRMED,
        payment=payment,
    )
    action = actions_of(portal_client, "invoice_pay")[0]
    assert action["amount"]["amount"] == "500000.00"  # 1 000 000 − 200 000 оплачено − 300 000 на проверке
    assert not work_of(portal_client, "invoice")


def test_payment_recorded_before_the_proof_does_not_make_it_ambiguous(portal_client, isolation_data):  # noqa: F811
    invoice = isolation_data["invoice_a"]
    pay(invoice, "200000.00")
    proof(invoice, Decimal("300000.00"))
    assert actions_of(portal_client, "invoice_pay")[0]["amount"]["amount"] == "500000.00"
