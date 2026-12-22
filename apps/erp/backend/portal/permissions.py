"""Portal permissions: IsPortalAuthenticated, HasPortalModule и CanAct (M2-ERP-01, ADR-0022)."""

from portal.services.who_can import who_can_act
from rest_framework import exceptions, permissions

#: Код отказа кабинета без акцепта действующей редакции оферты и политики (ДВ-5); есть в `ErrorCode` контракта.
LEGAL_ACCEPTANCE_REQUIRED = "LEGAL_ACCEPTANCE_REQUIRED"


class IsPortalAuthenticated(permissions.BasePermission):
    """Требует активной сессии клиентского портала."""

    message = "UNAUTHORIZED"

    def has_permission(self, request, view):
        if not getattr(request, "portal_session", None):
            raise exceptions.NotAuthenticated(self.message)
        # ДВ-5: пока контакт не принял действующую оферту и политику, открыты только вьюхи с `legal_exempt = True`
        # (профиль и сами документы). Проверка здесь, а не в каждой вьюхе: новый эндпоинт закрыт по умолчанию.
        if getattr(request, "portal_legal_pending", False) and not getattr(view, "legal_exempt", False):
            raise exceptions.PermissionDenied(LEGAL_ACCEPTANCE_REQUIRED)
        return True


#: Эндпоинт открыт любой сессии кабинета (профиль). Явная отметка, а не отсутствие: вьюха без `required_module` закрыта.
ANY_MODULE = "*"


class HasPortalModule(permissions.BasePermission):
    """Модуль сессии: вьюха называет нужный модуль в `required_module` (или кортеж — достаточно любого), иначе 403.

    Модули сессии (`request.portal_modules`) — клиентские по типу компании плюс включённые партнёру на отношении
    (`portal/services/roles.py`); читаются на каждом запросе, поэтому включение и выключение модуля действует сразу, без
    перевхода. Вьюха без `required_module` закрыта всем (fail-closed): новый эндпоинт обязан назвать модуль, `ANY_MODULE`
    — только для профиля и своей заявки на партнёрство. Сессия партнёра без модуля получает 403 `MODULE_REQUIRED`.
    """

    message = "MODULE_REQUIRED"

    def has_permission(self, request, view):
        if not getattr(request, "portal_session", None):
            raise exceptions.NotAuthenticated("UNAUTHORIZED")
        required = getattr(view, "required_module", None)
        if required == ANY_MODULE:
            return True
        wanted = (required,) if isinstance(required, str) else tuple(required or ())
        if not set(wanted) & set(getattr(request, "portal_modules", ())):
            raise exceptions.PermissionDenied(self.message)
        return True


class ActionForbidden(exceptions.PermissionDenied):
    """Отказ `FORBIDDEN` действию без права «действовать»: обработчик ошибок портала добавляет в ответ `who_can` (WAY-2)."""

    def __init__(self, who_can: dict):
        super().__init__("FORBIDDEN")
        self.who_can = who_can


class CanAct(permissions.BasePermission):
    """Требует права «действовать» (can_act=True) у контакта клиента.

    Если can_act=False, контакт имеет только доступ на чтение, мутации запрещены — у клиента и у партнёра одинаково
    (ADR-0022: право «действовать» не зависит от роли; у контакта партнёра оно по умолчанию включено, сотрудник выключает его
    в блоке «Доступ в кабинет»).
    """

    message = "FORBIDDEN"

    def has_permission(self, request, view):
        if not getattr(request, "portal_session", None):
            raise exceptions.NotAuthenticated("UNAUTHORIZED")
        if request.method in permissions.SAFE_METHODS:
            return True
        contact = getattr(request, "portal_contact", None)
        if not contact or not contact.can_act:
            company = getattr(request, "portal_company", None)
            session = request.portal_session
            # Имена коллег — только контакту с настоящей сессией: гостю по ссылке на документ и ответу команды они не отдаются.
            if contact and company and not session.guest and getattr(view, "refusal_names", True):
                raise ActionForbidden(who_can_act(company, exclude_contact_id=contact.pk))
            raise exceptions.PermissionDenied(self.message)
        return True
