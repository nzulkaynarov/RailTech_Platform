"""Отказ называет выход (WAY-OUT, WAY-1b): 403 «роль не положена» несёт `who_can` — кто может это действие.

Правило одно с ACCESS-HINT и RESP-CALC: имя и должность держателей права по ролям (`zone_access.who_can_any`), без почты,
телефона и идентификаторов; суперпользователей и служебных записей в списке нет. Список получает только сотрудник своей
компании: клиенту (Кабинет) и постороннему имён сотрудников не отдаём.
"""

from __future__ import annotations

from rest_framework.views import exception_handler as drf_exception_handler

from .permissions import ADMIN_ONLY, ROLE_NOT_PERMITTED, SELF_SERVICE

_MARKERS = {ADMIN_ONLY, SELF_SERVICE, ROLE_NOT_PERMITTED}


def refusal_exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    rule = getattr(exc, "refused_rule", None)
    if response is None or response.status_code != 403 or rule is None or not isinstance(response.data, dict):
        return response
    perms = [rule] if isinstance(rule, str) else list(rule)
    perms = [p for p in perms if isinstance(p, str) and p not in _MARKERS]
    request = context.get("request")
    user = getattr(request, "user", None)
    if not perms or not (user and user.is_authenticated):
        return response
    from accounts.services.permissions import is_seller

    if not is_seller(user):
        return response
    from crm.services import zone_access

    response.data["who_can"] = zone_access.who_can_any(perms)
    return response
