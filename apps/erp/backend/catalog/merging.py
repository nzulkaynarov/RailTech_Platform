"""Слияние карточек-дублей: две записи об одной детали становятся одной.

Дубли неизбежны по построению: у каждого продавца своя карточка (гибрид Grainger), позиция
приходит из заявок под разными именами («Подшипник буксовый 30-232726Е2М» и «Подшипник 232726
(буксовый узел)»), а точный ключ (артикул или ГОСТ) есть не всегда. Автоматически такие
карточки не склеиваются — «подшипник буксовый» есть у каждого второго, и ложное слияние стоит
дороже дубля.

Эталон: Akeneo и Pimcore дают ручное слияние с выбором «выжившей» записи; у Salesforce и
HubSpot дедупликация контактов устроена так же — система ПРЕДЛАГАЕТ, человек решает.

Правила слияния:

* **Выжившая карточка сохраняет свою идентичность** (SKU, номер, статус) — на неё уже могут
  ссылаться строки КП и офферы.
* **Пустые поля выжившей дозаполняются** из поглощаемой: слияние обязано ДОБАВЛЯТЬ знание,
  а не терять его.
* **Спрос суммируется** — иначе очередь наполнения потеряет накопленную статистику.
* **Ссылки переезжают**: офферы и строки КП начинают указывать на выжившую.
* **Поглощённая уходит в АРХИВ, а не удаляется** — на неё могут ссылаться исторические
  документы, а удаление истории запрещено (то же правило, что у выпущенных документов).
"""

from __future__ import annotations

from django.db import transaction

from core import provenance

#: Поля, которые дозаполняются в выжившей карточке из поглощаемой (только если пусты).
MERGEABLE_TEXT_FIELDS = (
    "description",
    "manufacturer_part_number",
    "gost_drawing",
    "hs_code",
)
MERGEABLE_FK_FIELDS = ("category", "uom", "brand", "domain_type", "source_deal")


def can_merge(user, product) -> bool:
    from catalog.publishing import can_manage

    return can_manage(user, product)


@transaction.atomic
def merge_products(survivor, duplicate, actor) -> tuple[object | None, str | None]:
    """Слить `duplicate` в `survivor`. Возвращает `(survivor, error_code)`."""
    from catalog.models import ProductStatus, SupplierOffer
    from crm.models import QuoteItem

    if survivor.pk == duplicate.pk:
        return None, "MERGE_SAME_PRODUCT"
    if not (can_merge(actor, survivor) and can_merge(actor, duplicate)):
        return None, "PRODUCT_NOT_YOURS"
    # Платформа сводит карточки РАЗНЫХ продавцов в мастер-запись; продавец — только свои.
    same_owner = survivor.owner_company_id == duplicate.owner_company_id
    if not same_owner and not getattr(actor, "is_superuser", False):
        return None, "MERGE_CROSS_COMPANY_FORBIDDEN"

    updated: list[str] = []
    for field in MERGEABLE_TEXT_FIELDS:
        if not (getattr(survivor, field, "") or "").strip() and (getattr(duplicate, field, "") or "").strip():
            setattr(survivor, field, getattr(duplicate, field))
            updated.append(field)
    for field in MERGEABLE_FK_FIELDS:
        if getattr(survivor, f"{field}_id", None) is None and getattr(duplicate, f"{field}_id", None) is not None:
            setattr(survivor, f"{field}_id", getattr(duplicate, f"{field}_id"))
            updated.append(field)

    # Спрос — накопленная статистика очереди наполнения, её нельзя терять при слиянии.
    survivor.demand_count = (survivor.demand_count or 0) + (duplicate.demand_count or 0)
    updated.append("demand_count")
    last_seen = max(filter(None, [survivor.last_requested_at, duplicate.last_requested_at]), default=None)
    if last_seen:
        survivor.last_requested_at = last_seen
        updated.append("last_requested_at")
    survivor.save(update_fields=list(dict.fromkeys(updated)) + ["updated_at"])

    # Ссылки переезжают: иначе оффер и строка КП остались бы висеть на архивной карточке.
    SupplierOffer.objects.filter(product=duplicate).update(product=survivor)
    QuoteItem.objects.filter(product=duplicate).update(product=survivor)
    from supply.models import SupplierOrderLine

    SupplierOrderLine.objects.filter(product=duplicate).update(product=survivor)  # ADR-0027: и заказы поставщику
    from finance.models import InvoiceItem

    InvoiceItem.objects.filter(product=duplicate).update(product=survivor)  # и строки счетов (акт читает их же)

    archived = ProductStatus.objects.filter(code="ARCHIVED").first()
    if archived is None:
        return None, "PRODUCT_STATUS_MISSING"
    duplicate.status = archived
    # Слияние — тоже переход в архив: он должен быть в журнале, иначе возврат возьмёт прежнюю запись о статусе
    provenance.save_changes(
        duplicate,
        update_fields=["status", "updated_at"],
        origin=provenance.Origin.manual(),
        author=provenance.Author.employee(actor),
    )
    from .models import ProductReview
    from .review_flow import close_pending_review

    close_pending_review(duplicate, ProductReview.Decision.CANCELLED)  # слитый дубль не ждёт проверки (PART-2)
    return survivor, None


def duplicate_suggestions(owner_company, limit: int = 20) -> list[dict]:
    """Группы вероятных дублей ОДНОГО владельца: `[{survivor, duplicates}]` (N4).

    Ключи — те же, что у дедупликации кандидатов (Grainger/Würth): бренд+артикул, ГОСТ/чертёж,
    точное имя без регистра. По ПОХОЖЕМУ имени не группируем — «подшипник буксовый» есть у
    каждого второго, ложное слияние дороже дубля. Выжившая — старейшая карточка (на неё уже
    могут ссылаться строки КП); система ПРЕДЛАГАЕТ, человек решает.
    """
    from catalog.models import Product

    cards = list(
        Product.objects.filter(owner_company=owner_company)
        .exclude(status__code="ARCHIVED")
        .select_related("status")
        .order_by("pk")
        .values("pk", "name", "name_key", "manufacturer_part_number", "gost_drawing", "brand_id", "status__code")
    )

    groups: dict[tuple, list[dict]] = {}
    for card in cards:
        mpn = (card["manufacturer_part_number"] or "").strip().lower()
        gost = (card["gost_drawing"] or "").strip().lower()
        if mpn:
            key = ("mpn", card["brand_id"], mpn)
        elif gost:
            key = ("gost", gost)
        else:
            key = ("name", card["name_key"] or (card["name"] or "").strip().lower())
        groups.setdefault(key, []).append(card)

    def _row(card):
        return {"id": card["pk"], "name": card["name"], "status_code": card["status__code"]}

    suggestions = []
    for members in groups.values():
        if len(members) < 2:
            continue
        suggestions.append({"survivor": _row(members[0]), "duplicates": [_row(m) for m in members[1:]]})
        if len(suggestions) >= limit:
            break
    return suggestions
