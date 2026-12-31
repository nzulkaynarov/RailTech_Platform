"""CATALOG-REVIEW-BATCH-1: очередь проверки партнёров пакетами — категория, публикация, возврат и одно письмо партнёру.

Мир — `partner_world` (два партнёра), сотрудники — `catalog.tests.desk_world`.
"""

import threading
import time

import pytest
from django.core import mail
from django.db import connection, transaction
from parties.models import Company, CompanyRelationship
from portal.tests.conftest import LOCMEM_BACKEND

from catalog.desk import items
from catalog.models import Category, Product, ProductFieldProposal, ProductReview, ProductStatus
from catalog.tests.desk_world import client_for, make_staff
from crm.models import ActivityLog
from notifications.models import EmailTemplate

pytestmark = pytest.mark.django_db

ITEMS = "/api/v1/catalog/items/"
HS = "8708301009"


@pytest.fixture(autouse=True)
def _locmem_mail(settings):
    settings.EMAIL_BACKEND = LOCMEM_BACKEND
    settings.CABINET_URL = "http://cabinet.localhost"
    mail.outbox.clear()


@pytest.fixture
def desk(partner_world):
    """Три карточки партнёра А и одна партнёра Б ждут проверки; все, кроме `bare`, заполнены для публикации."""
    cards = partner_world["cards"]
    review = ProductStatus.objects.get(code="REVIEW")
    for key, contact in (("draft", "a_contact"), ("returned", "a_contact"), ("b_only", "b_contact")):
        card = cards[key]
        card.status = review
        card.save(update_fields=["status", "updated_at"])
        ProductReview.objects.create(product=card, submitted_by_contact=partner_world[contact])
    for key in ("draft", "returned", "b_only", "review"):
        cards[key].hs_code = HS
        cards[key].save(update_fields=["hs_code", "updated_at"])
    bare = cards["draft"]
    bare.category = None
    bare.save(update_fields=["category", "updated_at"])
    own = partner_world["own"]
    supply = make_staff(own, "supply", label="rb-supply")
    return {
        **partner_world,
        "bare": bare,
        "supply": supply,
        "api": client_for(supply),
        "reader_api": client_for(make_staff(own, "manager", label="rb-reader")),
        "filler_api": client_for(make_staff(own, "viewer", ["deal.read", "catalog.manage"], label="rb-filler")),
    }


def status(card):
    card.refresh_from_db()
    return card.status.code


def post(api, path, body):
    return api.post(f"{ITEMS}{path}/", body, format="json")


class TestScopeAndFilter:
    def test_partners_with_counts_ids_and_rights(self, desk):
        cards = desk["cards"]
        body = desk["api"].get(f"{ITEMS}review-scope/").json()
        assert {(p["name"], p["count"]) for p in body["partners"]} == {("Завод Север", 3), ("Завод Юг", 1)}
        assert set(body["ids"]) == {cards[k].pk for k in ("draft", "returned", "review", "b_only")}
        assert body["can_edit"] is True and body["can_publish"] is True
        reader = desk["reader_api"].get(f"{ITEMS}review-scope/").json()
        assert reader["can_edit"] is False and reader["can_publish"] is False
        filler = desk["filler_api"].get(f"{ITEMS}review-scope/").json()
        assert filler["can_edit"] is True and filler["can_publish"] is False

    def test_the_partner_filter_narrows_the_list_and_the_ids(self, desk):
        partner, cards = desk["b"].pk, desk["cards"]
        rows = desk["api"].get(ITEMS, {"review": "waiting", "partner": partner}).json()["results"]
        assert [row["id"] for row in rows] == [cards["b_only"].pk]
        scope = desk["api"].get(f"{ITEMS}review-scope/", {"partner": partner}).json()
        assert scope["ids"] == [cards["b_only"].pk] and len(scope["partners"]) == 2

    def test_a_partner_change_to_a_published_card_counts_for_that_partner(self, desk):
        card = desk["cards"]["published"]
        ProductFieldProposal.objects.create(
            product=card, field="name", proposed_value="x", supplier=desk["b"], contact=desk["b_contact"]
        )
        scope = desk["api"].get(f"{ITEMS}review-scope/", {"partner": desk["b"].pk}).json()
        assert card.pk in scope["ids"]
        assert {p["name"]: p["count"] for p in scope["partners"]}["Завод Юг"] == 2


class TestCategory:
    def test_one_category_for_all_selected_row_by_row(self, desk):
        category = Category.objects.create(name="Электрооборудование (пакет)")
        cards = desk["cards"]
        ids = [desk["bare"].pk, cards["review"].pk, 999999]
        body = post(desk["api"], "bulk-category", {"ids": ids, "category_id": category.pk}).json()
        assert sorted(body["done"]) == sorted(ids[:2])
        assert body["skipped"] == [{"product_id": 999999, "name": None, "error": "PRODUCT_NOT_FOUND", "missing": []}]
        desk["bare"].refresh_from_db()
        assert desk["bare"].category_id == category.pk

    def test_only_cards_waiting_for_review_get_the_category(self, desk):
        category = Category.objects.create(name="Крепёж (пакет)")
        cards = desk["cards"]
        published, draft, returned = cards["published"], cards["draft"], cards["returned"]
        for card, code in ((draft, "DRAFT"), (returned, "RETURNED")):
            card.status = ProductStatus.objects.get(code=code)
            card.save(update_fields=["status", "updated_at"])
        Product.objects.filter(pk=published.pk).update(source_supplier=None)
        before = {card.pk: Product.objects.get(pk=card.pk).category_id for card in (published, draft, returned)}
        body = post(desk["api"], "bulk-category", {"ids": list(before), "category_id": category.pk}).json()
        assert body["done"] == []
        assert {row["error"] for row in body["skipped"]} == {"PRODUCT_NOT_ON_REVIEW"} and len(body["skipped"]) == 3
        assert {pk: Product.objects.get(pk=pk).category_id for pk in before} == before

    def test_a_decision_taken_during_the_batch_is_not_overwritten(self, desk, monkeypatch):
        category = Category.objects.create(name="Крепёж (пакет)")
        first, second = sorted((desk["cards"]["review"], desk["cards"]["b_only"]), key=lambda card: card.pk)
        real = items.update_item

        def then_a_colleague_publishes(product, data, actor=None):
            result = real(product, data, actor)
            Product.objects.filter(pk=second.pk).update(
                status=ProductStatus.objects.get(code="PUBLISHED"), name="Новое имя"
            )
            return result

        monkeypatch.setattr(items, "update_item", then_a_colleague_publishes)
        body = post(desk["api"], "bulk-category", {"ids": [first.pk, second.pk], "category_id": category.pk}).json()
        assert body["done"] == [first.pk]
        assert [row["error"] for row in body["skipped"]] == ["PRODUCT_NOT_ON_REVIEW"]
        assert status(second) == "PUBLISHED" and second.name == "Новое имя"

    @pytest.mark.django_db(transaction=True)
    def test_the_batch_waits_for_a_colleague_who_holds_the_card(self, desk):
        """Два соединения: без блокировки строки пакет прочёл бы «на проверке» и записал карточку поверх решения."""
        category = Category.objects.create(name="Крепёж (пакет)")
        card = desk["cards"]["review"]
        published = ProductStatus.objects.get(code="PUBLISHED")
        held = threading.Event()

        def colleague():
            try:
                with transaction.atomic():
                    row = Product.objects.select_for_update().get(pk=card.pk)
                    row.status = published
                    row.save(update_fields=["status", "updated_at"])
                    held.set()
                    time.sleep(1.5)  # пакет приходит, пока решение ещё не зафиксировано
            finally:
                connection.close()

        worker = threading.Thread(target=colleague)
        worker.start()
        assert held.wait(timeout=10)
        body = post(desk["api"], "bulk-category", {"ids": [card.pk], "category_id": category.pk}).json()
        worker.join(timeout=10)
        assert [row["error"] for row in body["skipped"]] == ["PRODUCT_NOT_ON_REVIEW"]
        assert status(card) == "PUBLISHED" and card.category_id != category.pk

    def test_unknown_category_refuses_the_request(self, desk):
        response = post(desk["api"], "bulk-category", {"ids": [desk["bare"].pk], "category_id": 999999})
        assert response.status_code == 400 and response.json()["detail"] == "CATEGORY_NOT_FOUND"

    def test_needs_catalog_manage(self, desk):
        body = {"ids": [desk["bare"].pk], "category_id": Category.objects.first().pk}
        assert post(desk["reader_api"], "bulk-category", body).status_code == 403


class TestPublish:
    def test_published_and_refused_with_reasons_one_letter_per_partner(self, desk, django_capture_on_commit_callbacks):
        cards = desk["cards"]
        published_before = cards["published"]
        ids = [cards["review"].pk, cards["returned"].pk, cards["b_only"].pk, desk["bare"].pk, published_before.pk]
        with django_capture_on_commit_callbacks(execute=True):
            body = post(desk["api"], "bulk-publish", {"ids": ids}).json()
        assert sorted(body["done"]) == sorted([cards["review"].pk, cards["returned"].pk, cards["b_only"].pk])
        refused = {row["product_id"]: (row["error"], row["missing"], row["name"]) for row in body["skipped"]}
        assert refused == {
            desk["bare"].pk: ("PRODUCT_INCOMPLETE", ["category"], desk["bare"].name),
            published_before.pk: ("PRODUCT_NOT_ON_REVIEW", [], published_before.name),
        }
        assert status(cards["review"]) == "PUBLISHED" and status(desk["bare"]) == "REVIEW"
        # одно письмо на партнёра, в нём все его карточки
        letters = {m.to[0]: m for m in mail.outbox}
        assert len(mail.outbox) == 2
        north = letters["north@plant-north.example"]
        assert north.subject == "Опубликованы карточки: 2"
        assert letters["south@plant-south.example"].subject == f"Карточка «{cards['b_only'].name}» опубликована"
        assert cards["review"].name in north.body and cards["returned"].name in north.body
        assert cards["b_only"].name not in north.body
        # у каждой карточки записано, кому ушло письмо
        assert desk["api"].get(f"{ITEMS}{cards['review'].pk}/").json()["partner_letter"]["decision"] == "published"

    def test_preview_names_what_goes_to_whom_and_changes_nothing(self, desk):
        cards = desk["cards"]
        ids = [cards["review"].pk, cards["b_only"].pk, desk["bare"].pk]
        body = post(desk["api"], "bulk-decision-preview", {"ids": ids, "decision": "published"}).json()
        assert body["count"] == 2
        notices = {row["partner"]["name"]: row for row in body["partners"]}
        assert set(notices) == {"Завод Север", "Завод Юг"}
        shown = notices["Завод Север"]["client_receives"]
        assert shown["recipients"][0]["channels"] == ["email"] and not shown["reaches_nobody"]
        assert notices["Завод Север"]["count"] == 1
        assert status(cards["review"]) == "REVIEW" and not mail.outbox

    def test_preview_subject_is_the_letter_that_goes(self, desk, django_capture_on_commit_callbacks):
        ids = [desk["cards"]["review"].pk]
        shown = post(desk["api"], "bulk-decision-preview", {"ids": ids, "decision": "published"}).json()
        with django_capture_on_commit_callbacks(execute=True):
            post(desk["api"], "bulk-publish", {"ids": ids})
        assert mail.outbox[0].subject == shown["partners"][0]["client_receives"]["title"]

    @pytest.mark.parametrize("api", ["reader_api", "filler_api"])
    def test_needs_catalog_publish(self, desk, api):
        ids = [desk["cards"]["review"].pk]
        assert post(desk[api], "bulk-publish", {"ids": ids}).status_code == 403
        assert post(desk[api], "bulk-return", {"ids": ids, "reason": "x"}).status_code == 403
        preview = {"ids": ids, "decision": "published"}
        assert post(desk[api], "bulk-decision-preview", preview).status_code == 403
        assert status(desk["cards"]["review"]) == "REVIEW"

    def test_a_foreign_card_of_a_limited_employee_is_refused_row_wise(self, desk):
        own_card, foreign = desk["cards"]["review"], desk["cards"]["b_only"]
        limited = make_staff(
            desk["own"], "supply", ["catalog.manage", "catalog.publish", "catalog.own_only"], label="rb-limited"
        )
        CompanyRelationship.objects.filter(company=desk["a"]).update(responsible=limited)
        body = post(client_for(limited), "bulk-publish", {"ids": [own_card.pk, foreign.pk]}).json()
        assert body["done"] == [own_card.pk]
        assert body["skipped"] == [
            {"product_id": foreign.pk, "name": None, "error": "PRODUCT_NOT_FOUND", "missing": []}
        ]
        assert status(foreign) == "REVIEW"

    def test_an_archived_card_is_refused_as_not_found(self, desk):
        card = desk["cards"]["review"]
        card.status = ProductStatus.objects.get(code="ARCHIVED")
        card.save(update_fields=["status", "updated_at"])
        body = post(desk["api"], "bulk-publish", {"ids": [card.pk]}).json()
        assert [row["error"] for row in body["skipped"]] == ["PRODUCT_NOT_FOUND"]
        assert status(card) == "ARCHIVED"

    def test_preview_counts_only_what_the_employee_may_publish_and_says_why_not(self, desk):
        cards = desk["cards"]
        alien, ownerless = cards["review"], cards["b_only"]
        Product.objects.filter(pk=alien.pk).update(owner_company=Company.objects.create(name="Другое общество"))
        Product.objects.filter(pk=ownerless.pk).update(owner_company=None)
        ids = [alien.pk, ownerless.pk, desk["bare"].pk, cards["published"].pk]
        body = post(desk["api"], "bulk-decision-preview", {"ids": ids, "decision": "published"}).json()
        assert body["count"] == 1  # ничью карточку публикация отдаёт своей компании — как и само действие
        assert {row["product_id"]: (row["error"], row["missing"]) for row in body["skipped"]} == {
            alien.pk: ("PRODUCT_NOT_YOURS", []),
            desk["bare"].pk: ("PRODUCT_INCOMPLETE", ["category"]),
            cards["published"].pk: ("PRODUCT_NOT_ON_REVIEW", []),
        }
        done = post(desk["api"], "bulk-publish", {"ids": ids}).json()
        assert done["done"] == [ownerless.pk]
        assert {r["product_id"]: r["error"] for r in done["skipped"]} == {
            r["product_id"]: r["error"] for r in body["skipped"]
        }

    @pytest.mark.parametrize("stored", [False, True])
    def test_the_subject_of_a_batch_letter_does_not_grow(self, desk, stored, django_capture_on_commit_callbacks):
        if stored:  # шаблон из редактора знает только имя и ссылку
            EmailTemplate.objects.create(
                key="partner_card_published",
                language="",
                subject="Карточка «{{ product_name }}» опубликована",
                text_body="Карточка «{{ product_name }}»: {{ card_url }}",
                html_body="",
                is_active=True,
            )
        source = desk["cards"]["review"]
        fields = ("domain_type", "uom", "category", "owner_company", "source_supplier", "status", "brand")
        crowd = [source.pk]
        for n in range(299):
            card = Product.objects.create(
                name=f"Кружка эмалированная {n}", hs_code=HS, **{f: getattr(source, f) for f in fields}
            )
            ProductReview.objects.create(product=card, submitted_by_contact=desk["a_contact"])
            crowd.append(card.pk)
        shown = post(desk["api"], "bulk-decision-preview", {"ids": crowd, "decision": "published"}).json()
        with django_capture_on_commit_callbacks(execute=True):
            body = post(desk["api"], "bulk-publish", {"ids": crowd}).json()
        assert len(body["done"]) == 300, body["skipped"][:2]
        (letter,) = mail.outbox
        assert letter.subject == shown["partners"][0]["client_receives"]["title"]
        assert len(letter.subject) <= 255
        assert ("(+299)" if stored else "Опубликованы карточки: 300") in letter.subject

    def test_more_than_the_limit_is_refused_not_cut(self, desk):
        assert post(desk["api"], "bulk-publish", {"ids": list(range(1, 502))}).status_code == 400


class TestReturn:
    def test_common_reason_one_letter_per_partner(self, desk, django_capture_on_commit_callbacks):
        cards = desk["cards"]
        ids = [cards["review"].pk, cards["returned"].pk, cards["published"].pk]
        with django_capture_on_commit_callbacks(execute=True):
            body = post(desk["api"], "bulk-return", {"ids": ids, "reason": "Добавьте фото изделий"}).json()
        assert sorted(body["done"]) == sorted(ids[:2])
        assert [row["error"] for row in body["skipped"]] == ["PRODUCT_NOT_ON_REVIEW"]
        assert status(cards["review"]) == "RETURNED"
        assert ProductReview.objects.get(product=cards["review"], decision="returned").reason == "Добавьте фото изделий"
        assert len(mail.outbox) == 1 and "Добавьте фото изделий" in mail.outbox[0].body
        assert ActivityLog.objects.filter(event_code="admin.product_review.letter_sent").count() == 2

    def test_reason_is_required(self, desk):
        response = post(desk["api"], "bulk-return", {"ids": [desk["cards"]["review"].pk], "reason": " "})
        assert response.status_code == 400 and response.json()["detail"] == "REVIEW_REASON_REQUIRED"
        assert status(desk["cards"]["review"]) == "REVIEW"
