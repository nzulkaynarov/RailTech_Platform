"""CATALOG-ARCHIVE-1: «В архив», «Вернуть из архива» и «Удалить» карточки каталога (`/api/v1/catalog/items/`)."""

import pytest

from catalog.models import Product
from catalog.tests.scope_world import build_scope_world
from core.models import FieldOrigin
from crm.models import ActivityLog, Deal, Quote, QuoteItem, QuoteStatus

pytestmark = pytest.mark.django_db

ITEMS = "/api/v1/catalog/items/"


@pytest.fixture
def world():
    return build_scope_world()


def _status(product):
    product.refresh_from_db()
    return product.status.code


def _names(page):
    return {row["name"] for row in page["results"]}


def _quote_line(world, product):
    deal = Deal.objects.create(title="Сделка архива", company=world["own"])
    quote = Quote.objects.create(
        deal=deal, version=1, status=QuoteStatus.objects.get(code="DRAFT"), seller_company=world["own"]
    )
    QuoteItem.objects.create(quote=quote, position=1, quantity=1, product=product)
    return quote


def test_archive_hides_the_card_and_restore_returns_it_as_a_draft(world):
    card = world["scope_cards"]["own"]
    client = world["whole_client"]

    done = client.post(f"{ITEMS}{card.pk}/archive/")
    assert done.status_code == 200, done.content
    assert done.json()["status"] == "ARCHIVED"
    assert card.name not in _names(client.get(f"{ITEMS}?page_size=100").json())
    assert card.name in _names(client.get(f"{ITEMS}?status=archived&page_size=100").json())
    assert client.get(f"{ITEMS}{card.pk}/").json()["status"] == "ARCHIVED"
    again = client.post(f"{ITEMS}{card.pk}/archive/")
    assert (again.status_code, again.json()["detail"]) == (400, "PRODUCT_ALREADY_ARCHIVED")

    back = client.post(f"{ITEMS}{card.pk}/restore/")
    assert (back.status_code, back.json()["status"]) == (200, "DRAFT")
    assert card.name in _names(client.get(f"{ITEMS}?page_size=100").json())
    assert card.name not in _names(client.get(f"{ITEMS}?status=archived&page_size=100").json())
    again = client.post(f"{ITEMS}{card.pk}/restore/")
    assert (again.status_code, again.json()["detail"]) == (400, "PRODUCT_NOT_ARCHIVED")
    # след: оба перехода статуса в журнале происхождения
    moves = FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(card.pk), field="status")
    assert moves.count() >= 2


def test_archived_card_accepts_no_other_action(world):
    card = world["scope_cards"]["own"]
    client = world["whole_client"]
    client.post(f"{ITEMS}{card.pk}/archive/")
    assert client.patch(f"{ITEMS}{card.pk}/", {"name": "x"}, format="json").status_code == 404
    assert client.post(f"{ITEMS}{card.pk}/publish/").status_code == 404


def test_delete_removes_an_unused_card_and_leaves_a_journal_row(world):
    card = world["scope_cards"]["own"]
    pk, name = card.pk, card.name
    client = world["whole_client"]
    assert client.get(f"{ITEMS}{pk}/").json()["used_in"] == []

    done = client.delete(f"{ITEMS}{pk}/")
    assert done.status_code == 204
    assert not Product.objects.filter(pk=pk).exists()
    entry = ActivityLog.objects.get(entity_type="catalog.product", entity_id=pk, action="delete")
    assert name in entry.detail
    assert entry.before_data["name"] == name and entry.after_data is None


def test_delete_is_refused_when_a_quote_uses_the_card_and_names_it(world):
    card = world["scope_cards"]["own"]
    quote = _quote_line(world, card)
    client = world["whole_client"]

    card_view = client.get(f"{ITEMS}{card.pk}/").json()
    assert card_view["used_in"] == [{"kind": "quote", "count": 1, "refs": [{"id": quote.pk, "number": quote.number}]}]
    refused = client.delete(f"{ITEMS}{card.pk}/")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "PRODUCT_IN_DOCUMENTS"
    assert refused.json()["used_in"][0]["kind"] == "quote"
    assert Product.objects.filter(pk=card.pk).exists()
    assert QuoteItem.objects.get(quote=quote).product_id == card.pk  # строка КП не осиротела
    # «В архив» остаётся доступным
    assert client.post(f"{ITEMS}{card.pk}/archive/").status_code == 200


def test_legacy_destroy_applies_the_same_rule(world):
    card = world["scope_cards"]["own"]
    _quote_line(world, card)
    refused = world["whole_client"].delete(f"/api/v1/catalog/products/{card.pk}/")
    assert (refused.status_code, refused.json()["detail"]) == (400, "PRODUCT_IN_DOCUMENTS")
    unused = world["scope_cards"]["colleague"]
    assert world["whole_client"].delete(f"/api/v1/catalog/products/{unused.pk}/").status_code == 204


def test_bulk_archive_and_restore_report_line_by_line(world):
    cards = world["scope_cards"]
    client = world["whole_client"]
    ids = [cards["own"].pk, cards["colleague"].pk]
    done = client.post(f"{ITEMS}bulk-archive/", {"ids": ids}, format="json")
    assert done.status_code == 200, done.content
    assert sorted(done.json()["done"]) == sorted(ids) and done.json()["skipped"] == []
    again = client.post(f"{ITEMS}bulk-archive/", {"ids": ids}, format="json").json()
    assert again["done"] == [] and {s["error"] for s in again["skipped"]} == {"PRODUCT_ALREADY_ARCHIVED"}
    back = client.post(f"{ITEMS}bulk-restore/", {"ids": ids}, format="json").json()
    assert sorted(back["done"]) == sorted(ids)
    assert client.post(f"{ITEMS}bulk-archive/", {"ids": []}, format="json").status_code == 400


class TestAccess:
    """Право `catalog.manage` и область `catalog.own_only`."""

    def test_without_catalog_manage_nothing_is_allowed(self, world):
        from catalog.tests.desk_world import client_for, make_staff

        reader = make_staff(world["own"], "manager", ["deal.read", "catalog.read"], label="reader")
        client = client_for(reader)
        card = world["scope_cards"]["own"]
        assert client.post(f"{ITEMS}{card.pk}/archive/").status_code == 403
        assert client.post(f"{ITEMS}{card.pk}/restore/").status_code == 403
        assert client.delete(f"{ITEMS}{card.pk}/").status_code == 403
        assert client.post(f"{ITEMS}bulk-archive/", {"ids": [card.pk]}, format="json").status_code == 403
        assert _status(card) == "DRAFT"

    @pytest.mark.parametrize("key", ["foreign", "colleague"])
    def test_a_limited_manager_cannot_reach_a_foreign_card(self, world, key):
        card = world["scope_cards"][key]
        client = world["limited_client"]
        assert client.post(f"{ITEMS}{card.pk}/archive/").status_code == 404
        assert client.post(f"{ITEMS}{card.pk}/restore/").status_code == 404
        assert client.delete(f"{ITEMS}{card.pk}/").status_code == 404
        assert client.delete(f"/api/v1/catalog/products/{card.pk}/").status_code == 404
        assert Product.objects.filter(pk=card.pk).exists() and _status(card) == "DRAFT"

    def test_a_limited_manager_bulk_touches_only_the_scope(self, world):
        cards = world["scope_cards"]
        client = world["limited_client"]
        ids = [cards["own"].pk, cards["assigned"].pk, cards["foreign"].pk, cards["colleague"].pk]
        done = client.post(f"{ITEMS}bulk-archive/", {"ids": ids}, format="json").json()
        assert sorted(done["done"]) == sorted([cards["own"].pk, cards["assigned"].pk])
        assert _status(cards["foreign"]) == "DRAFT" and _status(cards["colleague"]) == "DRAFT"
        # чужих нет и в отчёте: их существование не раскрывается
        assert done["skipped"] == []
        legacy = client.post(
            "/api/v1/catalog/products/bulk_archive/", {"product_ids": [cards["foreign"].pk]}, format="json"
        )
        assert legacy.status_code == 400 or legacy.json().get("archived") == []
        assert _status(cards["foreign"]) == "DRAFT"
        # и то же без метки «свои»
        whole = world["whole_client"].post(f"{ITEMS}bulk-archive/", {"ids": [cards["foreign"].pk]}, format="json")
        assert whole.json()["done"] == [cards["foreign"].pk]

    def test_own_card_of_a_limited_manager_can_be_deleted(self, world):
        card = world["scope_cards"]["own"]
        assert world["limited_client"].delete(f"{ITEMS}{card.pk}/").status_code == 204

    def test_a_partner_card_in_scope_is_not_the_managers_to_remove(self, world):
        """Карточка назначенного партнёра видна, но распоряжаться ею может только её владелец (`can_manage`)."""
        card = world["scope_cards"]["partner"]
        client = world["limited_client"]
        assert client.get(f"{ITEMS}{card.pk}/").status_code == 200
        for refused in (
            client.post(f"{ITEMS}{card.pk}/archive/"),
            client.delete(f"{ITEMS}{card.pk}/"),
        ):
            assert refused.status_code == 403, refused.content
            assert refused.json()["detail"] == "PRODUCT_NOT_YOURS"
        assert Product.objects.filter(pk=card.pk).exists() and _status(card) == "DRAFT"


# --- ревью 1287: правило «используется» по КАЖДОМУ виду ссылки, гонка, прежний статус, архивные карточки ---------------


def _deal(world):
    return Deal.objects.create(title="Сделка использования", company=world["own"])


def _use_quote(world, card):
    return _quote_line(world, card)


def _use_invoice(world, card):
    from finance.models import Invoice, InvoiceItem

    invoice = Invoice.objects.create(deal=_deal(world))
    return InvoiceItem.objects.create(invoice=invoice, product=card, description="Строка", quantity=1)


def _order(world):
    from supply.models import SupplierOrder

    return SupplierOrder.objects.create(number="SO-ARC-1", number_year=2026, number_seq=1, supplier=world["supplier"])


def _use_supplier_order(world, card):
    from supply.models import SupplierOrderLine

    return SupplierOrderLine.objects.create(order=_order(world), product=card, quantity=1)


def _use_price_request(world, card):
    from supply.models import PriceRequest, PriceRequestLine, PriceRequestStatus

    request = PriceRequest.objects.create(
        supplier=world["supplier"], to_email="a@b.test", subject="Запрос", status=PriceRequestStatus.FAILED
    )
    return PriceRequestLine.objects.create(request=request, product=card, name="Строка", quantity=1, unit="шт")


def _warehouse():
    from inventory.models import Warehouse

    return Warehouse.objects.get_or_create(code="ARC", defaults={"name": "Склад архива"})[0]


def _use_stock_balance(world, card):
    from inventory.models import StockBalance

    return StockBalance.objects.create(product=card, warehouse=_warehouse())


def _use_stock_movement(world, card):
    from inventory.models import MovementKind, StockMovement

    return StockMovement.objects.create(product=card, warehouse=_warehouse(), quantity=1, kind=MovementKind.values[0])


def _reservation(world, card):
    from inventory.models import Reservation

    return Reservation.objects.create(product=card, deal=_deal(world), quantity=1)


def _use_reservation(world, card):
    return _reservation(world, card)


def _use_shipment_line(world, card):
    from inventory.models import Shipment, ShipmentLine

    shipment = Shipment.objects.create(number="SHP-2026-901", number_year=2026, number_seq=901, deal=_deal(world))
    return ShipmentLine.objects.create(
        shipment=shipment, reservation=_reservation(world, card), product=card, quantity=1, warehouse=_warehouse()
    )


def _use_trace_unit(world, card):
    from inventory.models import TraceKind, TraceUnit
    from supply.models import GoodsReceipt, GoodsReceiptLine, SupplierOrderLine

    line = SupplierOrderLine.objects.create(order=_order(world), quantity=1, name="Партия")
    receipt = GoodsReceipt.objects.create(order=line.order)
    receipt_line = GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, quantity=1)
    return TraceUnit.objects.create(
        product=card, kind=TraceKind.SERIAL, number="SN-ARC-1", quantity=1, receipt_line=receipt_line
    )


def _use_quote_offer(world, card):
    """Строка КП другой карточки, цена которой взята у этой (прежняя карточка строки после переназначения)."""
    from catalog.models import SupplierOffer

    offer = SupplierOffer.objects.create(product=card, supplier=world["supplier"], base_price=10)
    other = world["scope_cards"]["colleague"]
    quote = _quote_line(world, other)
    QuoteItem.objects.filter(quote=quote).update(offer=offer)
    return offer


def _use_order_offer(world, card):
    from supply.models import SupplierOrderLine

    from catalog.models import SupplierOffer

    offer = SupplierOffer.objects.create(product=card, supplier=world["supplier"], base_price=10)
    return SupplierOrderLine.objects.create(
        order=_order(world), product=world["scope_cards"]["colleague"], supplier_offer=offer, quantity=1
    )


USES = [
    _use_quote,
    _use_invoice,
    _use_supplier_order,
    _use_price_request,
    _use_stock_balance,
    _use_stock_movement,
    _use_reservation,
    _use_shipment_line,
    _use_trace_unit,
    _use_quote_offer,
    _use_order_offer,
]


@pytest.mark.parametrize("use", USES, ids=lambda f: f.__name__)
def test_every_kind_of_use_refuses_the_delete_and_keeps_the_document(world, use):
    card = world["scope_cards"]["own"]
    row = use(world, card)
    refused = world["whole_client"].delete(f"{ITEMS}{card.pk}/")
    assert refused.status_code == 409, refused.content
    assert refused.json()["detail"] == "PRODUCT_IN_DOCUMENTS" and refused.json()["used_in"]
    assert Product.objects.filter(pk=card.pk).exists()
    row.refresh_from_db()  # строка документа на месте, цена поставщика не обнулена


def test_usage_is_checked_inside_the_delete_transaction_under_a_row_lock(world, monkeypatch):
    """Документ, ссылающийся на карточку между проверкой и удалением, не должен потеряться: проверка — в транзакции, под блокировкой."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from catalog import publishing, usage

    card = world["scope_cards"]["colleague"]
    baseline = len(connection.savepoint_ids)
    seen = {}
    original = usage.product_usage

    def watching(product):
        seen["nested"] = len(connection.savepoint_ids) > baseline
        seen["locked"] = any(
            "FOR UPDATE" in q["sql"] and "catalog_product" in q["sql"] for q in capture.captured_queries
        )
        return original(product)

    monkeypatch.setattr(usage, "product_usage", watching)
    with CaptureQueriesContext(connection) as capture:
        done, error, _extra = publishing.delete_product(card, world["whole"])
    assert (done, error) == (True, None)
    assert seen == {"nested": True, "locked": True}


def _published(card):
    from catalog.models import ProductStatus

    card.status = ProductStatus.objects.get(code="PUBLISHED")
    card.save(update_fields=["status"])
    return card


@pytest.fixture
def publishable(monkeypatch):
    from catalog import publishing

    state = {"ok": True}
    monkeypatch.setattr(publishing, "completeness", lambda product: {"is_publishable": state["ok"], "missing": []})
    return state


def test_restore_returns_a_published_card_published(world, publishable):
    card = _published(world["scope_cards"]["own"])
    client = world["whole_client"]
    client.post(f"{ITEMS}{card.pk}/archive/")
    back = client.post(f"{ITEMS}{card.pk}/restore/")
    assert (back.status_code, back.json()["status"]) == (200, "PUBLISHED")


def test_restore_returns_a_published_card_as_draft_when_it_fails_the_publish_check(world, publishable):
    card = _published(world["scope_cards"]["own"])
    client = world["whole_client"]
    client.post(f"{ITEMS}{card.pk}/archive/")
    publishable["ok"] = False
    back = client.post(f"{ITEMS}{card.pk}/restore/")
    assert (back.status_code, back.json()["status"]) == (200, "DRAFT")


def test_bulk_restore_undoes_the_bulk_archive_and_names_the_ones_that_came_back_as_drafts(world, publishable):
    cards = world["scope_cards"]
    ok, weak, draft = _published(cards["own"]), _published(cards["colleague"]), cards["assigned"]
    client = world["whole_client"]
    ids = [ok.pk, weak.pk, draft.pk]
    client.post(f"{ITEMS}bulk-archive/", {"ids": ids}, format="json")
    # одна из опубликованных перестала проходить проверку, пока лежала в архиве
    from catalog import publishing

    real = publishing.completeness
    publishing.completeness = lambda product: {"is_publishable": product.pk != weak.pk, "missing": []}
    try:
        report = client.post(f"{ITEMS}bulk-restore/", {"ids": ids}, format="json").json()
    finally:
        publishing.completeness = real
    assert sorted(report["done"]) == sorted(ids)
    assert report["drafted"] == [weak.pk]
    assert (_status(ok), _status(weak), _status(draft)) == ("PUBLISHED", "DRAFT", "DRAFT")


def test_restore_does_not_publish_without_the_publish_right(world, publishable):
    from catalog.tests.desk_world import client_for, make_staff

    card = _published(world["scope_cards"]["own"])
    manager = make_staff(world["own"], "manager", ["deal.read", "catalog.read", "catalog.manage"], label="nopublish")
    client = client_for(manager)
    client.post(f"{ITEMS}{card.pk}/archive/")
    assert client.post(f"{ITEMS}{card.pk}/restore/").json()["status"] == "DRAFT"


@pytest.mark.parametrize("key", ["own", "partner"])
def test_card_payload_says_whether_the_user_may_manage_it(world, key):
    expected = key == "own"
    assert world["limited_client"].get(f"{ITEMS}{world['scope_cards'][key].pk}/").json()["can_manage"] is expected


# --- архивная карточка не прикрепляется к новой строке (ревью 1287, п. 6) -----------------------------------------


def _archived(world, key="own"):
    card = world["scope_cards"][key]
    assert world["whole_client"].post(f"{ITEMS}{card.pk}/archive/").status_code == 200
    card.refresh_from_db()
    return card


def test_an_archived_card_cannot_join_a_new_calc_line_but_stays_in_the_old_one(world):
    from crm.services import calculation as calc

    card = _archived(world)
    with pytest.raises(calc.CalcError) as refused:
        calc._product(card.pk, world["whole"])
    assert refused.value.code == "PRODUCT_ARCHIVED"
    assert calc._product(card.pk, world["whole"], current_id=card.pk).pk == card.pk  # уже стоящая в строке проходит


def test_an_archived_card_cannot_join_a_new_supplier_order_line_but_stays_in_an_old_one(world):
    from supply.services import orders

    card = _archived(world)
    line = orders.LineInput(product_id=card.pk, quantity=1)
    with pytest.raises(orders.StockError) as refused:
        orders._resolve_lines([line], world["whole"])
    assert refused.value.code == "PRODUCT_ARCHIVED"
    assert orders._resolve_lines([line], world["whole"], frozenset({card.pk}))


def test_an_archived_card_is_refused_when_reassigning_a_quote_line_and_the_line_is_untouched(world):
    from crm.services.quotes import reassign_quote_item_product

    card = _archived(world)
    line_card = world["scope_cards"]["colleague"]
    item = QuoteItem.objects.get(quote=_quote_line(world, line_card))
    result, error = reassign_quote_item_product(item.pk, world["whole"], card.pk)
    assert (result, error) == (None, "PRODUCT_ARCHIVED")
    item.refresh_from_db()
    assert item.product_id == line_card.pk


def test_the_quote_line_serializer_refuses_an_archived_card(world):
    from rest_framework import serializers as drf

    from crm.serializers.item import QuoteItemSerializer

    card = _archived(world)
    serializer = QuoteItemSerializer(context={"request": type("R", (), {"user": world["whole"]})()})
    with pytest.raises(drf.ValidationError) as refused:
        serializer.validate_product(card)
    assert "PRODUCT_ARCHIVED" in str(refused.value)


def test_reassigning_a_quote_line_drops_the_price_of_the_previous_card(world):
    """Цена прежней карточки не едет за новой: иначе прежняя «не используется», а её цена всё ещё в КП."""
    from catalog.models import SupplierOffer
    from crm.services.quotes import reassign_quote_item_product

    old, new = world["scope_cards"]["own"], world["scope_cards"]["colleague"]
    item = QuoteItem.objects.get(quote=_quote_line(world, old))
    offer = SupplierOffer.objects.create(product=old, supplier=world["supplier"], base_price=10)
    QuoteItem.objects.filter(pk=item.pk).update(offer=offer)
    result, error = reassign_quote_item_product(item.pk, world["whole"], new.pk)
    assert error is None
    item.refresh_from_db()
    assert (item.product_id, item.offer_id) == (new.pk, None)
    assert world["whole_client"].delete(f"{ITEMS}{old.pk}/").status_code == 204


def test_restore_ignores_a_stale_archive_entry_after_a_merge_archived_the_duplicate(world, publishable):
    """published → archived → restored → unpublished → merged as a duplicate → restore = DRAFT (не снова опубликована)."""
    from catalog.merging import merge_products
    from catalog.models import ProductStatus

    duplicate = _published(world["scope_cards"]["own"])
    survivor = world["scope_cards"]["colleague"]
    client = world["whole_client"]
    client.post(f"{ITEMS}{duplicate.pk}/archive/")
    assert client.post(f"{ITEMS}{duplicate.pk}/restore/").json()["status"] == "PUBLISHED"
    assert client.post(f"{ITEMS}{duplicate.pk}/unpublish/").json()["status"] == "DRAFT"
    duplicate.refresh_from_db()
    merged, error = merge_products(survivor, duplicate, world["whole"])
    assert error is None
    duplicate.refresh_from_db()
    assert duplicate.status.code == "ARCHIVED"
    assert (
        FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(duplicate.pk), field="status")
        .order_by("-id")
        .first()
        .value
        == ProductStatus.objects.get(code="ARCHIVED").pk
    )
    assert client.post(f"{ITEMS}{duplicate.pk}/restore/").json()["status"] == "DRAFT"


def test_restore_trusts_the_last_status_entry_only_when_it_is_the_archive_move(world, publishable):
    """Карточку заархивировали в обход журнала (старые данные): последняя запись — не архив, возврат — черновик."""
    from catalog.models import ProductStatus

    card = _published(world["scope_cards"]["own"])
    client = world["whole_client"]
    client.post(f"{ITEMS}{card.pk}/archive/")
    client.post(f"{ITEMS}{card.pk}/restore/")
    client.post(f"{ITEMS}{card.pk}/unpublish/")
    Product.objects.filter(pk=card.pk).update(status=ProductStatus.objects.get(code="ARCHIVED"))  # без записи в журнале
    assert client.post(f"{ITEMS}{card.pk}/restore/").json()["status"] == "DRAFT"
