"""Проекты (D2-5): список и карточка «Все проекты» — шаг, статус для клиента, проблемы, действия по документам, доступ.

Читает сотрудник компании-владельца (любая роль: у ERP чтение открыто, `Permission` — это действия) и администратор;
покупатель и посторонний — 403 `PROJECT_STAFF_ONLY`. Доступные действия в карточке считает сервер: у менеджера и снабженца
их нет, у директора и бухгалтера — по статусу договора и акта. Ответы проверяются схемой OpenAPI.
"""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from integration.tests import world as w

from crm.constants import ActStatusCode as A
from crm.constants import ContractStatusCode as S
from crm.constants import DealStageCode, InvoiceStatusCode, QuoteStatusCode
from crm.models import ActivityLog
from crm.services import projects
from crm.tests.delivery_support import mark_delivered
from crm.tests.projects_world import api, collect_visas, contract_in, pw, send_token  # noqa: F401

pytestmark = pytest.mark.django_db

LIST = "/api/v1/crm/projects/"


def _card(user, deal_id):
    return api(user).get(f"{LIST}{deal_id}/")


def test_row_carries_the_request_number_next_to_the_project_number(pw):  # noqa: F811
    """NUM-TAILS: `number` — номер проекта (после принятия КП), `request_number` — номер заявки, он остаётся."""
    from sales.services import deal_numbers

    contract_in(pw, S.PENDING_CLIENT)
    pw.deal.refresh_from_db()
    expected = deal_numbers.request_number_of(pw.deal)
    deal_numbers.promote_to_project(pw.deal)
    pw.deal.refresh_from_db()
    assert pw.deal.number != expected
    row = api(pw.director).get(LIST).json()["results"][0]
    assert (row["number"], row["request_number"]) == (pw.deal.number, expected)
    card = _card(pw.director, pw.deal.id).json()
    assert card["request_number"] == expected


def test_list_shows_the_project_with_documents_and_client_status(pw):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    response = api(pw.director).get(LIST)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["count"] == 1
    row = body["results"][0]
    assert row["deal_id"] == pw.deal.id and row["title"] == "Поставка рельсов" and row["company_name"] == "ООО Клиент"
    assert row["step"] == "CONTRACT" and row["client_status"] == "contract_review"
    assert (
        row["documents"]["contract"]["status"] == "project" and row["documents"]["contract"]["sent_to_client"] is True
    )
    assert row["documents"]["quote"]["status"] == "accepted" and row["documents"]["invoice"] is None
    assert row["manager"]["name"] and row["problems"] == []


@pytest.mark.parametrize(
    ("status", "step", "client_status"),
    [
        (S.DRAFT, "CONTRACT", "contract_review"),
        (S.PENDING_CLIENT, "CONTRACT", "contract_review"),
        (S.PENDING_MANAGER, "CONTRACT", "contract_signing"),
        (S.ISSUED_EXTERNAL, "CONTRACT", "contract_signing"),
        (S.SIGNED, "PAYMENT", "fulfilling"),
    ],
)
def test_step_and_client_status_by_contract(pw, status, step, client_status):  # noqa: F811
    contract_in(pw, status)
    row = api(pw.manager).get(LIST).json()["results"][0]
    assert (row["step"], row["client_status"]) == (step, client_status)


def test_payment_step_waits_for_the_invoice_then_for_acceptance(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5000000", contract=contract)
    assert api(pw.manager).get(LIST).json()["results"][0]["client_status"] == "awaiting_payment"
    w.add_act(pw.deal, A.ISSUED, contract=contract, invoice=invoice)
    assert api(pw.manager).get(LIST).json()["results"][0]["client_status"] == "awaiting_acceptance"


def test_problems_are_derived_from_documents(pw):  # noqa: F811
    contract = contract_in(pw, S.REJECTED)
    assert api(pw.manager).get(LIST).json()["results"][0]["problems"] == ["contract_rejected"]
    contract.delete()
    c2 = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(
        pw.deal,
        InvoiceStatusCode.ISSUED,
        total="5",
        contract=c2,
        due=datetime.date.today() - datetime.timedelta(days=3),
    )
    w.add_act(pw.deal, A.DRAFT, contract=c2, invoice=invoice, rejection_reason="Опечатка")
    problems = api(pw.manager).get(LIST).json()["results"][0]["problems"]
    assert set(problems) == {"act_returned", "invoice_overdue"}
    assert api(pw.manager).get(LIST, {"problems": "true"}).json()["count"] == 1


def test_project_without_contract_is_a_problem(pw):  # noqa: F811
    assert api(pw.manager).get(LIST).json()["results"][0]["problems"] == ["no_contract"]


def test_filters_step_mine_q_and_deal_id(pw):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    other = w.make_deal(pw.client, DealStageCode.CLOSED_WON, title="Другой проект")
    other_quote = w.add_quote(other, 1, QuoteStatusCode.APPROVED, "100")
    w.add_contract(other, other_quote, S.SIGNED)
    lost = w.make_deal(pw.client, DealStageCode.CLOSED_LOST, title="Потерянная")  # noqa: F841
    client = api(pw.manager)
    assert client.get(LIST).json()["count"] == 2, "проигранная заявка — не проект"
    assert client.get(LIST, {"step": "PAYMENT"}).json()["results"][0]["deal_id"] == other.id
    assert client.get(LIST, {"mine": "true"}).json()["results"][0]["deal_id"] == pw.deal.id
    assert client.get(LIST, {"q": "Другой"}).json()["count"] == 1
    assert client.get(LIST, {"q": "ООО Клиент"}).json()["count"] == 2
    assert client.get(LIST, {"deal_id": other.id}).json()["count"] == 1
    # Номер сделки — от ERP, BFF его не составляет; найти проект можно по номеру с любым префиксом (год и NNN)
    other.refresh_from_db()
    row = client.get(LIST, {"number": other.number}).json()["results"]
    assert [r["deal_id"] for r in row] == [other.id] and row[0]["number"] == other.number
    year, seq = other.number_year, other.number_seq
    assert (
        client.get(LIST, {"number": f"ЗВ-{year}-{seq}"}).json()["count"] == 1
    ), "номер заявки находит проект: тот же год и NNN"
    assert client.get(LIST, {"q": other.number}).json()["count"] == 1
    assert client.get(LIST, {"number": "не номер"}).json()["count"] == 0
    assert client.get(LIST, {"step": "nonsense"}).json()["count"] == 2, "неизвестный шаг игнорируется"
    page = client.get(LIST, {"limit": 1, "offset": 1}).json()
    assert page["count"] == 2 and len(page["results"]) == 1


def test_ordering_uses_a_white_list_and_keeps_empty_values_last(pw):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    other = w.make_deal(pw.client, DealStageCode.CLOSED_WON, title="Другой проект")
    other_quote = w.add_quote(other, 1, QuoteStatusCode.APPROVED, "100")
    w.add_contract(other, other_quote, S.SIGNED)
    client = api(pw.manager)
    default = [r["deal_id"] for r in client.get(LIST).json()["results"]]
    assert sorted(default) == sorted([pw.deal.id, other.id])
    by_step = [r["step"] for r in client.get(LIST, {"ordering": "step"}).json()["results"]]
    assert by_step == ["CONTRACT", "PAYMENT"]
    by_step_desc = [r["step"] for r in client.get(LIST, {"ordering": "-step"}).json()["results"]]
    assert by_step_desc == ["PAYMENT", "CONTRACT"]
    # чужое поле не сортирует и не раскрывает данных: порядок остаётся прежним
    for field in ("company__name", "-created_at", "deal_id", "password", "number; drop"):
        assert [r["deal_id"] for r in client.get(LIST, {"ordering": field}).json()["results"]] == default
    # пустые значения — в конце при любом направлении
    rows = [{"number": "ПР-2", "due_date": None}, {"number": "ПР-1", "due_date": datetime.date(2026, 1, 1)}]
    assert [r["number"] for r in projects.sort_rows(rows, "due_date")] == ["ПР-1", "ПР-2"]
    assert [r["number"] for r in projects.sort_rows(rows, "-due_date")] == ["ПР-1", "ПР-2"]
    numbered = [{"number": "ПР-2026-1000", "deal_id": 1000}, {"number": "ПР-2026-999", "deal_id": 999}]
    assert [r["number"] for r in projects.sort_rows(numbered, "number")] == ["ПР-2026-999", "ПР-2026-1000"]
    assert projects.parse_ordering("-number") == ("number", True)
    assert projects.parse_ordering("deal_id") == ("", False)


def test_card_has_documents_history_and_actions_for_the_accountant(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, manager_signed_at=timezone.now())
    api(pw.accountant).post(f"/api/v1/crm/contracts/{contract.id}/mark-issued/", {"note": "Didox"}, format="json")
    response = _card(pw.accountant, pw.deal.id)
    assert response.status_code == 200, response.content
    card = response.json()
    assert card["contract"]["status"] == "issued_at_operator"
    assert card["contract"]["actions"] == ["reject", "attach_scan"]
    assert [h["code"] for h in card["contract"]["history"]] == ["contract.issued_external"]
    assert card["contract"]["history"][0]["actor_name"] and card["contract"]["history"][0]["document"] == "contract"
    assert card["quote"]["number"] == "" or card["quote"]["status"] == "accepted"
    assert card["can_create_contract"] is False and card["act"] is None and card["act_blocker"] == "no_invoice"
    # OUT-A2: наша подпись стоит — отметка «ждёт вашей подписи» ушла клиенту и записана поверх самого шага
    assert [e["code"] for e in card["journal"][:2]] == ["project.client_message_sent", "contract.issued_external"]


def test_card_actions_are_empty_for_read_only_roles(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    for user in (pw.manager, pw.supply):
        card = _card(user, pw.deal.id).json()
        assert card["contract"]["actions"] == [] and card["can_create_contract"] is False
        assert card["act_blocker"] == "forbidden"
    assert contract.id


def test_card_offers_to_create_the_contract_when_none_exists(pw):  # noqa: F811
    assert _card(pw.accountant, pw.deal.id).json()["can_create_contract"] is True
    assert _card(pw.manager, pw.deal.id).json()["can_create_contract"] is False
    assert _card(pw.accountant, pw.deal.id).json()["contract"] is None


def test_card_act_blocker_and_act_actions(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    assert _card(pw.accountant, pw.deal.id).json()["act_blocker"] == "no_invoice"
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    # СЦ-9: счёт есть, а товар не доставлен — блокер прежний (нет), но акт ждёт доставки; строка списка говорит то же.
    first = _card(pw.accountant, pw.deal.id).json()
    assert first["act_blocker"] is None and first["act_needs_delivery"] is True
    assert api(pw.manager).get(LIST).json()["results"][0]["act_needs_delivery"] is True
    mark_delivered(pw.deal)
    delivered = _card(pw.accountant, pw.deal.id).json()
    assert delivered["act_blocker"] is None and delivered["act_needs_delivery"] is False
    assert api(pw.manager).get(LIST).json()["results"][0]["act_needs_delivery"] is False
    act = w.add_act(pw.deal, A.ISSUED, contract=contract, invoice=invoice)
    card = _card(pw.accountant, pw.deal.id).json()
    assert card["act_blocker"] == "act_exists" and card["act"]["actions"] == ["attach_scan", "mark_accepted", "return"]
    assert card["invoices"][0]["status"] == "issued" and card["act"]["id"] == act.id


def test_card_has_the_fulfillment_read_only(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    w.add_fulfillment(pw.deal, "SHIPPED", expected_delivery_date=datetime.date(2026, 12, 1), carrier="Авиа")
    card = _card(pw.manager, pw.deal.id).json()
    assert card["fulfillment"]["status"] == "SHIPPED" and card["fulfillment"]["carrier"] == "Авиа"
    assert card["due_date"] == "2026-12-01"
    assert contract.id


def test_card_says_what_the_client_will_receive_before_each_action(pw):  # noqa: F811
    """OUT-A2: «Клиент получит» приходит в той карточке, которую экран уже читает; действия нет — `null`."""
    from parties.models import Contact

    Contact.objects.create(company=pw.client, name="Ш. Юсупов", can_act=True, email="y@client.test")
    contract = contract_in(pw, S.SIGNED)
    w.add_fulfillment(pw.deal, "SHIPPED", expected_delivery_date=datetime.date(2026, 12, 1))
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.ISSUED, total="5", contract=contract)
    mark_delivered(pw.deal)
    receives = _card(pw.accountant, pw.deal.id).json()["client_receives"]
    assert receives["issue_act"]["code"] == "act_issued" and receives["issue_act"]["attachment_pdf"] is True
    assert receives["mark_delivery"]["code"] == "delivery_status_changed"
    assert receives["change_delivery_term"]["code"] == "delivery_eta_changed"
    assert receives["send_contract"] is None and receives["decline_renewal"] is None
    act = w.add_act(pw.deal, A.ISSUED, contract=contract, invoice=invoice)
    assert (
        _card(pw.accountant, pw.deal.id).json()["client_receives"]["issue_act"] is None
    )  # акт уже выставлен, не перевыпуск
    assert act.id


def test_client_receives_for_sending_the_contract_is_the_letter_to_the_deal_contacts(pw):  # noqa: F811
    from parties.models import Contact
    from portal.services import doc_links

    from crm.services import projects

    Contact.objects.create(company=pw.client, name="Ш. Юсупов", can_act=True, email="y@client.test")
    contract = contract_in(pw, S.DRAFT)
    card = {"actions": ["send_to_client"], "term": None, "template": None, "remark": None}
    receives = projects._client_receives(pw.deal, pw.accountant, card, contract, None, None, False, [])
    sent = receives["send_contract"]
    assert sent["code"] == "letter.contract" and sent["attachment_pdf"] is True
    assert {row["address"] for row in sent["recipients"]} == {e for e, _ in doc_links.deal_recipients(pw.deal)}


def test_everyone_outside_the_staff_gets_403_and_not_found_hides_the_object(pw):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    for user in (pw.outsider, pw.stranger):
        assert api(user).get(LIST).status_code == 403
        assert api(user).get(f"{LIST}{pw.deal.id}/").status_code == 403
    from rest_framework.test import APIClient

    assert APIClient().get(LIST).status_code == 401
    assert _card(pw.director, 10**8).status_code == 404
    draft = w.make_deal(pw.client, DealStageCode.RFQ_OPEN)  # заявка, а не проект
    assert _card(pw.director, draft.id).status_code == 404
    assert api(pw.director).post(LIST, {}, format="json").status_code in (403, 405)


def test_admin_reads_and_acts_everywhere(pw):  # noqa: F811
    contract = contract_in(pw, S.DRAFT)
    assert api(pw.admin).get(LIST).json()["count"] == 1
    assert _card(pw.admin, pw.deal.id).json()["contract"]["actions"] == []  # Х-1: визы не собраны
    collect_visas(contract)
    assert _card(pw.admin, pw.deal.id).json()["contract"]["actions"] == ["send_to_client"]
    assert (
        api(pw.admin)
        .post(
            f"/api/v1/crm/contracts/{contract.id}/send-to-client/", {"send_token": send_token(contract)}, format="json"
        )
        .status_code
        == 200
    )


def test_list_runs_in_a_bounded_number_of_queries(pw):  # noqa: F811
    """Список не ходит в базу на каждую сделку: число запросов не растёт с числом проектов."""

    def build(n):
        for i in range(n):
            deal = w.make_deal(pw.client, DealStageCode.CLOSED_WON, title=f"Проект {i}")
            quote = w.add_quote(deal, 1, QuoteStatusCode.APPROVED, "100")
            contract = w.add_contract(deal, quote, S.SIGNED)
            invoice = w.add_invoice(deal, InvoiceStatusCode.ISSUED, total="100", contract=contract)
            w.add_act(deal, A.ISSUED, contract=contract, invoice=invoice)

    client = api(pw.director)
    build(2)
    client.get(LIST)  # прогрев кэшей прав и словарей
    with CaptureQueriesContext(connection) as few:
        client.get(LIST)
    build(10)
    with CaptureQueriesContext(connection) as many:
        client.get(LIST)
    assert len(many) <= len(few) + 4, (len(few), len(many))


def test_project_journal_lists_only_document_events(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    ActivityLog.objects.create(action="Что-то другое", event_code="deal.stage_changed", deal=pw.deal)
    agreed = {"channel": "phone", "counterparty_person": "Каримов А."}
    api(pw.accountant).post(f"/api/v1/crm/contracts/{contract.id}/client-agreed/", agreed, format="json")
    codes = [row["code"] for row in _card(pw.director, pw.deal.id).json()["journal"]]
    assert codes == ["contract.client_agreed"]


def test_done_project_reports_the_done_step(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    invoice = w.add_invoice(pw.deal, InvoiceStatusCode.PAID, total="5", paid="5", contract=contract)
    w.add_act(pw.deal, A.SIGNED, contract=contract, invoice=invoice)
    row = api(pw.manager).get(LIST, {"step": "DONE"}).json()["results"][0]
    assert row["step"] == "DONE" and row["client_status"] == "done"
    deal = projects.project_queryset().get(pk=pw.deal.pk)
    assert projects.project_is_done(deal)


def test_card_carries_the_do_not_work_mark_and_keeps_documents_in_work(pw):  # noqa: F811
    """Х-8: отметка компании — полоса в карточке; договор и КП в работе не отменяются."""
    from portal.desk.service_counterparty import clear_do_not_work, set_do_not_work

    contract_in(pw, S.PENDING_CLIENT)
    assert _card(pw.director, pw.deal.id).json()["do_not_work"] is None
    set_do_not_work(pw.deal.company, {"reason": "Спор по оплате"}, actor=pw.director)
    body = _card(pw.director, pw.deal.id).json()
    assert body["do_not_work"]["reason"] == "Спор по оплате" and body["do_not_work"]["set_by"]
    assert body["contract"]["status"] == "project" and body["quote"] is not None
    clear_do_not_work(pw.deal.company, actor=pw.director)
    assert _card(pw.director, pw.deal.id).json()["do_not_work"] is None


def test_card_says_what_the_deal_waits_for_before_and_after_our_signature(pw):  # noqa: F811
    """КОНТРАКТ-РОЛИ: клиент согласовал раньше нашей подписи — сделка ждёт визы/подпись, а не «отметить подписанным»."""
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    card = _card(pw.accountant, pw.deal.id).json()
    assert card["contract"]["signed_by_us"] is False
    assert card["contract"]["actions"] == ["reject"] and card["contract"]["signing_actions"] == []
    assert card["awaiting"]["waits_for"] == "request_signing"

    contract.manager_signed_at = timezone.now()
    contract.save(update_fields=["manager_signed_at"])
    card = _card(pw.accountant, pw.deal.id).json()
    assert card["contract"]["signed_by_us"] is True
    assert card["contract"]["actions"] == ["reject", "attach_scan"] and card["contract"]["signing_actions"] == [
        "mark_signed"
    ]
    assert card["awaiting"]["waits_for"] == "mark_signed"
    assert set(card["who_can"]) == {
        "request_signing",
        "mark_signed",
        "issue_act",
        "create_invoice",
        "mark_delivery",
        "supply",
    }
    assert all({"id", "name", "position"} == set(p) for key in card["who_can"] for p in card["who_can"][key])


def test_card_names_the_people_who_can_when_the_viewer_cannot(pw):  # noqa: F811
    contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    card = _card(pw.manager, pw.deal.id).json()
    assert card["contract"]["actions"] == [] and card["awaiting"]["waits_for"] == "mark_signed"
    assert (pw.accountant.get_full_name() or pw.accountant.get_username()) in [
        p["name"] for p in card["awaiting"]["who"]
    ]


def _accept_new_quote(pw):  # noqa: F811
    """Настоящий акцепт КП (как в кабинете): сделка в той же транзакции уходит в CONTRACT_SIGNED и становится проектом."""
    from crm.models import ContractStatus, DealStage, QuoteStatus
    from crm.services.quotes.lifecycle_accept import perform_quote_acceptance

    for model, codes in (
        (QuoteStatus, ("SENT", "APPROVED", "REJECTED")),
        (DealStage, (DealStageCode.QUOTE_SENT, DealStageCode.CONTRACT_SIGNED, DealStageCode.CALCULATING)),
        (ContractStatus, ("DRAFT", "PENDING_CLIENT", "CANCELLED")),
    ):
        for order, code in enumerate(codes):
            model.objects.get_or_create(code=code, defaults={"name": code, "sort_order": order})
    deal = w.make_deal(pw.client, DealStageCode.QUOTE_SENT, title="Принятое КП")
    deal.manager = pw.manager
    deal.save(update_fields=["manager"])
    quote = w.add_quote(deal, 1, QuoteStatusCode.SENT, "7000000")
    perform_quote_acceptance(quote.pk, contact_email="i@client.uz")
    deal.refresh_from_db()
    assert deal.stage.code == DealStageCode.CONTRACT_SIGNED
    return deal


def test_accepted_quote_of_a_working_company_is_in_the_managers_list_by_default(pw):  # noqa: F811
    """PROJ-VISIBLE: принято КП → проект в списке у менеджера (не админа) без всяких переключателей."""
    pw.deal.delete()
    deal = _accept_new_quote(pw)
    ids = [row["deal_id"] for row in api(pw.manager).get(LIST).json()["results"]]
    assert ids == [deal.id]


def test_accepted_quote_of_a_test_company_is_hidden_by_default_and_shown_with_test_all(pw):  # noqa: F811
    """PROJ-VISIBLE: у тестовой компании проект скрыт в списке (ТЕСТ-1), `?test=all` возвращает его с меткой, по номеру открывается."""
    from portal.desk import service_counterparty as counterparty

    pw.deal.delete()
    counterparty.set_test(pw.client, True, actor=pw.director)
    deal = _accept_new_quote(pw)
    manager = api(pw.manager)

    assert manager.get(LIST).json()["count"] == 0
    shown = manager.get(f"{LIST}?test=all").json()["results"]
    assert [(row["deal_id"], row.get("is_test")) for row in shown] == [(deal.id, True)]
    assert manager.get(f"{LIST}{deal.id}/").status_code == 200
