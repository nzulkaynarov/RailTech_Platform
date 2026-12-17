"""RESP-CALC: кто может работать в зоне расчёта и кому её можно назначить — одно правило на всё (программа RESPONSIBLE).

Зона виз расчёта (товары, услуги) принадлежит держателю права `ZONE_PERMISSION[zone]`. Назначенный на зону человек
считается исполнителем, только пока он может действовать: учётная запись действует, он участник своей компании и право
зоны у него есть. Иначе зона «свободна»: строки и визу даёт любой действующий держатель права зоны (`holders`), а экран
называет их. Назначить на зону и звать колокольчиком можно только держателя права через роль и не служебную запись
(`is_service`, признак CRM, RESP-2). Суперпользователь (им бывает и служебная запись ERP) действует через `has_perm`,
но исполнителем не назначается. В списке «кто может» он стоит, только если держателей по ролям нет.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from accounts.models import CompanyRole, CustomUser
from core.tenant import own_company_id

from ..models import CalcZone as Zone


def _permission(zone: str) -> str:
    from .calculation import ZONE_PERMISSION

    return ZONE_PERMISSION[zone]


def zone_permission(zone: str) -> str:
    return _permission(zone)


def holder_ids(perm: str, *, admins: bool = False) -> set[int]:
    """Действующие сотрудники своей компании, чьи роли дают право `perm`; служебная запись (`is_service`, RESP-2) не в счёт.
    Администратор платформы (`is_superuser`) проходит любые проверки и под служебными учётными записями ERP — тоже он: по умолчанию в список он не входит; `admins=True` —
    «кто может действовать» (суперпользователи без членства добавляются)."""
    company_id = own_company_id()
    if not company_id:
        return set()
    rows = CompanyRole.objects.filter(
        company_id=company_id,
        members__company_id=company_id,
        members__is_active=True,
        members__user__is_active=True,
        members__user__is_superuser=False,
        members__user__is_service=False,  # RESP-2: служебная запись — не человек в «кто может», не исполнитель
    ).values_list("permissions", "members__user_id")
    ids = {user_id for permissions, user_id in rows if perm in (permissions or [])}
    if admins:
        ids |= set(CustomUser.objects.filter(is_active=True, is_superuser=True).values_list("pk", flat=True))
    return ids


def holders_of(perm: str) -> list[CustomUser]:
    ids = holder_ids(perm)
    if not ids:
        return []
    return list(CustomUser.objects.filter(pk__in=ids).order_by("first_name", "last_name", "email"))


def zone_holders(zone: str) -> list[CustomUser]:
    """Кто может работать в зоне: по имени."""
    return holders_of(_permission(zone))


def holds_zone(user_id: Optional[int], zone: str) -> bool:
    """Может ли этот человек быть исполнителем зоны (назначение и колокольчик): действует и держит право зоны через
    роль. Суперпользователь исполнителем не назначается (им может быть служебная запись): действовать в зоне он всё
    равно может через `has_perm`."""
    return bool(user_id) and user_id in holder_ids(_permission(zone))


def free_zones_held(task, user_id: Optional[int]) -> list[str]:
    """Свободные зоны задания (без исполнителя, который может действовать), право которых этот человек держит по роли."""
    from .calc_tasks import visa_assignees

    if task is None or not user_id:
        return []
    taken = {zone for _c, zone, _u in visa_assignees(task, persist=False, acting_only=True)}
    return [zone for zone in (Zone.GOODS, Zone.SERVICES) if zone not in taken and holds_zone(user_id, zone)]


def line_zones(quote) -> set[str]:
    """Зоны виз, в которых у КП есть строки: визы этих зон нужны, кто бы ни был их исполнителем (RESP-CALC)."""
    from .calculation import zone_of

    if quote is None:
        return set()
    items = quote.items.billable().select_related("product", "calc")
    return {zone for zone in (zone_of(item) for item in items) if zone in (Zone.GOODS, Zone.SERVICES)}


def free_line_zones(task, quote) -> set[str]:
    """Зоны со строками, у которых нет исполнителя, способного действовать: свободная зона виз не отменяет — их визирует
    любой держатель права зоны (`approvals.visa_plan`, `eds_quote_approval`)."""
    from .calc_tasks import visa_assignees

    acting = {zone for _c, zone, _u in visa_assignees(task, persist=False, acting_only=True)}
    return line_zones(quote) - acting


def step_zones(task, quote, user_id: Optional[int]) -> set[str]:
    """Зоны, которые закрывает шаг визы этого человека: зоны, где он исполнитель и может действовать, и свободные зоны со
    строками, право которых он держит. Шаг зоны, у которой есть свой исполнитель, чужим держателям права не отдаётся."""
    from .calc_tasks import visa_assignees

    if task is None or not user_id:
        return set()
    own = {zone for _c, zone, uid in visa_assignees(task, persist=False, acting_only=True) if uid == user_id}
    return own | {zone for zone in free_line_zones(task, quote) if holds_zone(user_id, zone)}


def people(users: Iterable[CustomUser]) -> list[dict[str, Any]]:
    """Имя и должность — без почты и телефона (правило ACCESS-HINT: отказ называет людей, а не контакты)."""
    from accounts.services.staff_position import position_of

    from .calculation import person_name

    return [{"name": person_name(user), "position": position_of(user) or None} for user in users]


def _named_holders(perm: str) -> list[CustomUser]:
    """Держатели права по ролям; если их нет — те, кто может это право выдать (`team.manage` по роли), чтобы экран не
    говорил «вести некому», пока есть кому исправить. Суперпользователи (в том числе служебные записи) не называются."""
    return holders_of(perm) or holders_of("team.manage")


def who_can_grant() -> list[dict[str, Any]]:
    """Кто может выдать права сотрудникам («Настройки · Сотрудники»): имя и должность."""
    return people(holders_of("team.manage"))


def who_can(perm: str) -> list[dict[str, Any]]:
    return people(_named_holders(perm))


def zone_states(task, user) -> list[dict[str, Any]]:
    """По каждой зоне виз: исполнитель (или свободна), может ли действовать `user`, кто может (имена и должности)."""
    from .calc_tasks import visa_assignees
    from .calculation import has_perm, person_name

    rows = visa_assignees(task, persist=False, acting_only=True)  # без тех, кто не может: зона без строки свободна
    users = {u.pk: u for u in CustomUser.objects.filter(pk__in={uid for _c, _z, uid in rows if uid})}
    out = []
    for zone in (Zone.GOODS, Zone.SERVICES):
        named = [users[uid] for _c, z, uid in rows if z == zone and uid in users]
        out.append(
            {
                "zone": zone,
                "assignee": person_name(named[0]) if named else None,
                "free": not named,
                "can_act": has_perm(user, _permission(zone)),
                "who_can": people(_named_holders(_permission(zone))),
            }
        )
    return out
