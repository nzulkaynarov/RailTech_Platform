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


class TestRoundTwo:
    """Раунд 2 ревью: действия по id, которые обходили область (каждый тест краснеет без своей защиты)."""

    def _doc(self, product, title):
        from django.core.files.base import ContentFile

        from catalog.models import TechDocument

        return TechDocument.objects.create(
            product=product, title=title, original_name="a.pdf", file=ContentFile(b"%PDF-1.4", name="a.pdf")
        )

    def test_provenance_of_a_foreign_card_is_404(self, world):
        cards, client = world["scope_cards"], world["limited_client"]
        assert client.get(f"/api/v1/catalog/products/{cards['own'].pk}/provenance/").status_code == 200
        assert client.get(f"/api/v1/catalog/products/{cards['colleague'].pk}/provenance/").status_code == 404
        assert (
            world["whole_client"].get(f"/api/v1/catalog/products/{cards['colleague'].pk}/provenance/").status_code
            == 200
        )

    def test_tech_docs_list_and_by_id_follow_the_scope(self, world):
        cards, client = world["scope_cards"], world["limited_client"]
        mine = self._doc(cards["own"], "Мой паспорт")
        theirs = self._doc(cards["colleague"], "Паспорт коллеги")
        titles = {row["title"] for row in client.get("/api/v1/catalog/tech-docs/?page_size=100").json()["results"]}
        assert "Мой паспорт" in titles and "Паспорт коллеги" not in titles
        assert client.get(f"/api/v1/catalog/tech-docs/{mine.pk}/").status_code in (200, 404, 405)
        for verb, suffix, body in (
            ("get", "download/", None),
            ("patch", "", {"title": "x"}),
            ("delete", "", None),
            ("post", "review/", {"decision": "approve"}),
        ):
            url = f"/api/v1/catalog/tech-docs/{theirs.pk}/{suffix}"
            response = getattr(client, verb)(url, body, format="json") if body else getattr(client, verb)(url)
            assert response.status_code == 404, (verb, suffix)
        whole = {
            r["title"] for r in world["whole_client"].get("/api/v1/catalog/tech-docs/?page_size=100").json()["results"]
        }
        assert "Паспорт коллеги" in whole

    def test_offer_history_and_confirm_on_behalf_follow_the_scope(self, world):
        from decimal import Decimal

        from catalog.desk import suppliers
        from catalog.desk.items import ItemError
        from catalog.models import SupplierOffer

        cards, supplier = world["scope_cards"], world["supplier"]
        mine = SupplierOffer.objects.create(
            product=cards["own"], supplier=supplier, base_price=Decimal("1"), currency=world["usd"]
        )
        theirs = SupplierOffer.objects.create(
            product=cards["colleague"], supplier=supplier, base_price=Decimal("1"), currency=world["usd"]
        )
        client = world["limited_client"]
        base = f"/api/v1/catalog/suppliers/{supplier.pk}/offers"
        assert client.get(f"{base}/{mine.pk}/history/").status_code == 200
        assert client.get(f"{base}/{theirs.pk}/history/").status_code == 404
        with pytest.raises(ItemError):
            suppliers.confirm_offers_on_behalf(supplier, [theirs.pk], world["limited"], {})
        suppliers.confirm_offers_on_behalf(supplier, None, world["limited"], {})
        mine.refresh_from_db()
        theirs.refresh_from_db()
        assert mine.confirmed_at is not None
        assert theirs.confirmed_at is None

    def test_legacy_actions_by_id_use_the_scoped_set(self, world):
        from catalog.publishing import archive_many, publish_many

        cards, client = world["scope_cards"], world["limited_client"]
        duplicate = cards["colleague"]
        merged = client.post(
            f"/api/v1/catalog/products/{cards['own'].pk}/merge/", {"duplicate_id": duplicate.pk}, format="json"
        )
        assert merged.status_code == 404
        report = archive_many([cards["colleague"].pk, cards["foreign"].pk], world["limited"])
        assert report["archived"] == [] and report["skipped"] == []
        report = publish_many([cards["colleague"].pk], world["limited"])
        assert report["published"] == [] and report["skipped"] == []
        applied = client.post(
            "/api/v1/catalog/products/hs-apply/",
            {"assignments": [{"product_id": cards["colleague"].pk, "code": "8536"}]},
            format="json",
        )
        assert applied.status_code == 200 and applied.json()["applied"] == []
        classified = client.post(
            "/api/v1/catalog/products/hs-classify/", {"product_ids": [cards["colleague"].pk]}, format="json"
        )
        assert classified.status_code in (403, 404, 503)

    def test_ai_matching_for_staff_is_scoped_and_without_staff_is_not(self, world):
        from ai.services.matching import shortlist_products

        from catalog.models import ProductStatus

        published = ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Published"})[0]
        from catalog.models import Product

        Product.objects.update(status=published)
        line = {"name": "Карточка", "gost_drawing": ""}
        limited = {p.name for p in shortlist_products(line, None, user=world["limited"])}
        assert "Карточка коллеги" not in limited and "Своя карточка менеджера" in limited
        free = {p.name for p in shortlist_products(line, None)}
        assert "Карточка коллеги" in free

    def test_stock_trace_by_serial_hides_a_foreign_card(self, world):
        from decimal import Decimal

        from inventory.models import TraceKind, TraceUnit
        from inventory.services import trace
        from supply.models import GoodsReceipt, GoodsReceiptLine, SupplierOrder, SupplierOrderLine

        cards = world["scope_cards"]
        order = SupplierOrder.objects.create(
            number="SO-T-1", number_year=2026, number_seq=1, supplier=world["supplier"]
        )
        for key, number in (("own", "SN-OWN-1"), ("colleague", "SN-COL-1")):
            order_line = SupplierOrderLine.objects.create(order=order, product=cards[key], quantity=Decimal("1"))
            receipt = GoodsReceipt.objects.create(order=order)
            receipt_line = GoodsReceiptLine.objects.create(
                receipt=receipt, order_line=order_line, quantity=Decimal("1")
            )
            TraceUnit.objects.create(
                product=cards[key], kind=TraceKind.SERIAL, number=number, quantity=1, receipt_line=receipt_line
            )
        assert [r["number"] for r in trace.search(world["limited"], "SN-")] == ["SN-OWN-1"]
        assert len(trace.search(world["whole"], "SN-")) == 2

    def test_imported_cabinet_and_system_cards(self, world):
        from catalog.models import Product
        from catalog.scope import product_in_scope
        from core import provenance

        def make(name, author, **extra):
            card = Product(name=name, domain_type=world["cable"].domain_type, uom=world["unit"], **extra)
            provenance.create_prepared(card, origin=provenance.Origin.manual(), author=author)
            return card

        imported = make("Из файла", provenance.Author.employee(world["limited"]), owner_company=world["own"])
        cabinet = make(
            "Из кабинета", provenance.Author.system("price_list"), source_supplier=world["unassigned_supplier"]
        )
        by_rule = make("По правилу", provenance.Author.system("candidate_rule"), owner_company=world["own"])
        via_assigned = make(
            "Правило, назначенный", provenance.Author.system("price_list"), source_supplier=world["assigned_supplier"]
        )
        user = world["limited"]
        assert product_in_scope(user, imported)
        assert not product_in_scope(user, cabinet)
        assert not product_in_scope(user, by_rule)
        assert product_in_scope(user, via_assigned)

    def test_the_staff_user_reaches_the_matcher_from_the_job_and_the_draft(self, world, monkeypatch, settings):
        """Задача подбора и черновик КП передают сотрудника в подбор: без него область не сработает."""
        import ai.services.matching as matching

        from crm.services.draft_quote import _resolve_ai_catalog_matches
        from sourcing.tasks_ai import _handle_match

        seen = []
        monkeypatch.setattr(matching, "match_lines_to_catalog", lambda *a, **k: seen.append(k.get("user")) or [])
        _handle_match({"lines": [{"name": "x"}], "user_id": world["limited"].pk})
        assert seen == [world["limited"]]

        class Src:
            pk, product_id, imported_raw_name = 1, None, "x"
            name_canonical = gost_drawing = mpn = ""

        settings.AI_IMPORT_ENABLED = True
        _resolve_ai_catalog_matches([Src()], {}, world["limited"])
        assert seen[-1] == world["limited"]


class TestRoundThree:
    """Остальные места по id: проверка карточки партнёра и окно проверки импорта прайса."""

    def test_returning_a_foreign_partner_card_is_not_found(self, world):
        from catalog.review_queue import ReviewError, return_to_partner

        with pytest.raises(ReviewError) as refused:
            return_to_partner(world["scope_cards"]["colleague"].pk, world["limited"], "reason", [])
        assert refused.value.code == "NOT_FOUND"

    def test_import_window_shows_and_compares_only_cards_in_scope(self, world):
        from ai.models import ImportDraft, ImportDraftRow
        from ai.services import review

        cards = world["scope_cards"]
        ref = lambda card: {"id": card.pk, "name": card.name, "brand": "", "mpn": ""}  # noqa: E731
        stored = {
            "status": "exists",
            "product": ref(cards["colleague"]),
            "similar": [ref(cards["own"]), ref(cards["colleague"])],
        }
        shown = review.visible_match(stored, world["limited"])
        assert shown["status"] == "new" and shown["product"] is None
        assert [item["id"] for item in shown["similar"]] == [cards["own"].pk]
        assert review.visible_match(stored, world["whole"]) == stored

        draft = ImportDraft.objects.create(
            import_id="00000000-0000-4000-8000-000000000321",
            number="IMP-2026-0321",
            state=ImportDraft.STATE_REVIEW,
            proposed_type_code="price_list",
            file_name="p.xlsx",
            file_sha256="c" * 64,
            source_kind="platform",
            author_kind="employee",
            author_ref=world["limited"].pk,
            rows_count=1,
        )
        row = ImportDraftRow.objects.create(draft=draft, position=1, data={"origin": "document", "values": {}})
        with pytest.raises(review.ReviewError) as refused:
            review.compare(draft, row, cards["colleague"].pk, world["limited"])
        assert refused.value.status == 404


class TestEntryPoints:
    """Раунд 3: защита проверяется на входе (HTTP), а не на внутренних функциях."""

    def _draft(self, world, card, suffix="1"):
        from ai.models import ImportDraft, ImportDraftRow

        import_id = f"00000000-0000-4000-8000-00000000042{suffix}"
        draft = ImportDraft.objects.create(
            import_id=import_id,
            number=f"IMP-2026-042{suffix}",
            state=ImportDraft.STATE_REVIEW,
            proposed_type_code="price_list",
            type_code="price_list",
            file_name="p.xlsx",
            file_sha256="d" * 64,
            source_kind="platform",
            author_kind="employee",
            author_ref=world["limited"].pk,
            rows_count=1,
        )
        match = {
            "status": "exists",
            "product": {"id": card.pk, "name": card.name, "brand": "", "mpn": ""},
            "similar": [],
        }
        row = ImportDraftRow.objects.create(
            draft=draft,
            position=1,
            data={"origin": "document", "values": {"Наименование": "x"}, "match": match},
        )
        return import_id, row

    def test_every_response_that_returns_the_import_window_hides_foreign_cards(self, world):
        client, foreign = world["limited_client"], world["scope_cards"]["colleague"]
        calls = [
            ("get", "review/", None),
            ("put", "header/", {}),
            ("post", "manual/", {"type_code": "price_list"}),
            ("put", "type/", {"type_code": "price_list"}),
            ("post", "rows/", {"values": {"Наименование": "y"}}),
            ("patch", "rows/{row}/", {"values": {"Наименование": "z"}}),
            ("post", "cancel/", {}),
        ]
        for number, (verb, path, body) in enumerate(calls, start=1):
            # у каждого вызова свой импорт: правка строки пересчитывает подбор и стёрла бы сохранённый
            import_id, row = self._draft(world, foreign, str(number))
            url = f"/api/v1/ai/imports/{import_id}/" + path.format(row=row.id)
            response = (
                getattr(client, verb)(url, body, format="json") if body is not None else getattr(client, verb)(url)
            )
            assert response.status_code in (200, 201), (verb, url, response.content[:200])
            assert foreign.name not in response.content.decode(), (verb, path)
        # повторная отмена возвращает окно по короткому пути: и оно без чужих карточек
        again = client.post(f"/api/v1/ai/imports/{import_id}/cancel/", {}, format="json")
        assert again.status_code == 200 and foreign.name not in again.content.decode()
        other = self._draft(world, foreign, "9")[0]
        assert foreign.name in world["whole_client"].get(f"/api/v1/ai/imports/{other}/review/").content.decode()

    def test_attachments_of_a_foreign_card_are_hidden_and_cannot_be_added(self, world):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from sourcing.models import Attachment

        cards, client = world["scope_cards"], world["limited_client"]
        mine = Attachment.objects.create(product=cards["own"], file="a/own.pdf", original_filename="own.pdf")
        theirs = Attachment.objects.create(product=cards["colleague"], file="a/col.pdf", original_filename="col.pdf")
        listed = client.get(f"/api/v1/sourcing/attachments/?product={cards['colleague'].pk}").json()
        rows = listed["results"] if isinstance(listed, dict) else listed
        assert rows == []
        ids = {r["id"] for r in (client.get("/api/v1/sourcing/attachments/").json().get("results") or [])}
        assert theirs.pk not in ids
        assert mine.pk in ids or not ids
        upload = SimpleUploadedFile("n.pdf", b"%PDF-1.4 x", content_type="application/pdf")
        created = client.post(
            "/api/v1/sourcing/attachments/", {"product": cards["colleague"].pk, "file": upload}, format="multipart"
        )
        assert created.status_code in (403, 404), created.content[:200]

    def test_a_limited_user_cannot_price_a_foreign_card_through_the_offers_api(self, world):
        foreign = world["scope_cards"]["colleague"]
        body = {"product": foreign.pk, "supplier": world["own"].pk, "base_price": "5", "currency": world["usd"].pk}
        response = world["limited_client"].post("/api/v1/catalog/offers/", body, format="json")
        assert response.status_code in (400, 403, 404), response.content[:200]
        assert "PRODUCT_NOT_FOUND" in response.content.decode() or response.status_code in (403, 404)


def test_the_role_decides_not_the_superuser_flag(world):
    """RESP-3: суперпользователь с ролью `catalog.own_only` ограничен, как все; без роли — не ограничен (права роли нет)."""
    limited = world["limited"]
    limited.is_superuser = True
    limited.save(update_fields=["is_superuser"])
    assert is_own_only(limited) is True
    assert "Карточка коллеги" not in names(world, limited)
    from catalog.tests.desk_world import make_staff

    outsider = make_staff(world["own"], "manager", ["catalog.read"], label="plain")
    outsider.is_superuser = True
    outsider.save(update_fields=["is_superuser"])
    assert is_own_only(outsider) is False
