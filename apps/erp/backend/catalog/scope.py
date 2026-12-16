"""Область каталога сотрудника (ACCESS-CATALOG-SCOPE, решение владельца): весь каталог или только «своё».

«Своё» — карточки, автор которых этот сотрудник (запись происхождения, ADR-0034: `author_kind=employee`, `author_ref` —
его id; карточка из импорта прайса «своя» у того, кто запустил импорт), и все карточки поставщиков, назначенных ему
(`CompanyRelationship.responsible`): заведённые по данным поставщика (`source_supplier`) и принадлежащие ему
(`owner_company`). Карточка без автора (заведена до учёта происхождения) «своей» не считается.

Режим включает право `catalog.own_only` у сотрудника (в Платформе — отметка «Каталог: свои карточки и назначенные
поставщики» на странице человека); без права — весь каталог, как было. Администратор (`is_superuser`) не ограничен.
Это единственное место, где решается, какие карточки видит человек: списки, карточка, поиск, выгрузка, выбор в расчёте
и остатки берут карточки через `scope_products`.
"""

from __future__ import annotations

from django.db.models import Q, QuerySet

from accounts.services.permissions import member_has_permission
from core.models.provenance import AuthorKind
from core.tenant import own_company_id

OWN_ONLY = "catalog.own_only"


def is_own_only(user) -> bool:
    """Сотрудник ограничен «своим» каталогом: у него право `catalog.own_only`, он не администратор."""
    if user is None or not getattr(user, "is_authenticated", False) or getattr(user, "is_superuser", False):
        return False
    company_id = own_company_id()
    return bool(company_id) and member_has_permission(user, company_id, OWN_ONLY)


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
