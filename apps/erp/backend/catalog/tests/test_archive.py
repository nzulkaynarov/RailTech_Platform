"""CATALOG-ARCHIVE-1: «В архив», «Вернуть из архива» и «Удалить» карточки каталога (`/api/v1/catalog/items/`)."""

import pytest
from crm.models import ActivityLog, Deal, Quote, QuoteItem, QuoteStatus

from catalog.models import Product
from catalog.tests.scope_world import build_scope_world
from core.models import FieldOrigin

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
        legacy = client.post("/api/v1/catalog/products/bulk_archive/", {"product_ids": [cards["foreign"].pk]}, format="json")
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
            client.delete(f"/api/v1/catalog/products/{card.pk}/"),
        ):
            assert refused.status_code == 403, refused.content
            assert refused.json()["detail"] == "PRODUCT_NOT_YOURS"
        assert Product.objects.filter(pk=card.pk).exists() and _status(card) == "DRAFT"
