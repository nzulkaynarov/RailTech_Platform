"""Две отправки партнёра одновременно — настоящие соединения Postgres.

Первая держит блокировку строк карточек, пока вторая уже пришла за ними. Вторая обязана дождаться и ответить как повтор
после первой: «все» — пустым итогом, по `ids` — построчным отказом. Чтение статуса соединением в самом запросе с
блокировкой давало после ожидания пустой статус и 500. Данные коммитятся вручную и удаляются в `finally` — как в
`test_part3_review_race.py`.
"""

from __future__ import annotations

import threading
import time

import pytest
from django.db import connection
from parties.models import Company, CompanyRelationship, Contact
from portal.services import partner_products as products
from portal.tests.partner_world import make_card, make_partner, status_row

from accounts.testing import make_own_company
from catalog.models import Product, ProductReview

TAG = "race-submit"


@pytest.mark.parametrize("mode", ["all", "ids"])
def test_parallel_submit_answers_like_a_repeat(django_db_setup, django_db_blocker, monkeypatch, settings, mode):
    with django_db_blocker.unblock():
        for code in ("DRAFT", "REVIEW", "RETURNED", "PUBLISHED"):
            status_row(code)
        own = make_own_company(Company.objects.create(name=f"{TAG} own", inn="420000001"))
        settings.OWN_COMPANY_ID = own.pk
        partner, contact = make_partner(f"{TAG} partner", "420000002", f"{TAG}@partner.example")
        card = make_card(f"{TAG} card", "DRAFT", source=partner, owner=own)
        try:
            ids = None if mode == "all" else [card.pk]
            first, second = _two_at_once(partner, contact, ids, monkeypatch)
            assert first == ([card.pk], [])
            refusal = [] if mode == "all" else [{"id": card.pk, "code": "PRODUCT_NOT_SUBMITTABLE"}]
            assert second == ([], refusal)
            assert ProductReview.objects.filter(product=card).count() == 1
        finally:
            ProductReview.objects.filter(product=card).delete()
            Product.objects.filter(pk=card.pk).delete()
            CompanyRelationship.objects.filter(company=partner).delete()
            Contact.objects.filter(company=partner).delete()
            partner.delete()
            own.delete()
            connection.close()


def _two_at_once(partner, contact, ids, monkeypatch):
    locked = threading.Event()
    real_close = products.close_pending_reviews

    def slow_close(*args, **kwargs):
        if threading.current_thread().name == "first":
            locked.set()
            time.sleep(1.5)  # строки заблокированы: вторая отправка приходит и ждёт
        return real_close(*args, **kwargs)

    monkeypatch.setattr(products, "close_pending_reviews", slow_close)
    results: dict = {}

    def run():
        try:
            results[threading.current_thread().name] = products.submit_for_review(
                company=partner, contact=contact, ids=ids
            )
        except Exception as error:  # noqa: BLE001 — исход потока разбирает тест
            results[threading.current_thread().name] = error
        finally:
            connection.close()

    first = threading.Thread(target=run, name="first")
    second = threading.Thread(target=run, name="second")
    first.start()
    assert locked.wait(15), results
    second.start()
    first.join(30)
    second.join(30)
    return results["first"], results["second"]
