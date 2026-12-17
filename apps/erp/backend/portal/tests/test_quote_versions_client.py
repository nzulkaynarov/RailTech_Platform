"""QUOTE-V2-CLIENT: что клиент видит после «Отозвать и исправить» — отозванная версия остаётся в списке и открывается на
чтение; новая версия отправлена — старая «заменена» и ведёт к новой; срок строки и обозначение — те же, что в PDF."""

from __future__ import annotations

from decimal import Decimal

import pytest
from portal.tests.contract_world import _stage, make_quote

from core.models import Currency
from crm.constants import QuoteStatusCode
from crm.models import Deal, Quote, QuoteItem
from crm.services.documents.projection import client_projection_items

pytestmark = pytest.mark.django_db

API = "/api/portal/v1"


@pytest.fixture
def versions(client_company, client_contact, seller_company):
    uzs, _ = Currency.objects.get_or_create(code="UZS", defaults={"name": "Узбекский сум", "symbol": "so'm"})
    deal = Deal.objects.create(
        company=client_company, contact=client_contact, title="Поставка", stage=_stage("QUOTE_SENT")
    )
    v1 = make_quote(deal, 1, QuoteStatusCode.WITHDRAWN, uzs=uzs, seller_company=seller_company)
    return {"deal": deal, "uzs": uzs, "v1": v1, "seller": seller_company}


def _row(listing, quote):
    return next(row for row in listing if row["id"] == quote.pk)


def test_withdrawn_version_stays_in_the_list_and_opens_read_only(portal_client, versions):
    v1 = versions["v1"]
    listing = portal_client.get(f"{API}/quotes").json()
    row = _row(listing, v1)
    assert row["status"] == "withdrawn" and row["replaced_by"] is None

    page = portal_client.get(f"{API}/quotes/{v1.pk}")
    assert page.status_code == 200, "страница отозванной версии не должна отвечать «не найдена»"
    assert page.json()["status"] == "withdrawn" and page.json()["previous_version"] is None

    # решить по отозванной версии нельзя: ни принять, ни отклонить, ни написать
    assert portal_client.post(f"{API}/quotes/{v1.pk}/request-code").status_code == 409
    assert portal_client.post(f"{API}/quotes/{v1.pk}/reject", {"reason": "нет"}, format="json").status_code == 409
    assert portal_client.post(f"{API}/quotes/{v1.pk}/comments", {"text": "вопрос"}, format="json").status_code == 409


def test_after_v2_is_sent_v1_is_superseded_and_links_both_ways(portal_client, versions):
    v1 = versions["v1"]
    v2 = make_quote(versions["deal"], 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    row1 = _row(portal_client.get(f"{API}/quotes").json(), v1)
    assert row1["status"] == "superseded"
    assert row1["replaced_by"] == {"id": v2.pk, "version": 2}

    page1 = portal_client.get(f"{API}/quotes/{v1.pk}").json()
    assert page1["status"] == "superseded" and page1["replaced_by"] == {"id": v2.pk, "version": 2}
    page2 = portal_client.get(f"{API}/quotes/{v2.pk}").json()
    assert page2["status"] in ("sent", "viewed") and page2["previous_version"] == {"id": v1.pk, "version": 1}
    assert page2["replaced_by"] is None


def test_v2_not_sent_yet_does_not_supersede_v1(portal_client, versions):
    make_quote(versions["deal"], 2, QuoteStatusCode.DRAFT, uzs=versions["uzs"], sent=False)
    assert _row(portal_client.get(f"{API}/quotes").json(), versions["v1"])["status"] == "withdrawn"


def test_foreign_company_still_gets_404_for_a_withdrawn_version(other_portal_client, versions):
    assert other_portal_client.get(f"{API}/quotes/{versions['v1'].pk}").status_code == 404
    assert all(row["id"] != versions["v1"].pk for row in other_portal_client.get(f"{API}/quotes").json())


def test_withdrawn_without_a_link_is_not_listed(portal_client, versions):
    Quote.objects.filter(pk=versions["v1"].pk).update(public_access_token="")
    assert portal_client.get(f"{API}/quotes/{versions['v1'].pk}").status_code == 404


def test_withdrawn_version_is_not_a_client_document_and_not_a_deal_amount(portal_client, versions):
    """Остальные места портала по-прежнему берут `client_quotes_q`: отозванное предложение — не документ клиента."""
    from portal import projections

    v1 = versions["v1"]
    assert projections.client_quotes_visible(v1) is False
    assert not Quote.objects.filter(projections.client_quotes_q(), pk=v1.pk).exists()


# ── один срок и одно обозначение: PDF, публичная страница и Кабинет ───────────────────────────────────────────────


def _lines(portal_client, quote):
    return [line for line in portal_client.get(f"{API}/quotes/{quote.pk}").json()["lines"] if line["kind"] == "item"]


def test_cabinet_line_term_and_header_equal_the_pdf_rows(portal_client, versions):
    quote = make_quote(
        versions["deal"], 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"]
    )
    Quote.objects.filter(pk=quote.pk).update(delivery_lead_time_days=12)
    quote.refresh_from_db()
    pdf_rows = [row for row in client_projection_items(quote) if row["display_type"] == "ITEM"]
    cabinet = _lines(portal_client, quote)
    assert [row["lead_time_days"] for row in pdf_rows] == [line["lead_time_days"] for line in cabinet] == [12, 12]
    assert (
        portal_client.get(f"{API}/quotes/{quote.pk}").json()["delivery_days"]
        == quote.effective_delivery_lead_time_days
        == 12
    )


def test_line_designation_is_the_manufacturer_article_in_pdf_and_cabinet(portal_client, versions, client_company):
    from catalog.models import Category, Product

    product = Product.objects.create(
        name="Кабель", sku="GD-0042", category=Category.objects.create(name="К"), manufacturer_part_number="MPN-77"
    )
    quote = make_quote(
        versions["deal"], 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"], items=False
    )
    QuoteItem.objects.create(
        quote=quote,
        display_type="ITEM",
        product=product,
        quantity=1,
        unit="шт",
        frozen_base_price=Decimal("100"),
        position=1,
    )
    from crm.services.documents.projection import quote_line_designation

    row = next(r for r in client_projection_items(quote) if r["display_type"] == "ITEM")
    assert quote_line_designation(row) == "MPN-77"
    line = _lines(portal_client, quote)[0]
    assert line["description"] == "MPN-77", "в Кабинете тот же код, что в PDF; внутренний GD-… не подменяет его"
    assert "GD-0042" not in line["description"]


def test_withdrawn_version_of_a_closed_request_is_closed_for_the_client_not_waiting_for_a_new_version(
    portal_client, versions
):
    """Заявку закрыли, не дождавшись исправленной версии: «готовится новая версия» — неправда, для клиента «закрыто»."""
    deal = versions["deal"]
    Deal.objects.filter(pk=deal.pk).update(stage=_stage("CLOSED_LOST"))
    row = _row(portal_client.get(f"{API}/quotes").json(), versions["v1"])
    assert row["status"] == "closed"
    page = portal_client.get(f"{API}/quotes/{versions['v1'].pk}")
    assert page.status_code == 200 and page.json()["status"] == "closed"


def test_a_replaced_version_stays_superseded_even_when_the_request_is_closed(portal_client, versions):
    v2 = make_quote(versions["deal"], 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    Deal.objects.filter(pk=versions["deal"].pk).update(stage=_stage("CLOSED_LOST"))
    assert _row(portal_client.get(f"{API}/quotes").json(), versions["v1"])["status"] == "superseded"
    assert v2.pk


# ── письмо: «заменяет версию K» — только версия, которую клиент видел (то же правило, что «Версия K — заменена») ───────


def test_mail_replaces_the_version_the_client_saw(versions):
    from crm.tasks import _replaced_version_for_mail

    v2 = make_quote(versions["deal"], 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    assert _replaced_version_for_mail(v2) == 1


def test_mail_after_fixing_before_sending_does_not_claim_a_replacement(versions):
    """«Исправить» до отправки: клиент v1 не видел (ссылки нет) — письмо о первой версии, а не «заменяет версию 1»."""
    from crm.tasks import _replaced_version_for_mail

    deal = versions["deal"]
    Quote.objects.filter(pk=versions["v1"].pk).update(public_access_token="")
    v2 = make_quote(deal, 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    assert _replaced_version_for_mail(v2) is None


def test_mail_after_withdraw_revise_revise_names_the_last_version_the_client_saw(versions):
    """v1 отозвана → v2 исправлена, клиенту не отправлена, и сама отозвана без ссылки → v3: письмо «заменяет версию 1»,
    как и Кабинет, а не арифметика «версия 2»."""
    from crm.tasks import _replaced_version_for_mail

    deal = versions["deal"]
    make_quote(deal, 2, QuoteStatusCode.WITHDRAWN, uzs=versions["uzs"], sent=False, seller_company=versions["seller"])
    v3 = make_quote(deal, 3, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    assert _replaced_version_for_mail(v3) == 1


def _quote_list_queries(portal_client) -> int:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as captured:
        assert portal_client.get(f"{API}/quotes").status_code == 200
    return len(captured)


def test_quote_list_queries_do_not_grow_with_the_number_of_withdrawn_versions(
    portal_client, versions, client_company, client_contact
):
    """Статус и `replaced_by` строки считают замену один раз, а сделка и этап приходят вместе со строкой: число запросов
    одно и для одной отозванной версии, и для пяти (раньше росло на запись)."""
    make_quote(versions["deal"], 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    baseline = _quote_list_queries(portal_client)
    for index in range(4):
        deal = Deal.objects.create(
            company=client_company, contact=client_contact, title=f"Поставка {index}", stage=_stage("QUOTE_SENT")
        )
        make_quote(deal, 1, QuoteStatusCode.WITHDRAWN, uzs=versions["uzs"], seller_company=versions["seller"])
        make_quote(deal, 2, QuoteStatusCode.SENT, uzs=versions["uzs"], seller_company=versions["seller"])
    assert _quote_list_queries(portal_client) == baseline
