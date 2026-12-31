"""CATALOG-REVIEW-BATCH-1: очередь проверки партнёров пакетами — категория, публикация, возврат.

Каждая карточка проходит тот же путь, что и по одной (`desk.items`: область сотрудника, право, порог полноты, блокировка
строки), отказ — построчный. Отличие одно: партнёр получает одно письмо на пакет, а не письмо на карточку.
"""

from __future__ import annotations

from collections.abc import Callable

from django.db import transaction

from catalog import review_queue
from catalog.completeness import completeness
from catalog.desk import items
from catalog.models import Product
from catalog.publishing import can_manage
from catalog.review_queue import CODE_REVIEW
from catalog.scope import scope_products
from core.tenant import own_company_id

NOT_FOUND = "PRODUCT_NOT_FOUND"


def _cards(ids, user) -> list[tuple[int, Product | None]]:
    """Выбранные карточки по возрастанию id (одинаковый порядок блокировок у параллельных пакетов); чужой и
    несуществующий id неразличимы — `None`."""
    wanted = sorted(set(ids))
    found = {
        product.pk: product
        for product in scope_products(Product.objects.exclude(status__code="ARCHIVED"), user)
        .select_related("domain_type", "uom", "category", "status", "brand", "source_supplier")
        .filter(pk__in=wanted)
    }
    return [(pk, found.get(pk)) for pk in wanted]


def _skip(pk: int, product: Product | None, error: str, missing: list[str] | None = None) -> dict:
    return {"product_id": pk, "name": product.name if product else None, "error": error, "missing": missing or []}


def _each(ids, user, act: Callable[[Product], None]) -> dict:
    """Пройти выбранные; каждая карточка — в своей точке сохранения, отказ не трогает остальные."""
    done: list[int] = []
    skipped: list[dict] = []
    for pk, product in _cards(ids, user):
        if product is None:
            skipped.append(_skip(pk, None, NOT_FOUND))
            continue
        try:
            with transaction.atomic():
                act(product)
        except items.ItemError as error:
            missing = []
            if error.code == "PRODUCT_INCOMPLETE":
                missing = [item["code"] for item in completeness(product)["missing"]]
            skipped.append(_skip(pk, product, NOT_FOUND if error.code == "NOT_FOUND" else error.code, missing))
        else:
            done.append(pk)
    return {"done": done, "skipped": skipped}


def set_category(ids, category_id: int, user) -> dict:
    items._category(category_id)  # неизвестная категория — отказ всего запроса, а не каждой строки

    def act(product: Product) -> None:
        fresh = _locked(product.pk)
        _on_review(fresh)
        items.update_item(fresh, {"category_id": category_id}, user)

    return _each(ids, user, act)


def _locked(pk: int) -> Product:
    """Свежая строка под блокировкой: выборка пакета могла устареть, пока шли предыдущие карточки, а `update_item`
    сохраняет карточку целиком. Сначала блокировка без соединений, потом чтение — с соединённым статусом PostgreSQL после
    ожидания потерял бы строку, у которой статус сменили."""
    list(Product.objects.select_for_update().filter(pk=pk).values_list("pk", flat=True))
    return Product.objects.select_related("status", "uom", "domain_type").get(pk=pk)


def _on_review(product: Product) -> None:
    if getattr(product.status, "code", None) != CODE_REVIEW:
        raise items.ItemError("PRODUCT_NOT_ON_REVIEW")


@transaction.atomic
def publish_cards(ids, user) -> dict:
    letters: list[Product] = []

    def act(product: Product) -> None:
        _on_review(product)
        items.set_published(product, True, user, letters=letters)

    report = _each(ids, user, act)
    _tell(letters, "published", user)
    return report


@transaction.atomic
def give_back(ids, reason: str, user) -> dict:
    try:
        review_queue.clean_return(reason, None)
    except review_queue.ReviewError as error:
        raise items.ItemError(error.code) from None
    letters: list[Product] = []
    report = _each(ids, user, lambda product: items.return_item(product.pk, {"reason": reason}, user, letters=letters))
    _tell(letters, "returned", user, reason=str(reason).strip())
    return report


def _tell(products: list[Product], decision: str, user, *, reason: str = "") -> None:
    """Одно письмо на партнёра после фиксации транзакции."""
    if not products:
        return
    from portal.services.partner_decision_mail import notify_decisions

    transaction.on_commit(lambda: notify_decisions(products, decision, reason=reason, actor=user))


def _refusal(product: Product, decision: str, user) -> tuple[str, list[str]] | None:
    """Почему карточка не пройдёт решение — в том же порядке, в каком откажет само действие."""
    on_review = getattr(product.status, "code", None) == CODE_REVIEW
    if decision == "published":
        if not on_review:
            return "PRODUCT_NOT_ON_REVIEW", []
        # публикация отдаёт ничью карточку своей компании (`set_published`) — считаем так же, без записи
        if product.owner_company_id is None:
            product.owner_company_id = own_company_id()
    if not can_manage(user, product, permission="catalog.publish"):
        return "PRODUCT_NOT_YOURS", []
    if not on_review:
        return "PRODUCT_NOT_ON_REVIEW", []
    if decision == "published":
        report = completeness(product)
        if not report["is_publishable"]:
            return "PRODUCT_INCOMPLETE", [item["code"] for item in report["missing"]]
    return None


def preview(ids, decision: str, user) -> dict:
    """Что будет при решении: сколько карточек примет его, кто не пройдёт и что получит каждый партнёр. Ничего не меняет."""
    from portal.services import auto_messages

    ready: list[Product] = []
    skipped: list[dict] = []
    for pk, product in _cards(ids, user):
        if product is None:
            skipped.append(_skip(pk, None, NOT_FOUND))
            continue
        refusal = _refusal(product, decision, user)
        if refusal:
            skipped.append(_skip(pk, product, *refusal))
        else:
            ready.append(product)
    # письмо о публикации уходит, только когда закрывается открытая проверка (как у одной карточки)
    told = [p for p in ready if decision == "returned" or items._closes_partner_review(p)]
    by_partner: dict[int, list[Product]] = {}
    for product in told:
        if product.source_supplier_id:
            by_partner.setdefault(product.source_supplier_id, []).append(product)
    partners = [
        {
            "partner": {"id": pk, "name": cards[0].source_supplier.name},
            "count": len(cards),
            "client_receives": auto_messages.describe_partner_cards(cards, decision),
        }
        for pk, cards in by_partner.items()
    ]
    partners.sort(key=lambda row: row["partner"]["name"])
    return {"count": len(ready), "partners": partners, "skipped": skipped}
