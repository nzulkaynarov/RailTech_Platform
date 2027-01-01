"""Публикация карточки товара ВЛАДЕЛЬЦЕМ при достигнутой полноте.

До волны A публиковать мог только платформенный оператор (`bulk_publish` под `IsPlatformAdmin`),
и продавец не мог выпустить в каталог даже собственную карточку. Эталон обратный: у Amazon
Business, Alibaba и Shopify публикует ВЛАДЕЛЕЦ товара, а площадка модерирует пост-фактум и по
сигналам — иначе каталог не наполняется никогда.

Роль «проверяющего» играет не человек, а детерминированный порог полноты (Akeneo): пока не
заполнено обязательное для домена, кнопка недоступна и интерфейс прямо говорит, чего не хватает.
"""

from __future__ import annotations

from django.db import transaction

from core import provenance
from core.models import FieldOrigin

from .completeness import completeness
from .models import ProductReview
from .review_flow import close_pending_review

#: Максимум карточек за один пакетный вызов — та же граница, что у платформенного bulk_publish.
MAX_BATCH = 500


def can_manage(user, product, *, permission: str = "catalog.manage") -> bool:
    """Право распоряжаться карточкой (N3: слой `catalog.*` действующий, не декоративный).

    Продавец: членство владельца + пермишен CompanyRole (`catalog.manage` для правок,
    `catalog.publish` для публикации; legacy-фолбэк без роли — в member_has_permission).
    Суперпользователь — по своим ролям, как все (RESP-3); ничья карточка и карточка чужой компании — его: больше некому.
    """
    owner_id = getattr(product, "owner_company_id", None)
    if not owner_id:
        return bool(getattr(user, "is_superuser", False))
    from accounts.services.permissions import member_has_permission

    return member_has_permission(user, owner_id, permission)


def holds(user, permission: str) -> bool:
    """Право каталога у сотрудника вообще (без привязки к карточке) — по нему экран показывает пакетные действия."""
    from accounts.services.permissions import staff_has_permission

    return staff_has_permission(user, permission)


@transaction.atomic
def publish_product(product, actor) -> tuple[object | None, str | None]:
    """Опубликовать одну карточку. Возвращает `(product, error_code)`."""
    from .models import ProductStatus

    # Публикация — отдельная способность (`catalog.publish`): наполнять карточку может
    # менеджер каталога, а выпускать в общий каталог — тот, кому это доверено.
    if not can_manage(actor, product, permission="catalog.publish"):
        return None, "PRODUCT_NOT_YOURS"
    report = completeness(product)
    if not report["is_publishable"]:
        # Код ошибки называет НЕДОСТАЮЩЕЕ — пользователь не должен гадать, как у волны E2
        # с обязательными блоками шаблона (`TEMPLATE_MISSING_REQUIRED_BLOCKS`).
        return None, "PRODUCT_INCOMPLETE:" + ",".join(item["code"] for item in report["missing"])
    published = ProductStatus.objects.filter(code="PUBLISHED").first()
    if published is None:
        return None, "PRODUCT_STATUS_MISSING"
    product.status = published
    provenance.save_changes(
        product,
        update_fields=["status", "updated_at"],
        origin=provenance.Origin.manual(),
        author=provenance.Author.employee(actor),
    )
    # Карточка партнёра на проверке: публикация закрывает проверку решением «опубликована» (PART-2)
    close_pending_review(product, ProductReview.Decision.PUBLISHED, actor)
    return product, None


@transaction.atomic
def unpublish_product(product, actor) -> tuple[object | None, str | None]:
    """Снять карточку с витрины: PUBLISHED → DRAFT. Возвращает `(product, error_code)`.

    R2 (аудит §D10): до этой волны публикация была улицей с односторонним движением —
    выпустить карточку продавец мог, а убрать (ошибка в цене, товар закончился навсегда,
    юридическая претензия) — нет. Эталон Shopify: Active → Draft двусторонне.

    Право то же, что у публикации (`catalog.publish`): кто выпускает на витрину, тот и
    снимает.
    """
    from .models import ProductStatus

    if not can_manage(actor, product, permission="catalog.publish"):
        return None, "PRODUCT_NOT_YOURS"
    if getattr(product.status, "code", None) != "PUBLISHED":
        return None, "PRODUCT_NOT_PUBLISHED"
    draft = ProductStatus.objects.filter(code="DRAFT").first()
    if draft is None:
        return None, "PRODUCT_STATUS_MISSING"
    product.status = draft
    provenance.save_changes(
        product,
        update_fields=["status", "updated_at"],
        origin=provenance.Origin.manual(),
        author=provenance.Author.employee(actor),
    )
    close_pending_review(product, ProductReview.Decision.CANCELLED, actor)  # снятая карточка не ждёт проверки (PART-2)
    return product, None


@transaction.atomic
def archive_product(product, actor) -> tuple[object | None, str | None]:
    """Убрать карточку в архив (любой статус → ARCHIVED). Возвращает `(product, error_code)`.

    Архив отделён от снятия с публикации (Shopify: Archive — отдельное, ОБРАТИМОЕ действие):
    Draft — «ещё готовится», Archive — «больше не работаем». Право — `catalog.manage`
    (распоряжение составом каталога, не витриной).
    """
    from .models import ProductStatus

    if not can_manage(actor, product, permission="catalog.manage"):
        return None, "PRODUCT_NOT_YOURS"
    if getattr(product.status, "code", None) == "ARCHIVED":
        return None, "PRODUCT_ALREADY_ARCHIVED"
    archived = ProductStatus.objects.filter(code="ARCHIVED").first()
    if archived is None:
        return None, "PRODUCT_STATUS_MISSING"
    product.status = archived
    provenance.save_changes(
        product,
        update_fields=["status", "updated_at"],
        origin=provenance.Origin.manual(),
        author=provenance.Author.employee(actor),
    )
    close_pending_review(product, ProductReview.Decision.CANCELLED, actor)
    return product, None


def _status_before_archive(product, archived):
    """Статус, в котором карточка была до архива, — из журнала происхождения (`previous_value` последней записи о статусе, если это переход в архив)."""
    from .models import ProductStatus

    move = (
        FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(product.pk), field="status")
        .order_by("-id")
        .first()
    )
    # верим последней записи о статусе, только если она и есть переход в архив
    if move is None or move.value != archived.pk:
        return None
    previous = move.previous_value
    if not isinstance(previous, int) or previous == archived.pk:
        return None
    return ProductStatus.objects.filter(pk=previous).first()


@transaction.atomic
def restore_product(product, actor) -> tuple[object | None, str | None]:
    """Вернуть карточку из архива в тот статус, в котором она была до архива.

    Опубликованная возвращается опубликованной, если проходит проверку публикации и у пользователя есть право
    `catalog.publish`; иначе — в черновики (`product.restored_as_draft = True`: показать «вернули черновиком»).
    Всё остальное и карточка без записи о прежнем статусе — черновик. Закрытые архивом проверки партнёра остаются закрытыми.
    """
    from .models import ProductStatus

    if not can_manage(actor, product, permission="catalog.manage"):
        return None, "PRODUCT_NOT_YOURS"
    if getattr(product.status, "code", None) != "ARCHIVED":
        return None, "PRODUCT_NOT_ARCHIVED"
    draft = ProductStatus.objects.filter(code="DRAFT").first()
    if draft is None:
        return None, "PRODUCT_STATUS_MISSING"
    target = draft
    was_published = False
    previous = _status_before_archive(product, product.status)
    if previous is not None and previous.code == "PUBLISHED":
        was_published = True
        if can_manage(actor, product, permission="catalog.publish") and completeness(product)["is_publishable"]:
            target = previous
    product.status = target
    provenance.save_changes(
        product,
        update_fields=["status", "updated_at"],
        origin=provenance.Origin.manual(),
        author=provenance.Author.employee(actor),
    )
    product.restored_as_draft = was_published and target is draft
    return product, None


def delete_product(product, actor) -> tuple[bool, str | None, dict]:
    """Удалить карточку насовсем. Возвращает `(удалена, код_отказа, extra)`.

    Не удаляется карточка, на которую ссылается документ или склад (`catalog.usage`): отказ
    `PRODUCT_IN_DOCUMENTS` и `used_in` в `extra` — где она используется, тогда остаётся «В архив».
    Проверка и удаление — в одной транзакции под блокировкой карточки: документ не успеет сослаться между ними.
    Право — `catalog.manage` на карточку (как у архива). След — запись журнала `admin.catalog.product.delete`.
    """
    from django.db.models import ProtectedError

    from .desk.audit import record, snapshot
    from .models import Product
    from .usage import product_usage

    if not can_manage(actor, product, permission="catalog.manage"):
        return False, "PRODUCT_NOT_YOURS", {}
    try:
        with transaction.atomic():
            locked = Product.objects.select_for_update().filter(pk=product.pk).first()
            if locked is None:
                return False, "PRODUCT_NOT_FOUND", {}
            used_in = product_usage(locked)
            if used_in:
                return False, "PRODUCT_IN_DOCUMENTS", {"used_in": used_in}
            before = snapshot(locked, ("name", "sku", "status"))
            pk, label = locked.pk, str(locked)
            locked.delete()
    except ProtectedError:
        return False, "PRODUCT_IN_DOCUMENTS", {"used_in": product_usage(product)}
    # карточки уже нет: запись журнала хранит её id и название
    stub = type("Deleted", (), {"pk": pk, "__str__": lambda self: label})()
    record(
        actor,
        entity="catalog.product",
        instance=stub,
        event="delete",
        action="delete",
        before=before,
        after=None,
    )
    return True, None, {}


def restore_many(product_ids, actor) -> dict:
    """Пакетный возврат из архива с построчным отчётом `{restored, drafted, skipped}`."""
    from .models import Product
    from .scope import scope_products

    ids = list(dict.fromkeys(product_ids))[:MAX_BATCH]
    restored: list[int] = []
    drafted: list[int] = []
    skipped: list[dict] = []
    for product in scope_products(Product.objects.filter(pk__in=ids), actor).select_related("status"):
        _card, error = restore_product(product, actor)
        if error:
            skipped.append({"product_id": product.pk, "error": error})
        else:
            restored.append(product.pk)
            if getattr(product, "restored_as_draft", False):
                drafted.append(product.pk)
    return {"restored": restored, "drafted": drafted, "skipped": skipped}


def archive_many(product_ids, actor) -> dict:
    """Пакетный архив с ПОСТРОЧНЫМ отчётом `{archived: [...], skipped: [{product_id, error}]}`.

    Тот же контракт частичного успеха, что у publish_many: смесь своих и чужих карточек не
    валит всю пачку — чужие честно перечисляются в skipped.
    """
    from .models import Product
    from .scope import scope_products

    ids = list(dict.fromkeys(product_ids))[:MAX_BATCH]
    archived: list[int] = []
    skipped: list[dict] = []
    for product in scope_products(Product.objects.filter(pk__in=ids), actor).select_related("status"):
        _card, error = archive_product(product, actor)
        if error:
            skipped.append({"product_id": product.pk, "error": error})
        else:
            archived.append(product.pk)
    return {"archived": archived, "skipped": skipped}


def publish_many(product_ids, actor) -> dict:
    """Пакетная публикация: владелец прямо просил «массово или единично».

    Возвращает `{published: [...], skipped: [{id, error}]}` — частичный успех честнее отказа
    всей пачки: у Akeneo и Shopify пакетное действие тоже отчитывается построчно.
    """
    from .models import Product
    from .scope import scope_products

    ids = list(dict.fromkeys(product_ids))[:MAX_BATCH]
    published: list[int] = []
    skipped: list[dict] = []
    scoped = scope_products(Product.objects.filter(pk__in=ids), actor)
    for product in scoped.select_related("status", "domain_type", "uom", "category"):
        _card, error = publish_product(product, actor)
        if error:
            skipped.append({"id": product.pk, "error": error})
        else:
            published.append(product.pk)
    return {"published": published, "skipped": skipped}
