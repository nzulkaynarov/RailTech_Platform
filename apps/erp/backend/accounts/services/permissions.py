import logging
from typing import Optional

from django.core.exceptions import ImproperlyConfigured

from ..constants import ALL_PERMISSIONS
from ..models import CustomUser

logger = logging.getLogger(__name__)

_CATALOG = frozenset(ALL_PERMISSIONS)

#: What the platform owner (an ERP superuser) has without any role: sections, settings and the granting of rights.
#: Every other code acts on an object (request, deal, quote, calculation, payment, card) and needs the role (RESP-3).
SUPERUSER_PERMISSIONS = frozenset(
    {
        "settings.edit",
        "settings.charge_templates",
        "team.manage",
        "data.export",
        "deal.read",
        "people.read",
        "catalog.read",
        "finance.view",
        "quote.view_cost_margin",
    }
)


# ──────────────────────────────────────────────────────────────────────────
# Actor-level guards for business services
#
# ERP — бэк-офис одной компании (BUSINESS §3.3: «продавец один — компания-владелец»).
# Маршрутизация заявок между продавцами («скрытая конкуренция», заголовок контекста
# покупатель / продавец) удалена в M1-ERP-02 волна 3: продавец любой сделки — своя
# компания (`core.tenant.own_company_id`), сотрудник — её активный участник, а что ему можно —
# решают права роли (`member_has_permission`).
# ──────────────────────────────────────────────────────────────────────────


def is_member_of(user: "CustomUser", company_id: int, *, capability: Optional[str] = None) -> bool:
    """True if user is an active CompanyMember of the given company.

    If `capability` is 'sell', also checks the membership's can_sell flag. OWNER distributes it in
    the team; a member without the flag must be refused at the service layer even if the company
    has the matching CompanyType. Покупательской стороны в ERP нет (FIX-13): клиент — контакт
    портала, а не участник компании.
    """
    if capability not in (None, "sell"):
        # Покупательской способности ("buy") больше нет — молчаливое «True» открыло бы дверь.
        raise ValueError(f"unknown capability {capability!r}")
    if not user or not user.is_authenticated:
        return False
    qs = user.memberships.filter(company_id=company_id, is_active=True)
    membership = qs.first()
    if membership is None:
        return False
    if capability == "sell":
        return bool(membership.can_sell)
    return True


def _own_company_for(user: "CustomUser") -> Optional[int]:
    """`own_company_id`; while it cannot be told apart (several sellers, no setting) the superuser still gets an answer
    (none) instead of an error, so that he can reach the settings and fix it."""
    from core.tenant import own_company_id

    try:
        return own_company_id()
    except ImproperlyConfigured:
        if getattr(user, "is_superuser", False):
            return None
        raise


def staff_permissions(user: "CustomUser") -> frozenset:
    """Действующие права сотрудника бэк-офиса — объединение прав всех его ролей в своей компании.

    Суперпользователь (владелец платформы) — права своих ролей плюс разделы, настройки и выдача прав
    (`SUPERUSER_PERMISSIONS`). Не сотрудник своей компании (пользователь без компании) — пусто. Никаких выводов из должности OWNER или флагов `can_sell` (сняты в M1-ERP-05):
    нет роли — нет права. Коды вне каталога
    (`accounts.constants.Permission`) отбрасываются.
    """
    if not user or not user.is_authenticated:
        return frozenset()
    if getattr(user, "is_superuser", False):
        return role_permissions(user) | SUPERUSER_PERMISSIONS
    return role_permissions(user)


def role_permissions(user: "CustomUser") -> frozenset:
    """Права сотрудника только по его ролям в своей компании — без поправки на суперпользователя (RESP-3).

    Для правил «кто действует вместо ведущего»: администратора в них нет, распоряжается держатель возможности, выданной
    человеку. Суперпользователь без роли получает пусто (отказ называет тех, кто может), с ролью — права роли."""
    if not user or not user.is_authenticated:
        return frozenset()
    company_id = _own_company_for(user)
    if company_id is None:
        return frozenset()
    from ..models import CompanyRole

    role_codes = CompanyRole.objects.filter(
        company_id=company_id, members__user=user, members__company_id=company_id, members__is_active=True
    ).values_list("permissions", flat=True)
    return frozenset({code for permissions in role_codes for code in (permissions or [])} & _CATALOG)


def holds_by_role(user: "CustomUser", perm) -> bool:
    """Держит ли человек право `perm` (или одно из набора) по своей роли — суперпользователь без роли не держит,
    служебная запись не держит (RESP-3)."""
    if getattr(user, "is_service", False):
        return False  # служебная запись не распоряжается: её нет среди держателей (как в `holder_ids`)
    granted = role_permissions(user)
    if isinstance(perm, (tuple, list, set, frozenset)):
        return any(code in granted for code in perm)
    return perm in granted


def member_holds_by_role(user: "CustomUser", company_id: int, perm: str) -> bool:
    """`member_has_permission` для правил объекта (RESP-3): право `perm` по роли в своей компании `company_id`,
    суперпользователь без роли не проходит."""
    if not user or not user.is_authenticated or not company_id:
        return False
    from core.tenant import own_company_id

    return company_id == own_company_id() and holds_by_role(user, perm)


def staff_has_permission(user: "CustomUser", perm) -> bool:
    """Есть ли у сотрудника бэк-офиса право `perm` (или хотя бы одно из набора `perm`)."""
    granted = staff_permissions(user)
    if isinstance(perm, (tuple, list, set, frozenset)):
        return any(code in granted for code in perm)
    return perm in granted


def member_has_permission(user: "CustomUser", company_id: int, perm: str) -> bool:
    """Право пользователя действовать от имени компании `company_id` (M1-ERP-05).

    Своя компания — `staff_permissions`: права ролей сотрудника, у суперпользователя ещё разделы и настройки
    (RESP-3). Любая другая компания — только суперпользователь (за неё некому больше): клиентских аккаунтов в ERP нет
    (FIX-13), клиент действует только в портале.
    """
    if not user or not user.is_authenticated or not company_id:
        return False
    if company_id == _own_company_for(user):
        return staff_has_permission(user, perm)
    return bool(getattr(user, "is_superuser", False))


def is_seller(user: "CustomUser") -> bool:
    """Сотрудник бэк-офиса — активный участник компании-владельца (`core.tenant.own_company_id`).

    Сторона «продавец» больше не выводится из флага `can_sell`, типа компании или заголовка
    контекста: продавец один, и это своя компания. Что сотруднику можно делать, решают права
    роли (`member_has_permission`). Имя функции историческое (продавец один — своя компания).
    """
    if not user or not user.is_authenticated:
        return False
    from core.tenant import own_company_id

    company_id = own_company_id()
    if company_id is None:
        return False
    return user.memberships.filter(company_id=company_id, is_active=True).exists()


def sees_all_deals(user: "CustomUser") -> bool:
    """Видит ли пользователь все сделки ERP: администратор или сотрудник компании-владельца.

    Продавец любой сделки — своя компания, поэтому фильтра маршрутизации нет.
    """
    if not user or not user.is_authenticated:
        return False
    return bool(getattr(user, "is_superuser", False) or is_seller(user))


def primary_seller_company_id(user: "CustomUser") -> Optional[int]:
    """Компания, от имени которой сотрудник строит КП, выставляет счёт и подписывает документы, —
    всегда компания-владелец. None, если пользователь не её сотрудник."""
    if not is_seller(user):
        return None
    from core.tenant import own_company_id

    return own_company_id()


def seller_company_ids(user: "CustomUser") -> list:
    """`[own_company_id]` для сотрудника, пусто для остальных и для администратора (он видит всё
    и без этого скоупа)."""
    if getattr(user, "is_superuser", False):
        return []
    company_id = primary_seller_company_id(user)
    return [company_id] if company_id else []


def _own_company_permission(user: "CustomUser", perm: str) -> bool:
    """Право сотрудника в компании-владельце (`staff_permissions`)."""
    return staff_has_permission(user, perm)


def can_view_quote_costs(user: "CustomUser") -> bool:
    """True if the viewer may see КП cost/margin fields (base price, logistics, customs,
    margin, landed cost, charges). The superuser (reading is a section); otherwise a member of
    the own company holding `quote.view_cost_margin` — a restricted back-office role
    (e.g. Наблюдатель) does not see margin."""
    return _own_company_permission(user, "quote.view_cost_margin")


def can_view_quote_costs_for(user: "CustomUser", quote) -> bool:
    """Per-quote cost/margin gate. Every КП belongs to the own company (single seller), so this
    equals `can_view_quote_costs`; the quote argument keeps the callers' per-object call shape."""
    return can_view_quote_costs(user)


def can_edit_quote_pricing(user: "CustomUser") -> bool:
    """True if the user may WRITE КП pricing (price/margin/logistics/customs/charges).
    A member of the own company holding the `quote.edit_pricing` permission (the superuser too, RESP-3). `can_sell` defaults True, so without the permission check a
    view-only CompanyRole (Наблюдатель) could still tamper with pricing (audit H2)."""
    return _own_company_permission(user, "quote.edit_pricing")


def can_manage_quote_rates(user: "CustomUser") -> bool:
    """M1-ERP-08: курс КП вручную (договорной курс с причиной) — право `finance.rates`."""
    return _own_company_permission(user, "finance.rates")


def can_record_purchase_actuals(user: "CustomUser") -> bool:
    """M1-ERP-08: факт закупки по сделке (для отклонения маржи) вносит финансист (`finance.rates`)
    или закупщик (`supply.manage`) — до M4 вручную, затем из счетов поставщиков."""
    return _own_company_permission(user, "finance.rates") or _own_company_permission(user, "supply.manage")
