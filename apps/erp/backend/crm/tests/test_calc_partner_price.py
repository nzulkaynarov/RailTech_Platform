"""РАСЧ-1: закупка строки расчёта берёт цену партнёра, клиентская цена — закупка + наценка по умолчанию.

Правило: самая низкая действующая цена партнёра (сравнение по курсу), цена в валюте строки после перевода; истёкшая
цена молча не берётся — «запросить цену»; другую цену из короткого списка выбирает человек; закупку, введённую руками,
источник не подписывает.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from accounts.models import Company, CompanyType
from catalog.models import Product, SupplierOffer
from core.models import ExchangeRate
from crm.models import Quote, QuoteItem
from crm.tests.test_calc import _api, _url
from crm.tests.test_calc import world as calc_world  # noqa: F401  (фикстура world для этого модуля)
from master_data.models import Currency

pytestmark = pytest.mark.django_db


def _vendor(name, inn):
    vendor = Company.objects.create(name=name, inn=inn)
    vendor.types.add(CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier"})[0])
    return vendor


@pytest.fixture
def prices(calc_world):  # noqa: F811
    world = calc_world
    usd = Currency.objects.get_or_create(code="USD", defaults={"name": "Доллар", "sort_order": 20})[0]
    uzs = Currency.objects.get(code="UZS")
    ExchangeRate.objects.create(
        currency=usd,
        rate_to_uzs=Decimal("12000"),
        rate_date=timezone.localdate(),
        source="CBU",
    )
    product = Product.objects.create(name="Крепление рельсовое КБ-65", manufacturer_part_number="КБ-65")
    a, b, c = (_vendor(f"ООО Партнёр {n}", f"770000030{n}") for n in "123")
    # A: 100 млн сум; B: 7000 USD = 84 млн сум (дешевле, чужая валюта); C: 50 млн, но срок истёк.
    SupplierOffer.objects.create(product=product, supplier=a, base_price=Decimal("100000000"), currency=uzs)
    SupplierOffer.objects.create(
        product=product,
        supplier=b,
        base_price=Decimal("7000"),
        currency=usd,
        valid_until=timezone.localdate() + timedelta(days=30),
    )
    SupplierOffer.objects.create(
        product=product,
        supplier=c,
        base_price=Decimal("50000000"),
        currency=uzs,
        valid_until=timezone.localdate() - timedelta(days=1),
    )
    return {**world, "product": product, "usd": usd, "uzs": uzs, "a": a, "b": b, "c": c}


def _add(world, **row):
    _api(world["supply"]).post(_url(world, "start/"))
    response = _api(world["supply"]).post(_url(world, "lines/"), {"lines": [row]}, format="json")
    assert response.status_code == 201, response.json()
    return response.json()["lines"][-1]


def test_cheapest_valid_price_wins_in_its_own_currency_and_expired_is_ignored(prices):
    line = _add(prices, product_id=prices["product"].pk, quantity=2)
    assert line["purchase_price"] == "7000.00" and line["purchase_currency"] == "USD"
    source = line["partner_price"]["source"]
    assert source["supplier"] == "ООО Партнёр 2" and source["freshness"] == "ok"
    assert source["valid_until"] == (timezone.localdate() + timedelta(days=30)).isoformat()
    options = line["partner_price"]["options"]
    assert [o["supplier"] for o in options] == ["ООО Партнёр 2", "ООО Партнёр 1"], "истёкшая цена не в списке"
    assert line["partner_price"]["can_request"] is False and line["partner_price"]["expired"] is None


def test_price_is_converted_to_the_quote_cost_currency(prices):
    _api(prices["supply"]).post(_url(prices, "start/"))
    Quote.objects.filter(deal=prices["deal"]).update(cost_currency_default=prices["uzs"])
    line = _add(prices, product_id=prices["product"].pk)
    assert line["purchase_price"] == "84000000.00" and line["purchase_currency"] == "UZS"
    assert line["partner_price"]["source"]["price"] == "84000000.00"


def test_only_expired_price_is_never_used_silently(prices):
    SupplierOffer.objects.filter(supplier__in=[prices["a"], prices["b"]]).delete()
    line = _add(prices, product_id=prices["product"].pk)
    assert line["purchase_price"] == "0.00"
    part = line["partner_price"]
    assert part["source"] is None and part["options"] == [] and part["can_request"] is True
    assert part["expired"] == {
        "supplier": "ООО Партнёр 3",
        "valid_until": (timezone.localdate() - timedelta(days=1)).isoformat(),
    }


def test_price_without_exchange_rate_is_skipped_not_guessed(prices):
    ExchangeRate.objects.all().delete()
    line = _add(prices, product_id=prices["product"].pk)
    assert line["purchase_price"] == "100000000.00" and line["purchase_currency"] == "UZS"
    assert [o["supplier"] for o in line["partner_price"]["options"]] == ["ООО Партнёр 1"]


def test_line_matched_to_catalog_card_later_gets_the_partner_price(prices):
    line = _add(prices, name="Крепление для рельса", quantity=1)
    assert line["purchase_price"] == "0.00" and line["partner_price"]["can_request"] is True
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"product_id": prices["product"].pk},
        format="json",
    )
    assert response.status_code == 200, response.json()
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["purchase_price"] == "7000.00" and matched["partner_price"]["source"]["supplier"] == "ООО Партнёр 2"


def test_user_picks_another_partner_and_expired_one_is_refused(prices):
    line = _add(prices, product_id=prices["product"].pk)
    other = next(o for o in line["partner_price"]["options"] if not o["chosen"])
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"offer_id": other["offer_id"]},
        format="json",
    )
    assert response.status_code == 200, response.json()
    picked = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert picked["purchase_price"] == "8333.33" and picked["partner_price"]["source"]["supplier"] == "ООО Партнёр 1"
    expired = SupplierOffer.objects.get(supplier=prices["c"])
    denied = _api(prices["supply"]).patch(_url(prices, f"lines/{line['id']}/"), {"offer_id": expired.pk}, format="json")
    assert denied.status_code == 409 and denied.json()["detail"] == "OFFER_NOT_AVAILABLE"


def test_manual_purchase_price_drops_the_partner_source(prices):
    line = _add(prices, product_id=prices["product"].pk)
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"), {"purchase_price": "6500"}, format="json"
    )
    edited = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert edited["purchase_price"] == "6500.00" and edited["partner_price"]["source"] is None
    assert len(edited["partner_price"]["options"]) == 2 and edited["partner_price"]["can_request"] is False


def test_manual_purchase_price_keeps_the_chosen_supplier_of_the_line(prices):
    from crm.services.calculation import line_supplier_offer

    line = _add(prices, product_id=prices["product"].pk)  # по умолчанию — Партнёр 2 (дешевле)
    chosen = SupplierOffer.objects.get(supplier=prices["a"])
    url = _url(prices, f"lines/{line['id']}/")
    assert _api(prices["supply"]).patch(url, {"offer_id": chosen.pk}, format="json").status_code == 200
    response = _api(prices["supply"]).patch(url, {"purchase_price": "8000"}, format="json")
    edited = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert edited["purchase_price"] == "8000.00" and edited["partner_price"]["source"] is None
    item = QuoteItem.objects.get(pk=line["id"])
    assert item.offer_id == chosen.pk
    assert line_supplier_offer(item).supplier_id == prices["a"].pk  # поставщик строки и черновика заказа — выбранный


def test_partner_source_survives_exchange_rate_change(prices):
    _api(prices["supply"]).post(_url(prices, "start/"))
    Quote.objects.filter(deal=prices["deal"]).update(cost_currency_default=prices["uzs"])
    line = _add(prices, product_id=prices["product"].pk)
    assert line["purchase_price"] == "84000000.00"
    ExchangeRate.objects.filter(currency=prices["usd"]).update(rate_to_uzs=Decimal("12050"))
    response = _api(prices["supply"]).get(_url(prices, ""))
    assert response.status_code == 200, response.json()
    again = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    part = again["partner_price"]
    assert part["source"] is not None and part["source"]["supplier"] == "ООО Партнёр 2"
    assert [o["chosen"] for o in part["options"]] == [True, False] and part["can_request"] is False


def test_client_price_is_cost_over_one_minus_target_margin(prices):
    """РАСЧ-3: цену ставит целевая маржа («Продажи»), а не наценка по умолчанию; подробности — test_calc_margin_price."""
    line = _add(prices, product_id=prices["product"].pk)
    item = QuoteItem.objects.get(pk=line["id"])
    assert item.final_price_excl_vat == Decimal("112000000.00"), "84 000 000 / (1 − 25 %), шаг 1 000 уже ровный"
    assert line["margin_pct"] == "25.0" and line["price_mode"] == "margin"
    assert Decimal(line["client_price"]) > Decimal(line["cost"])


def test_configured_default_margin_is_used(prices):
    settings_row = prices["seller"].settings
    settings_row.default_margin_percent = Decimal("12.50")
    settings_row.save()
    _add(prices, product_id=prices["product"].pk)
    assert Quote.objects.get(deal=prices["deal"]).margin_percent == Decimal("12.50")


def test_delivery_term_is_taken_from_the_chosen_partner_price(prices):
    SupplierOffer.objects.filter(supplier=prices["b"]).update(order_lead_time_days=14, in_stock_lead_time_days=0)
    line = _add(prices, product_id=prices["product"].pk)
    assert line["partner_price"]["source"]["supplier"] == "ООО Партнёр 2"
    assert line["lead_days"] == 14


def test_margin_below_threshold_is_flagged_on_line_and_totals_but_does_not_block(
    prices,
):
    settings_row = prices["seller"].settings
    settings_row.target_margin_percent = Decimal("10.00")
    settings_row.min_margin_percent = Decimal("12.00")
    settings_row.save()
    line = _add(prices, product_id=prices["product"].pk)
    assert line["margin_below"] is True and line["margin_pct"] == "10.0", "маржа на цену, не наценка на себестоимость"
    assert line["markup_pct"] == "11.1"
    sheet = _api(prices["supply"]).get(_url(prices, "")).json()
    assert (
        sheet["totals"]["margin_below"] is True and sheet["totals"]["threshold_pct"] == "15.0"
    ), "порог — из задания резолюции"
    assert sheet["ready"]["blocker"] != "margin_below", "предупреждение не запрещает «Расчёт готов»"


def test_margin_at_default_is_not_flagged(prices):
    settings_row = prices["seller"].settings
    settings_row.target_margin_percent = Decimal("30.00")
    settings_row.min_margin_percent = Decimal("12.00")
    settings_row.save()
    line = _add(prices, product_id=prices["product"].pk)
    assert line["margin_below"] is False


def test_cheapest_supplier_is_compared_in_soums_not_by_the_raw_number(prices):
    """7 000 USD (84 млн сум) числом меньше 50 млн сум, но дороже: строка и блок поставщика называют одного партнёра и одну цену."""
    SupplierOffer.objects.filter(supplier=prices["c"]).update(valid_until=None)  # 50 млн сум, снова действует
    line = _add(prices, product_id=prices["product"].pk)
    assert line["partner_price"]["source"]["supplier"] == "ООО Партнёр 3"
    assert line["purchase_price"] == "50000000.00" and line["purchase_currency"] == "UZS"
    assert line["supplier"]["name"] == "ООО Партнёр 3"
    assert line["supplier"]["offer_price"] == "50000000.00" and line["supplier"]["offer_currency"] == "UZS"
    # закупка введена руками — источник не подписан, но блок поставщика по-прежнему берёт честно самую низкую цену в сумах
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"), {"purchase_price": "123"}, format="json"
    )
    edited = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert edited["supplier"]["name"] == "ООО Партнёр 3"


def test_answer_to_an_unsent_request_gives_the_calc_line_the_partner_price_and_term(
    prices,
):
    """Письмо не ушло, партнёр ответил по телефону: сотрудник вносит ответ, и в строке расчёта — цена партнёра, а срок партнёра сохранён в строке запроса."""
    from inventory.tests.support import SUPPLY, api
    from inventory.tests.support import staff as make_staff
    from supply.models import PriceRequest, PriceRequestLine, PriceRequestStatus

    SupplierOffer.objects.all().delete()
    line = _add(prices, product_id=prices["product"].pk)
    assert line["partner_price"]["source"] is None and line["partner_price"]["can_request"] is True
    request = PriceRequest.objects.create(
        supplier=prices["a"],
        to_email="sales@plant.example",
        subject="Запрос цен",
        status=PriceRequestStatus.FAILED,
        deal=prices["deal"],
    )
    row = PriceRequestLine.objects.create(
        request=request,
        product=prices["product"],
        name="Крепление",
        quantity=1,
        unit="шт",
    )
    buyer = make_staff(prices["seller"], "buyer@staff.example", SUPPLY)
    response = api(buyer).post(
        f"/api/v1/stock/price-requests/{request.pk}/answer-on-behalf/",
        {
            "currency": "UZS",
            "valid_until": (timezone.localdate() + timedelta(days=30)).isoformat(),
            "lines": [{"id": row.pk, "unit_price": "90000000", "lead_days": 21}],
            "channel": "phone",
            "from_name": "Иванов И.",
            "occurred_on": timezone.localdate().isoformat(),
        },
        format="json",
    )
    assert response.status_code == 200, response.json()
    request.refresh_from_db()
    assert request.status == PriceRequestStatus.FAILED and request.answered_at is not None
    found = _add(prices, product_id=prices["product"].pk)
    assert found["partner_price"]["source"]["supplier"] == "ООО Партнёр 1"
    assert found["purchase_price"] == "90000000.00"
    row.refresh_from_db()
    assert (row.answer_price, row.answer_lead_days) == (Decimal("90000000.00"), 21), "срок партнёра сохранён в запросе"


# --- ЦЕНА-ОТВЕТ: ответ партнёра на запрос цены сам ложится в закупку строки ---------------------------------------------


def _ask_and_answer(
    world,
    vendor,
    item_id,
    *,
    price=None,
    currency="UZS",
    no_offer=False,
    product=None,
    valid_until=None,
    lead_days=14,
):
    """Запрос цены по строке расчёта и ответ сотрудника за партнёра (письмо не ушло — «Не отправлен»)."""
    from inventory.tests.support import SUPPLY, api
    from inventory.tests.support import staff as make_staff
    from supply.models import PriceRequest, PriceRequestLine, PriceRequestStatus

    request = PriceRequest.objects.create(
        supplier=vendor,
        to_email="sales@plant.example",
        subject="Запрос цен",
        status=PriceRequestStatus.FAILED,
        deal=world["deal"],
    )
    row = PriceRequestLine.objects.create(
        request=request,
        quote_item_id=item_id,
        product=product,
        name="Крепление",
        quantity=1,
        unit="шт",
    )
    buyer = make_staff(world["seller"], f"buyer{request.pk}@staff.example", SUPPLY)
    entry = (
        {"id": row.pk, "no_offer": True} if no_offer else {"id": row.pk, "unit_price": price, "lead_days": lead_days}
    )
    response = api(buyer).post(
        f"/api/v1/stock/price-requests/{request.pk}/answer-on-behalf/",
        {
            "currency": currency,
            "lines": [entry],
            **({"valid_until": valid_until.isoformat()} if valid_until else {}),
            "channel": "phone",
            "from_name": "Иванов И.",
            "occurred_on": timezone.localdate().isoformat(),
        },
        format="json",
    )
    assert response.status_code == 200, response.json()
    return row


def _line(world, line_id):
    sheet = _api(world["supply"]).get(_url(world, "")).json()
    return next(entry for entry in sheet["lines"] if entry["id"] == line_id)


def test_answer_after_match_lands_in_the_line_and_margin_follows(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, product_id=prices["product"].pk)
    assert line["purchase_price"] == "0.00"
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000", product=prices["product"])
    taken = _line(prices, line["id"])
    assert taken["purchase_price"] == "90000000.00"
    assert taken["partner_price"]["source"]["supplier"] == "ООО Партнёр 1"
    assert Decimal(taken["client_price"]) > Decimal("90000000"), "цена клиенту пересчитана от новой закупки"


def _without_card(line_id):
    """Строка ждёт решения по «Похоже: …»: карточки у неё ещё нет."""
    QuoteItem.objects.filter(pk=line_id).update(product=None)


def test_answer_before_match_is_attached_when_the_line_gets_its_card(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, name="Крепление для рельса", quantity=1)
    _without_card(line["id"])
    row = _ask_and_answer(prices, prices["a"], line["id"], price="90000000")
    assert _line(prices, line["id"])["purchase_price"] == "0.00", "карточки нет — цену класть некуда"
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"product_id": prices["product"].pk},
        format="json",
    )
    assert response.status_code == 200, response.json()
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["purchase_price"] == "90000000.00"
    assert matched["partner_price"]["source"]["supplier"] == "ООО Партнёр 1"
    row.refresh_from_db()
    assert row.product_id == prices["product"].pk, "повторное сопоставление ответ второй раз не берёт"


def test_several_answers_before_match_take_the_best_by_the_usual_rules(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, name="Крепление для рельса", quantity=1)
    _without_card(line["id"])
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000")
    _ask_and_answer(prices, prices["b"], line["id"], price="7000", currency="USD")  # 84 млн сум — дешевле
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"product_id": prices["product"].pk},
        format="json",
    )
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["partner_price"]["source"]["supplier"] == "ООО Партнёр 2"
    assert len(matched["partner_price"]["options"]) == 2


def test_manual_purchase_price_stays_and_the_answer_is_only_offered(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, product_id=prices["product"].pk)
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"purchase_price": "123456"},
        format="json",
    )
    assert response.status_code == 200, response.json()
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000", product=prices["product"])
    kept = _line(prices, line["id"])
    assert kept["purchase_price"] == "123456.00" and kept["partner_price"]["source"] is None
    assert [o["supplier"] for o in kept["partner_price"]["options"]] == ["ООО Партнёр 1"]


def test_no_offer_answer_is_ignored(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, product_id=prices["product"].pk)
    _ask_and_answer(prices, prices["a"], line["id"], no_offer=True, product=prices["product"])
    after = _line(prices, line["id"])
    assert after["purchase_price"] == "0.00" and after["partner_price"]["options"] == []
    assert not SupplierOffer.objects.exists()


def test_answer_given_on_the_draft_card_moves_to_the_real_card_on_manual_match(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, name="Крепление для рельса", quantity=1)
    _ask_and_answer(
        prices,
        prices["a"],
        line["id"],
        price="90000000",
        product=QuoteItem.objects.get(pk=line["id"]).product,
    )
    assert _line(prices, line["id"])["purchase_price"] == "90000000.00", "ответ лёг в строку с карточкой-черновиком"
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"product_id": prices["product"].pk},
        format="json",
    )
    assert response.status_code == 200, response.json()
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["purchase_price"] == "90000000.00"
    assert matched["partner_price"]["source"]["supplier"] == "ООО Партнёр 1"


def test_offer_picked_by_a_person_stays_when_another_answer_arrives(prices):
    line = _add(prices, product_id=prices["product"].pk)
    assert line["partner_price"]["source"]["supplier"] == "ООО Партнёр 2", "автовыбор — самая низкая"
    other = next(o for o in line["partner_price"]["options"] if o["supplier"] == "ООО Партнёр 1")
    url = _url(prices, f"lines/{line['id']}/")
    assert _api(prices["supply"]).patch(url, {"offer_id": other["offer_id"]}, format="json").status_code == 200
    # Пришёл ответ третьего партнёра, ещё дешевле: выбор человека не меняется
    _ask_and_answer(
        prices,
        prices["c"],
        line["id"],
        price="1000",
        currency="USD",
        product=prices["product"],
        valid_until=timezone.localdate() + timedelta(days=10),
    )
    kept = _line(prices, line["id"])
    assert kept["partner_price"]["source"]["supplier"] == "ООО Партнёр 1"
    assert kept["purchase_price"] == "8333.33" and kept["purchase_currency"] == "USD", "100 млн сум в валюте строки"
    assert "ООО Партнёр 3" in [o["supplier"] for o in kept["partner_price"]["options"]], "новая цена — в «Другая цена»"


def test_auto_picked_price_follows_a_cheaper_answer(prices):
    line = _add(prices, product_id=prices["product"].pk)
    assert line["partner_price"]["source"]["supplier"] == "ООО Партнёр 2"
    _ask_and_answer(
        prices,
        prices["c"],
        line["id"],
        price="1000",
        currency="USD",
        product=prices["product"],
        valid_until=timezone.localdate() + timedelta(days=10),
    )
    assert _line(prices, line["id"])["partner_price"]["source"]["supplier"] == "ООО Партнёр 3"


def test_answer_valid_until_survives_a_late_match(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, name="Крепление для рельса", quantity=1)
    _without_card(line["id"])
    until = timezone.localdate() + timedelta(days=3)
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000", valid_until=until)
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"product_id": prices["product"].pk},
        format="json",
    )
    assert response.status_code == 200, response.json()
    offer = SupplierOffer.objects.get(product=prices["product"], supplier=prices["a"])
    assert offer.valid_until == until
    assert offer.confirmed_at is not None and timezone.localdate(offer.confirmed_at) == timezone.localdate()
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["partner_price"]["source"]["valid_until"] == until.isoformat()


def test_answer_expired_by_the_late_match_is_not_taken(prices):
    from supply.models import PriceRequest

    SupplierOffer.objects.all().delete()
    line = _add(prices, name="Крепление для рельса", quantity=1)
    _without_card(line["id"])
    _ask_and_answer(
        prices,
        prices["a"],
        line["id"],
        price="90000000",
        valid_until=timezone.localdate() + timedelta(days=3),
    )
    PriceRequest.objects.update(
        answer_valid_until=timezone.localdate() - timedelta(days=1)
    )  # срок прошёл до сопоставления
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"),
        {"product_id": prices["product"].pk},
        format="json",
    )
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["purchase_price"] == "0.00" and matched["partner_price"]["source"] is None


def _quote_card(world, line_id):
    quote_id = QuoteItem.objects.get(pk=line_id).quote_id
    response = _api(world["supply"]).get(f"/api/v1/crm/quotes/{quote_id}/")
    assert response.status_code == 200, response.json()
    return response.json()


def test_answer_term_and_validity_reach_the_offer_the_line_and_the_quote(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, product_id=prices["product"].pk)
    until = timezone.localdate() + timedelta(days=9)
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000", product=prices["product"], valid_until=until)
    offer = SupplierOffer.objects.get(product=prices["product"], supplier=prices["a"])
    assert offer.order_lead_time_days == 14, "срок из ответа — в предложении, как цена и срок действия"
    taken = _line(prices, line["id"])
    assert taken["lead_days"] == 14 and taken["supplier"]["lead_days"] == 14
    assert QuoteItem.objects.get(pk=line["id"]).lead_time_days == 14
    assert _quote_card(prices, line["id"])["partner_price_until"] == until.isoformat()


def test_answer_term_survives_a_late_match(prices):
    SupplierOffer.objects.all().delete()
    line = _add(prices, name="Крепление для рельса", quantity=1)
    _without_card(line["id"])
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000")
    response = _api(prices["supply"]).patch(
        _url(prices, f"lines/{line['id']}/"), {"product_id": prices["product"].pk}, format="json"
    )
    assert response.status_code == 200, response.json()
    assert SupplierOffer.objects.get(product=prices["product"], supplier=prices["a"]).order_lead_time_days == 14
    matched = next(entry for entry in response.json()["lines"] if entry["id"] == line["id"])
    assert matched["lead_days"] == 14


def test_answer_without_term_keeps_the_term_of_the_offer(prices):
    from portal.services.partner_orders import _update_supplier_price

    offer = SupplierOffer.objects.get(product=prices["product"], supplier=prices["a"])
    offer.order_lead_time_days = 30
    offer.save(update_fields=["order_lead_time_days"])
    _update_supplier_price(prices["a"], None, prices["product"].pk, Decimal("1"), prices["uzs"], None, lead_days=None)
    offer.refresh_from_db()
    assert offer.order_lead_time_days == 30


def test_quote_partner_price_until_is_the_earliest_of_used_offers_and_empty_without_them(prices):
    near, far = timezone.localdate() + timedelta(days=5), timezone.localdate() + timedelta(days=30)
    SupplierOffer.objects.all().delete()
    first = _add(prices, product_id=prices["product"].pk)
    assert _quote_card(prices, first["id"])["partner_price_until"] is None, "цен партнёров в КП нет"
    SupplierOffer.objects.create(
        product=prices["product"],
        supplier=prices["a"],
        base_price=Decimal("100"),
        currency=prices["uzs"],
        valid_until=far,
    )
    other = Product.objects.create(name="Подкладка", manufacturer_part_number="П-1")
    SupplierOffer.objects.create(
        product=other, supplier=prices["b"], base_price=Decimal("90"), currency=prices["uzs"], valid_until=near
    )
    _add(prices, product_id=other.pk)
    card = _quote_card(prices, first["id"])
    assert card["partner_price_until"] == near.isoformat()


def _offer_a(world, *, term):
    SupplierOffer.objects.all().delete()
    return SupplierOffer.objects.create(
        product=world["product"],
        supplier=world["a"],
        base_price=Decimal("90000000"),
        currency=world["uzs"],
        order_lead_time_days=term,
        valid_until=timezone.localdate() + timedelta(days=30),
    )


def test_same_price_answer_with_a_new_term_updates_the_line_term(prices):
    _offer_a(prices, term=30)
    line = _add(prices, product_id=prices["product"].pk)
    assert line["lead_days"] == 30
    _ask_and_answer(prices, prices["a"], line["id"], price="90000000", product=prices["product"], lead_days=14)
    taken = _line(prices, line["id"])
    assert taken["lead_days"] == 14 and taken["supplier"]["lead_days"] == 14
    assert QuoteItem.objects.get(pk=line["id"]).lead_time_days == 14


def test_hand_typed_term_survives_an_answer_without_term_and_with_another_term(prices):
    _offer_a(prices, term=30)
    line = _add(prices, product_id=prices["product"].pk)
    response = _api(prices["supply"]).patch(_url(prices, f"lines/{line['id']}/"), {"lead_days": 20}, format="json")
    assert response.status_code == 200, response.json()
    _ask_and_answer(prices, prices["a"], line["id"], price="80000000", product=prices["product"], lead_days=None)
    assert _line(prices, line["id"])["lead_days"] == 20, "ответ без срока не стирает введённый срок"
    _ask_and_answer(prices, prices["a"], line["id"], price="70000000", product=prices["product"], lead_days=14)
    assert _line(prices, line["id"])["lead_days"] == 20, "срок из ответа не заменяет введённый"
    assert QuoteItem.objects.get(pk=line["id"]).lead_time_days == 20


def test_cleared_term_is_taken_from_the_answer_again(prices):
    _offer_a(prices, term=30)
    line = _add(prices, product_id=prices["product"].pk)
    url = _url(prices, f"lines/{line['id']}/")
    _api(prices["supply"]).patch(url, {"lead_days": 20}, format="json")
    _api(prices["supply"]).patch(url, {"lead_days": None}, format="json")
    _ask_and_answer(prices, prices["a"], line["id"], price="80000000", product=prices["product"], lead_days=14)
    assert _line(prices, line["id"])["lead_days"] == 14
