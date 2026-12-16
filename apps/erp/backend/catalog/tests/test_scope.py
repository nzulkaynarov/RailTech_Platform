"""ACCESS-CATALOG-SCOPE: `catalog.scope` — какие карточки видит сотрудник с правом `catalog.own_only`."""

import pytest

from catalog.models import Product
from catalog.scope import is_own_only, product_in_scope, scope_products
from catalog.tests.scope_world import build_scope_world

pytestmark = pytest.mark.django_db


@pytest.fixture
def world():
    return build_scope_world()


def names(world, user):
    return set(scope_products(Product.objects.all(), user).values_list("name", flat=True))


def test_a_limited_manager_sees_own_assigned_and_partner_cards_only(world):
    visible = names(world, world["limited"])
    assert visible == {
        "Своя карточка менеджера",
        "Карточка назначенного",
        "Карточка партнёра",
    }


def test_nobody_loses_the_catalog_without_the_right(world):
    everything = set(Product.objects.values_list("name", flat=True))
    assert names(world, world["whole"]) == everything
    assert not is_own_only(world["whole"])


def test_cards_without_an_author_are_not_own(world):
    plain = world["cable"]  # из `build_world`: заведена без автора-сотрудника
    assert plain.name not in names(world, world["limited"])
    assert not product_in_scope(world["limited"], plain)


def test_the_assignment_is_what_opens_the_suppliers_cards(world):
    foreign = world["scope_cards"]["foreign"]
    assert not product_in_scope(world["limited"], foreign)
    relationship = world["unassigned_supplier"].relationships.get()
    relationship.responsible = world["limited"]
    relationship.save()
    assert product_in_scope(world["limited"], foreign)
    relationship.responsible = None
    relationship.save()
    assert not product_in_scope(world["limited"], foreign)


def test_an_administrator_is_never_limited(world):
    admin = world["users"]["director"]
    admin.is_superuser = True
    admin.save(update_fields=["is_superuser"])
    assert names(world, admin) == set(Product.objects.values_list("name", flat=True))


# ───────────── поверхности: сервер сам режет карточки, интерфейс только показывает ─────────────

VISIBLE = {"Своя карточка менеджера", "Карточка назначенного", "Карточка партнёра"}
HIDDEN = {"Чужая карточка", "Карточка коллеги"}


def _names(payload) -> set[str]:
    rows = payload["results"] if isinstance(payload, dict) and "results" in payload else payload
    return {row["name"] for row in rows}


class TestSurfaces:
    def test_desk_list_and_search(self, world):
        listed = world["limited_client"].get("/api/v1/catalog/items/?page_size=100").json()
        assert VISIBLE <= _names(listed) and not (HIDDEN & _names(listed))
        searched = world["limited_client"].get("/api/v1/catalog/items/?q=карточка&page_size=100").json()
        assert not (HIDDEN & _names(searched))
        whole = world["whole_client"].get("/api/v1/catalog/items/?page_size=100").json()
        assert HIDDEN <= _names(whole)

    def test_desk_card_and_actions_by_id(self, world):
        cards = world["scope_cards"]
        client = world["limited_client"]
        assert client.get(f"/api/v1/catalog/items/{cards['own'].pk}/").status_code == 200
        assert client.get(f"/api/v1/catalog/items/{cards['assigned'].pk}/").status_code == 200
        for key in ("foreign", "colleague"):
            assert client.get(f"/api/v1/catalog/items/{cards[key].pk}/").status_code == 404, key
            patch = client.patch(f"/api/v1/catalog/items/{cards[key].pk}/", {"name": "x"}, format="json")
            assert patch.status_code == 404, key
        assert world["whole_client"].get(f"/api/v1/catalog/items/{cards['foreign'].pk}/").status_code == 200

    def test_products_api_list_and_export(self, world):
        client = world["limited_client"]
        listed = client.get("/api/v1/catalog/products/?page_size=100").json()
        assert not (HIDDEN & _names(listed))
        assert client.get(f"/api/v1/catalog/products/{world['scope_cards']['colleague'].pk}/").status_code == 404
        exported = client.get("/api/v1/catalog/products/export/?fmt=csv")
        assert exported.status_code == 200
        text = exported.content.decode()
        assert "Своя карточка менеджера" in text
        assert "Карточка коллеги" not in text and "Чужая карточка" not in text

    def test_stock_overview_and_card(self, world):
        client = world["limited_client"]
        rows = client.get("/api/v1/stock/balances/?q=карточка").json()
        assert VISIBLE <= _names(rows) and not (HIDDEN & _names(rows))
        assert HIDDEN <= _names(world["whole_client"].get("/api/v1/stock/balances/?q=карточка").json())
        assert client.get(f"/api/v1/stock/balances/{world['scope_cards']['colleague'].pk}/").status_code == 404
        assert client.get(f"/api/v1/stock/balances/{world['scope_cards']['own'].pk}/").status_code == 200

    def test_calc_picker(self, world):
        found = world["limited_client"].get("/api/v1/calc/catalog/?q=карточка").json()
        names = {r["name"] for r in found["results"]}
        assert VISIBLE <= names and not (HIDDEN & names)
        everything = world["whole_client"].get("/api/v1/calc/catalog/?q=карточка").json()
        assert HIDDEN <= {r["name"] for r in everything["results"]}

    def test_a_line_cannot_take_a_card_outside_the_scope(self, world):
        """Добавить в расчёт или в заказ поставщику можно только карточку из своей области (по id в обход списка тоже)."""
        from supply.services import orders

        from crm.services import calculation as calc

        cards = world["scope_cards"]
        assert calc._product(cards["own"].pk, world["limited"]).pk == cards["own"].pk
        with pytest.raises(calc.CalcError) as refused:
            calc._product(cards["colleague"].pk, world["limited"])
        assert refused.value.code == "PRODUCT_NOT_FOUND"
        assert calc._product(cards["colleague"].pk, world["whole"]).pk == cards["colleague"].pk

        def line(card):
            return orders.LineInput(product_id=card.pk, quantity=1)

        assert orders._resolve_lines([line(cards["assigned"])], world["limited"])
        with pytest.raises(orders.StockError) as refused_order:
            orders._resolve_lines([line(cards["foreign"])], world["limited"])
        assert refused_order.value.code == "PRODUCT_NOT_FOUND"

    def test_supplier_card_offers_and_stock_and_techdocs_by_id(self, world):
        """Предложения поставщика, цена по id товара, корректировка остатка и тех. документ тоже режутся по области."""
        from decimal import Decimal

        from catalog.desk import suppliers, tech_docs
        from catalog.desk.items import ItemError
        from catalog.models import SupplierOffer

        cards = world["scope_cards"]
        supplier = world["supplier"]
        for card in (cards["own"], cards["colleague"]):
            SupplierOffer.objects.create(
                product=card, supplier=supplier, base_price=Decimal("10"), currency=world["usd"]
            )
        seen = {o["product"]["name"] for o in suppliers.supplier_detail(supplier, world["limited"])["offers"]}
        assert seen == {"Своя карточка менеджера"}
        everything = {o["product"]["name"] for o in suppliers.supplier_detail(supplier, world["whole"])["offers"]}
        assert {"Своя карточка менеджера", "Карточка коллеги"} <= everything

        with pytest.raises(ItemError) as refused:
            suppliers.create_offer(supplier, {"product_id": cards["foreign"].pk, "price": "5"}, world["limited"])
        assert refused.value.code == "ITEM_NOT_FOUND"
        with pytest.raises(ItemError) as refused_doc:
            tech_docs._product(cards["colleague"].pk, world["limited"])
        assert refused_doc.value.code == "PRODUCT_NOT_FOUND"
        assert tech_docs._product(cards["own"].pk, world["limited"]).pk == cards["own"].pk

        from inventory.services import stock

        with pytest.raises(stock.StockError) as refused_stock:
            stock.adjust(world["limited"], cards["colleague"].pk, 1, cell="A1", note="t")
        assert refused_stock.value.code == "PRODUCT_NOT_FOUND"
        stock.adjust(world["limited"], cards["own"].pk, 1, cell="A1", note="t")
