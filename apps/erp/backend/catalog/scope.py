"""Область каталога сотрудника (ACCESS-CATALOG-SCOPE, решение владельца): весь каталог или только «своё».

«Своё» — карточки, автор которых этот сотрудник (запись происхождения, ADR-0034: `author_kind=employee`, `author_ref` —
его id; карточка из импорта прайса «своя» у того, кто запустил импорт), и все карточки поставщиков, назначенных ему
(`CompanyRelationship.responsible`): заведённые по данным поставщика (`source_supplier`) и принадлежащие ему
(`owner_company`). Карточка без автора (заведена до учёта происхождения) «своей» не считается.

Режим включает право `catalog.own_only` у сотрудника (в Платформе — отметка «Каталог: свои карточки и назначенные
поставщики» на странице человека); без права — весь каталог, как было. Право берётся по роли человека: суперпользователь без роли ограничения не имеет
(RESP-3: администратора в правилах нет, право решает роль).
Это единственное место, где решается, какие карточки видит человек: списки, карточка, поиск, выгрузка, выбор в расчёте
и остатки берут карточки через `scope_products`.
"""

from __future__ import annotations

from django.db.models import Q, QuerySet

from accounts.services.permissions import holds_by_role
from core.models.provenance import AuthorKind

OWN_ONLY = "catalog.own_only"


def is_own_only(user) -> bool:
    """Сотрудник ограничен «своим» каталогом: у него по роли право `catalog.own_only` (RESP-3: без поправки на суперпользователя)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    # Ответ держится на объекте пользователя: он живёт один запрос, а проверка идёт на каждую карточку списка и импорта.
    cached = getattr(user, "_catalog_own_only", None)
    if cached is None:
        cached = holds_by_role(user, OWN_ONLY)
        user._catalog_own_only = cached
    return cached


def _assigned_suppliers(user) -> QuerySet:
    from parties.models import CompanyRelationship, RelationshipRole

    return CompanyRelationship.objects.filter(role=RelationshipRole.PARTNER, responsible=user).values("company_id")


def own_cards_q(user, prefix: str = "") -> Q:
    """Условие «своя карточка или карточка назначенного поставщика»; `prefix` — путь к Product (`product__`)."""
    assigned = _assigned_suppliers(user)
    return (
        Q(**{f"{prefix}author_kind": AuthorKind.EMPLOYEE, f"{prefix}author_ref": str(user.pk)})
        | Q(**{f"{prefix}source_supplier_id__in": assigned})
        | Q(**{f"{prefix}owner_company_id__in": assigned})
    )


def scope_products(queryset: QuerySet, user, *, prefix: str = "") -> QuerySet:
    """Карточки, которые сотрудник видит: весь набор или только «своё»."""
    if not is_own_only(user):
        return queryset
    return queryset.filter(own_cards_q(user, prefix))


def product_in_scope(user, product) -> bool:
    """Одна карточка в области сотрудника (для проверок по id)."""
    if not is_own_only(user):
        return True
    from catalog.models import Product

    return Product.objects.filter(pk=product.pk).filter(own_cards_q(user)).exists()


def scope_tech_docs(queryset: QuerySet, user) -> QuerySet:
    """Технические документы: привязанные к карточке вне области скрыты; документы заявки без карточки видны."""
    if not is_own_only(user):
        return queryset
    return queryset.filter(Q(product__isnull=True) | Q(own_cards_q(user, "product__")))
