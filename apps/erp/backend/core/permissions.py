from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsPlatformAdmin(BasePermission):
    """
    Разрешает доступ только администратору ERP — `is_superuser`.

    Операторская плоскость B2B («SystemRole=ADMIN без членств» и роли операторов) удалена в M1-ERP-02:
    администрирование людей — в CRM (ARCHITECTURE §7), «Администратор» в CRM = суперпользователь ERP.
    """

    # Отказ обязан приходить КОДОМ: витрина переводит его по словарю `apiErrors`, а
    # человеческую фразу перевести нечем — `extractCode` (frontend/src/lib/apiError.ts)
    # требует UPPER_SNAKE, не находит его и печатает на экране системный `ERR_BAD_REQUEST`
    # от axios.
    message = "PLATFORM_ADMIN_REQUIRED"

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        return bool(user.is_superuser)


class IsPlatformAdminOrReadOnly(BasePermission):
    """Публично читать, писать — только администратор (`is_superuser`)."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        if not (user and user.is_authenticated):
            return False
        return bool(user.is_superuser)


class IsProductManagerOrAdmin(BasePermission):
    """
    Product edit rights (N3: слой прав `catalog.manage` теперь ДЕЙСТВУЮЩИЙ, а не декоративный):
      - Администратор (`is_superuser`): полный доступ.
      - Сотрудник: право роли `catalog.manage` в компании-владельце карточки (M1-ERP-05 — только
        роли, без выводов из должности OWNER и флага can_sell).
    """

    message = "PRODUCT_OF_ANOTHER_COMPANY"

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_superuser:
            return True
        if view.action == "create":
            from accounts.constants import Permission
            from accounts.services.permissions import member_has_permission

            seller_company_ids = (
                user.memberships.filter(is_active=True).in_seller_company().values_list("company_id", flat=True)
            )
            return any(member_has_permission(user, cid, Permission.CATALOG_MANAGE) for cid in seller_company_ids)
        return True  # object-level check below for retrieve/update/delete

    def has_object_permission(self, request, view, obj):
        user = request.user
        if user.is_superuser:
            return True
        # Ownership moved from the deprecated `manufacturer` FK (always NULL now) to
        # `owner_company` (the seller that created the card). Falling back to the
        # legacy field covers any pre-split rows. The old code only checked
        # manufacturer_id → every seller got 403 editing their own product (H1).
        owner_id = getattr(obj, "owner_company_id", None) or getattr(obj, "manufacturer_id", None)
        if not owner_id:
            return False
        from accounts.constants import Permission
        from accounts.services.permissions import member_has_permission

        return member_has_permission(user, owner_id, Permission.CATALOG_MANAGE)


class IsBackOfficeStaff(BasePermission):
    """Сотрудник бэк-офиса (активный участник своей компании) или администратор.

    Каталог бэк-офиса несёт внутренний слой (поставщики, себестоимость, спрос, ТН ВЭД) — он не
    для клиента и не для анонима (M1-ERP-07). Клиент видит каталог только опубликованным слоем
    (`catalog.published`) через портал и бота.
    """

    message = "BACKOFFICE_ONLY"

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_superuser:
            return True
        from accounts.services.permissions import is_seller

        return is_seller(user)


class IsOfferSupplierOrAdmin(BasePermission):
    """Object-level guard for SupplierOffer writes (C2 tenant isolation):
      - Администратор (`is_superuser`): full access.
      - Members of the offer's `supplier` company: edit/delete their own offers only.
    A seller must never be able to read or mutate a competitor's offer.
    """

    message = "OFFER_OF_ANOTHER_COMPANY"

    def has_object_permission(self, request, view, obj):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_superuser:
            return True
        return user.memberships.filter(is_active=True, company_id=obj.supplier_id).exists()


class IsCompanyMemberOrPlatformAdmin(BasePermission):
    """
    Object-level permission для мульти-тенантных ресурсов (Deal, Quote, QuoteItem).

    - Администратор (`is_superuser`): полный доступ.
    - Остальные: доступ только к объектам своей компании (через CompanyMember).
    """

    message = "PERMISSION_DENIED"

    def has_object_permission(self, request, view, obj):
        user = request.user
        if not (user and user.is_authenticated):
            return False

        if user.is_superuser:
            return True

        # Staff of the own company — the seller of every deal (BUSINESS §3.3) — may reach any
        # CRM object; what they may DO is decided by role permissions in the services. Everyone
        # else (buyer accounts until M2-ERP-01) falls through to the company-membership check.
        from accounts.services.permissions import is_seller

        if is_seller(user):
            return True

        target_company = None
        if hasattr(obj, "company"):
            target_company = obj.company
        elif hasattr(obj, "deal"):
            target_company = obj.deal.company
        elif hasattr(obj, "quote"):
            target_company = obj.quote.deal.company
        elif obj == user:
            return True

        if target_company:
            return user.memberships.filter(company=target_company, is_active=True).exists()

        return False


# ──────────────────────────────────────────────────────────────────────────
# Декларативный гейт прав бэк-офиса (M1-ERP-05)
#
# Каждый эндпоинт мутации объявляет код права в `required_permissions` вьюхи: для ViewSet —
# по имени действия (`create`, `partial_update`, `send_to_client`…), для APIView — по методу
# (`POST`, `PATCH`…). Значение — код права, кортеж кодов («хотя бы одно»), или маркер:
#   ADMIN_ONLY     — только администратор (`is_superuser`); остальным 403 PLATFORM_ADMIN_REQUIRED;
#   SELF_SERVICE   — любой вошедший действует над СВОИМ (профиль, аватар); владение проверяет вьюха.
# Гейт работает в `check_permissions` — ДО поиска объекта, поэтому отказ не зависит от того,
# существует ли объект (и не раскрывает этого). Сервисы проверяют те же коды тем же
# `member_has_permission` — гейт единообразный порог, а не вторая логика.
#
# Покупательских аккаунтов в ERP нет (FIX-13): не сотрудник своей компании и не администратор
# получает на любой мутации 403 ROLE_NOT_PERMITTED. Клиент действует только в портале.
# ──────────────────────────────────────────────────────────────────────────

ADMIN_ONLY = "@admin"
SELF_SERVICE = "@self"
GATE_MARKERS = frozenset({ADMIN_ONLY, SELF_SERVICE})
ROLE_NOT_PERMITTED = "ROLE_NOT_PERMITTED"
# Чтение по областям (ACCESS-0): ERP проверяет право области сам.
# Область = коды, любой из которых открывает чтение: право чтения области (`deal.read`, `catalog.read`, `finance.view`)
# и действия той же области — держатель действия читает то, чем действует. Администратор (`is_superuser`) — всегда.
READ_FINANCE = ("finance.view", "finance.invoice", "finance.payment")
READ_DEALS = (
    "deal.read",
    "deal.manage",
    "deal.assign",
    "quote.build",
    "quote.edit_pricing",
    "quote.view_cost_margin",
    "quote.send",
    "quote.review",
    "quote.visa_goods",
    "quote.visa_services",
    "contract.manage",
    "contract.sign",
    "contract.approve_template",
    "fulfillment.manage",
    "fulfillment.act",
    "finance.view",
    "finance.invoice",
    "finance.payment",
    "finance.rates",
    "settings.edit",
    "settings.charge_templates",
    "data.export",
)
READ_CATALOG = (
    "catalog.read",
    "catalog.manage",
    "catalog.publish",
    "supply.manage",
    "fulfillment.manage",
    "deal.manage",
    "quote.build",
    "quote.edit_pricing",
    "quote.view_cost_margin",
    "quote.visa_goods",
    "quote.visa_services",
    "data.export",
)
# Выгрузка каталога с внутренним слоем: тот, кто ведёт каталог, и держатель выгрузки данных.
READ_CATALOG_EXPORT = ("catalog.manage", "data.export")
# Люди клиентов и партнёров: область заявок и сделок плюс право `people.read` (выдаётся разделами каталога Платформы).
READ_PEOPLE = (*READ_DEALS, "people.read")
# Чтение без права области: справочники и представления со своим гейтом. Объявляется на вьюхе: `read_area = READ_OPEN`.
READ_OPEN: tuple = ()
# Область по умолчанию — по приложению вьюхи; вьюха меняет её атрибутом `read_area`, действия без права — `open_read_actions`.
READ_AREA_BY_APP = {
    "crm": READ_DEALS,
    "portal": READ_DEALS,
    "catalog": READ_CATALOG,
    "inventory": READ_CATALOG,
    "supply": READ_CATALOG,
    "sourcing": READ_CATALOG,
    "ai": READ_CATALOG,
}


def required_permission_key(view, request):
    """Ключ правила для запроса: имя действия ViewSet или HTTP-метод APIView."""
    return getattr(view, "action", None) or request.method


def _has_handler(view, request) -> bool:
    """Есть ли у вьюхи обработчик метода (ViewSet — действие в `action_map`, APIView — метод)."""
    method = request.method.lower()
    if method not in getattr(view, "http_method_names", ()):
        return False
    if hasattr(view, "action_map"):
        return getattr(view, "action", None) is not None
    return hasattr(view, method)


def required_permission_for(view, request):
    """Объявленное правило для мутации (или None для безопасного метода)."""
    if request.method in SAFE_METHODS or not _has_handler(view, request):
        return None  # метод без обработчика — ответит DRF (405), не роль
    rules = getattr(view, "required_permissions", None) or {}
    key = required_permission_key(view, request)
    if key not in rules:
        # Мутация без объявленного права закрыта (fail-closed): тест матрицы ролей не даст
        # такому эндпоинту появиться, а если появился — он не открыт молча.
        return ROLE_NOT_PERMITTED
    return rules[key]


def read_rule_for(view, request):
    """Коды права чтения для запроса или None, если чтение открыто.

    Порядок: правило действия (`required_read_permissions`), затем область вьюхи (`read_area`, иначе область по
    приложению — `READ_AREA_BY_APP`); `open_read_actions` — действия вьюхи без права (картинки в чатах)."""
    if request.method not in SAFE_METHODS or not _has_handler(view, request):
        return None
    key = required_permission_key(view, request)
    declared = (getattr(view, "required_read_permissions", None) or {}).get(key)
    if declared is not None:
        return declared
    if key in getattr(view, "open_read_actions", ()):
        return None
    area = getattr(view, "read_area", None)
    if area is None:
        area = READ_AREA_BY_APP.get(type(view).__module__.partition(".")[0], READ_OPEN)
    return area or None


def read_allowed(user, rule) -> bool:
    """Сотрудник компании читает область, если у него есть один из кодов; остальных решают их фильтры."""
    if not (user and user.is_authenticated) or user.is_superuser:
        return True
    from accounts.services.permissions import is_seller, staff_has_permission

    if not is_seller(user):
        return True  # не сотрудник: его видит только фильтр по своей компании (IsCompanyMemberOrPlatformAdmin)
    return staff_has_permission(user, rule)


def enforce_read_gate(view, request) -> None:
    """Единая проверка чтения для любой вьюхи DRF (подключается в `accounts.apps.AccountsConfig.ready`)."""
    rule = read_rule_for(view, request)
    if rule is not None and not read_allowed(request.user, rule):
        try:
            view.permission_denied(request, message=ROLE_NOT_PERMITTED, code=ROLE_NOT_PERMITTED)
        except PermissionDenied as exc:
            # WAY-OUT: an action's own read rule is narrow enough to name who can; the app-wide read area is not
            if required_permission_key(view, request) in (getattr(view, "required_read_permissions", None) or {}):
                exc.refused_rule = rule
            raise


class HasRolePermission(BasePermission):
    """DRF-разрешение по `required_permissions` вьюхи (мутации); чтение решает `enforce_read_gate`."""

    message = ROLE_NOT_PERMITTED
    rule = None  # правило, которое отказало (WAY-OUT: по нему отказ называет, кто может)

    def has_permission(self, request, view):
        rule = required_permission_for(view, request)
        self.rule = rule
        user = request.user
        if rule is None or not (user and user.is_authenticated):
            return True  # безопасный метод или аноним — решает IsAuthenticated (401), не роль
        if rule == SELF_SERVICE:
            return True
        if rule == ADMIN_ONLY:
            self.message = IsPlatformAdmin.message
            return bool(user.is_superuser)
        from accounts.services.permissions import is_seller, staff_has_permission

        # The superuser passes by `staff_permissions`: sections and settings without a role, objects by his roles
        # (RESP-3). An undeclared mutation stays his, as before.
        if rule == ROLE_NOT_PERMITTED:
            return bool(user.is_superuser)
        return (user.is_superuser or is_seller(user)) and staff_has_permission(user, rule)


class RoleGatedViewMixin:
    """Подмешивается ПЕРВЫМ во вьюху с мутациями: гейт прав срабатывает до остальных
    `permission_classes` и до `get_object()`, даже если вьюха переопределяет `get_permissions`.

    Объявления на вьюхе:
      `required_permissions = {"create": "deal.manage", "force_approve": ADMIN_ONLY, ...}`
      `required_read_permissions = {"list": READ_FINANCE, ...}` — право чтения действия; без него — область вьюхи
      (`read_area`, по умолчанию по приложению), см. `read_rule_for`
    """

    required_permissions: dict = {}

    def check_permissions(self, request):
        gate = HasRolePermission()
        if not gate.has_permission(request, self):
            try:
                self.permission_denied(request, message=gate.message, code=gate.message)
            except PermissionDenied as exc:
                exc.refused_rule = gate.rule  # WAY-OUT: `core.exception_handler` добавит «кто может»
                raise
        super().check_permissions(request)


def require_action_right(user, permission: str) -> None:
    """A GET that only prepares an action (the «Отправка» window) refuses a staff member the way the action itself
    would: 403 `ROLE_NOT_PERMITTED`, and `core.exception_handler` adds who can (WAY-OUT). Anyone who is not staff is
    left to the service check: no names for them."""
    from accounts.services.permissions import is_seller, staff_has_permission

    if staff_has_permission(user, permission) or not (getattr(user, "is_superuser", False) or is_seller(user)):
        return
    refusal = PermissionDenied(ROLE_NOT_PERMITTED)
    refusal.refused_rule = permission
    raise refusal
