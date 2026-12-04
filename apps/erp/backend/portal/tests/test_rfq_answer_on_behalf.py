"""ПАРТНЁР-ЗА-1: ответ партнёра на запрос цен вносит сотрудник — с тем же результатом, что ответ из кабинета.

Правило владельца 2026-11-29: всё, что поставщик делает в кабинете, сотрудник может сделать за него; партнёр кабинетом
пользоваться не обязан. Один сценарий проходит двумя путями (кабинет и сотрудник) и даёт одни и те же строки ответа,
предложение, цены черновика заказа. Компании и адреса вымышленные.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from inventory.tests.support import ENGINEER, SUPPLY, api
from inventory.tests.support import staff as make_staff
from portal.tests.test_partner_orders_flow import in_days, make_order, make_rfq, post, today
from supply.models import OrderStatus, PriceRequestLine, PriceRequestStatus

from catalog.models import SupplierOffer
from catalog.offer_freshness import FRESH, freshness
from master_data.models import Currency

pytestmark = pytest.mark.django_db

STOCK = "/api/v1/stock/price-requests"


@pytest.fixture
def history(monkeypatch):
    """Метаданные pghistory, с которыми записаны цены (в тестовой базе контекст — заглушка, см. `conftest.py`)."""
    import contextlib

    import pghistory

    seen: list[dict] = []

    @contextlib.contextmanager
    def record(**metadata):
        seen.append(metadata)
        yield

    monkeypatch.setattr(pghistory, "context", record)
    return seen


@pytest.fixture
def buyer(partner_world):
    return make_staff(partner_world["own"], "buyer@staff.example", SUPPLY)


def _scenario(w, product):
    """Запрос из черновика заказа партнёру А: строка запроса привязана к строке черновика и к товару."""
    order = make_order(w["a"], status=OrderStatus.DRAFT)
    line = order.lines.get()
    line.unit_price = None
    line.save(update_fields=["unit_price"])
    rfq = make_rfq(w["a"])
    rfq.supplier_order = order
    rfq.save(update_fields=["supplier_order"])
    row = PriceRequestLine.objects.create(
        request=rfq, order_line=line, product=product, name=line.name, quantity=line.quantity, unit=line.unit
    )
    return order, line, rfq, row


def _source(**extra):
    return {"channel": "phone", "from_name": "Иванов И.", "occurred_on": today().isoformat(), **extra}


def _on_behalf(client, rfq, body):
    return client.post(f"{STOCK}/{rfq.pk}/answer-on-behalf/", body, format="json")


def _outcome(order, line, rfq, row, product, supplier):
    for obj in (order, line, rfq, row):
        obj.refresh_from_db()
    offer = SupplierOffer.objects.get(product=product, supplier=supplier)
    return {
        "row": (
            row.answer_price,
            row.answer_lead_days,
            row.answer_availability,
            row.answer_analogue,
            row.answer_no_offer,
        ),
        "request": (rfq.status, rfq.answered_at is not None, rfq.answer_note, rfq.answer_currency.code),
        "offer": (
            offer.base_price,
            offer.currency.code,
            offer.source,
            offer.valid_until,
            offer.confirmed_at is not None,
        ),
        "draft": (line.unit_price, order.currency.code),
        "log": list(order.log.filter(kind="edited").values_list("detail", flat=True)),
    }


def test_cabinet_and_staff_paths_give_the_same_result(partner_world, buyer):
    """Один и тот же ответ: строка запроса, предложение поставщика, цена черновика заказа — без различий."""
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    until = today() + timedelta(days=30)
    by_cabinet = _scenario(w, w["cards"]["draft"])
    by_staff = _scenario(w, w["cards"]["published"])
    common = {"currency": "USD", "valid_until": until.isoformat(), "answer_note": "Цена на партию"}

    own = post(
        w["client_a"],
        f"price-requests/{by_cabinet[2].pk}/respond",
        {**common, "lines": [{"id": by_cabinet[3].pk, "unit_price": "77.50"}]},
    )
    behalf = _on_behalf(
        api(buyer),
        by_staff[2],
        {
            "note": "Цена на партию",
            "currency": "USD",
            "valid_until": until.isoformat(),
            "lines": [{"id": by_staff[3].pk, "unit_price": "77.50"}],
            **_source(),
        },
    )

    assert own.status_code == 200 and behalf.status_code == 200, behalf.json()
    assert _outcome(*by_cabinet, w["cards"]["draft"], w["a"]) == _outcome(*by_staff, w["cards"]["published"], w["a"])
    offer = SupplierOffer.objects.get(product=w["cards"]["published"], supplier=w["a"])
    assert freshness(offer, today=today(), now=offer.confirmed_at, confirm_days=30) == FRESH


def test_staff_answer_is_marked_on_behalf_and_keeps_partner_fields_null(partner_world, buyer, history):
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    product = w["cards"]["published"]
    _order, _line, rfq, row = _scenario(w, product)
    body = {"currency": "USD", "lines": [{"id": row.pk, "unit_price": "10.00"}], **_source(from_name="Отдел продаж")}

    response = _on_behalf(api(buyer), rfq, body)

    assert response.status_code == 200, response.json()
    source = response.json()["answer_source"]
    assert (source["channel"], source["from_name"], source["occurred_on"]) == (
        "phone",
        "Отдел продаж",
        today().isoformat(),
    )
    assert source["recorded_by_name"]
    rfq.refresh_from_db()
    assert rfq.answered_by_id is None and rfq.answered_on_behalf_by_id == buyer.pk
    offer = SupplierOffer.objects.get(product=product, supplier=w["a"])
    assert offer.confirmed_by_contact_id is None, "автор-контакт — только у ответа самого партнёра"
    (metadata,) = history
    assert metadata["user"] == buyer.pk and metadata["on_behalf"] is True and metadata["channel"] == "phone"
    assert "contact" not in metadata
    # партнёр в кабинете видит ответ своим, а не внутренней отметкой сотрудника
    detail = w["client_a"].get(f"/api/portal/v1/partner/price-requests/{rfq.pk}").json()
    assert detail["status"] == "answered" and detail["lines"][0]["answer_price"] == "10.00"


def test_partner_with_cabinet_access_does_not_block_the_staff_path(partner_world, buyer):
    """У партнёра есть доступ в кабинет и он ничего не ответил — сотрудник отвечает за него; повтор из кабинета — отказ."""
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    _order, _line, rfq, row = _scenario(w, w["cards"]["published"])
    assert w["client_a"].get(f"/api/portal/v1/partner/price-requests/{rfq.pk}").status_code == 200

    body = {"currency": "USD", "lines": [{"id": row.pk, "unit_price": "10.00"}], **_source()}
    assert _on_behalf(api(buyer), rfq, body).status_code == 200
    assert post(w["client_a"], f"price-requests/{rfq.pk}/respond", {"answer_note": "Ещё раз"}).status_code == 409
    assert _on_behalf(api(buyer), rfq, body).json()["detail"] == "ALREADY_ANSWERED"


def test_analogue_and_no_offer_do_not_price_the_requested_product(partner_world, buyer):
    """Цена на аналог остаётся в строке ответа: предложение запрошенного товара и черновик заказа не меняются."""
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    product = w["cards"]["published"]
    order, line, rfq, row = _scenario(w, product)
    before = SupplierOffer.objects.get(product=product, supplier=w["a"]).base_price
    other = PriceRequestLine.objects.create(request=rfq, name="Гайка", quantity=5, unit="шт")
    rows = [
        {
            "id": row.pk,
            "unit_price": "99.00",
            "analogue": "Болт А-9 аналог",
            "availability": "to_order",
            "lead_days": 14,
        },
        {"id": other.pk, "no_offer": True},
    ]

    response = _on_behalf(api(buyer), rfq, {"currency": "USD", "lines": rows, **_source()})

    assert response.status_code == 200, response.json()
    row.refresh_from_db()
    other.refresh_from_db()
    line.refresh_from_db()
    assert (row.answer_price, row.answer_analogue, row.answer_availability, row.answer_lead_days) == (
        Decimal("99.00"),
        "Болт А-9 аналог",
        "to_order",
        14,
    )
    assert other.answer_no_offer is True and other.answer_price is None
    assert SupplierOffer.objects.get(product=product, supplier=w["a"]).base_price == before
    assert line.unit_price is None


@pytest.mark.parametrize(
    "patch",
    [
        {"channel": "pigeon"},
        {"from_name": "  "},
        {"occurred_on": in_days(2)},
        {"lines": []},
        {"valid_until": "2000-01-01"},
        {"currency": None},  # цена без валюты
        {"lines": [{"id": 0, "unit_price": "5.00", "no_offer": True}]},  # «нет предложения» с ценой
        {"lines": [{"id": 999_999, "unit_price": "5.00"}]},  # строка не этого запроса
    ],
)
def test_bad_staff_answer_changes_nothing(partner_world, buyer, patch):
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    product = w["cards"]["published"]
    _order, _line, rfq, row = _scenario(w, product)
    before = SupplierOffer.objects.get(product=product, supplier=w["a"]).base_price
    body = {"currency": "USD", "lines": [{"id": row.pk, "unit_price": "5.00"}], **_source(), **patch}
    if body["lines"] and body["lines"][0]["id"] == 0:
        body["lines"][0]["id"] = row.pk
    if body["currency"] is None:
        del body["currency"]

    response = _on_behalf(api(buyer), rfq, body)

    assert response.status_code in (400, 422), response.json()
    rfq.refresh_from_db()
    assert rfq.answered_at is None and rfq.answered_on_behalf_by_id is None
    assert SupplierOffer.objects.get(product=product, supplier=w["a"]).base_price == before


def test_rights(partner_world, buyer):
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    _order, _line, rfq, row = _scenario(w, w["cards"]["published"])
    body = {"currency": "USD", "lines": [{"id": row.pk, "unit_price": "5.00"}], **_source()}
    reader = make_staff(w["own"], "reader@staff.example", ["deal.read", "catalog.read"])
    engineer = make_staff(w["own"], "engineer@staff.example", ENGINEER)  # снабжение без цен поставщиков

    assert _on_behalf(api(reader), rfq, body).status_code == 403
    assert _on_behalf(api(engineer), rfq, body).json()["detail"] == "PRICES_FORBIDDEN"
    assert _on_behalf(api(engineer), rfq, {"lines": [{"id": row.pk, "no_offer": True}], **_source()}).status_code == 200
    rfq.refresh_from_db()
    assert rfq.answered_on_behalf_by_id == engineer.pk


def test_unsent_request_can_be_answered_by_staff(partner_world, buyer):
    """Письмо не ушло, а партнёр ответил по телефону: сотрудник вносит ответ, статус письма остаётся «не отправлен»."""
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    rfq = make_rfq(w["a"], status=PriceRequestStatus.FAILED)
    row = PriceRequestLine.objects.create(request=rfq, name="Болт", quantity=1, unit="шт")
    body = {"currency": "USD", "lines": [{"id": row.pk, "unit_price": "5.00"}], **_source()}
    response = _on_behalf(api(buyer), rfq, body)
    assert response.status_code == 200, response.json()
    rfq.refresh_from_db()
    assert rfq.status == PriceRequestStatus.FAILED and rfq.answered_at is not None
    assert rfq.answered_on_behalf_by_id == buyer.pk
    assert _on_behalf(api(buyer), rfq, body).json()["detail"] == "ALREADY_ANSWERED"


def test_journal_hides_answer_prices_without_the_price_right(partner_world, buyer):
    w = partner_world
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD"})
    _order, _line, rfq, row = _scenario(w, w["cards"]["published"])
    _on_behalf(api(buyer), rfq, {"currency": "USD", "lines": [{"id": row.pk, "unit_price": "5.00"}], **_source()})
    reader = make_staff(w["own"], "reader@staff.example", ["deal.read", "catalog.read"])

    own = api(buyer).get(f"{STOCK}/").json()["results"][0]["lines"][0]
    foreign = api(reader).get(f"{STOCK}/").json()["results"][0]["lines"][0]

    assert own["answer_price"] == "5.00" and foreign["answer_price"] is None


# ── подтверждение актуальности цен за партнёра ───────────────────────────────────────────────────────────────────────


def _confirm(client, w, body):
    return client.post(f"/api/v1/catalog/suppliers/{w['a'].pk}/offers/confirm/", body, format="json")


def test_confirmation_on_behalf_refreshes_prices_like_the_cabinet(partner_world, buyer, history):
    w = partner_world
    offers = w["offers"]
    SupplierOffer.objects.filter(pk=offers["draft"].pk).update(confirmed_at=None)

    response = _confirm(api(buyer), w, {"offer_ids": [offers["draft"].pk], **_source()})

    assert response.status_code == 200, response.json()
    assert response.json() == {"confirmed": 1, "expired": 0}
    offers["draft"].refresh_from_db()
    offers["published"].refresh_from_db()
    assert offers["draft"].confirmed_at is not None and offers["draft"].confirmed_by_contact_id is None
    assert offers["published"].confirmed_at is None, "невыбранная цена не тронута"
    (metadata,) = history
    assert metadata["user"] == buyer.pk and metadata["on_behalf"] is True and metadata["from"] == "Иванов И."


def test_confirmation_of_all_skips_expired_prices_and_needs_rights(partner_world, buyer):
    w = partner_world
    SupplierOffer.objects.filter(pk=w["offers"]["shared"].pk).update(valid_until=today() - timedelta(days=1))

    assert _confirm(api(make_staff(w["own"], "reader@staff.example", [])), w, _source()).status_code == 403
    assert _confirm(api(make_staff(w["own"], "engineer@staff.example", ENGINEER)), w, _source()).status_code == 403
    response = _confirm(api(buyer), w, _source())

    assert response.status_code == 200 and response.json()["expired"] == 1
    w["offers"]["shared"].refresh_from_db()
    assert w["offers"]["shared"].confirmed_at is None


def test_confirmation_refuses_a_foreign_offer(partner_world, buyer):
    w = partner_world
    response = _confirm(api(buyer), w, {"offer_ids": [w["offers"]["b_only"].pk], **_source()})
    assert response.status_code == 400
    w["offers"]["b_only"].refresh_from_db()
    assert w["offers"]["b_only"].confirmed_at is None
