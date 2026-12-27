"""RESP-CALC: кто может работать в зоне расчёта и кому её можно назначить — одно правило на всё (программа RESPONSIBLE).

Зона виз расчёта (товары, услуги) принадлежит держателю права `ZONE_PERMISSION[zone]`. Назначенный на зону человек
считается исполнителем, только пока он может действовать: учётная запись действует, он участник своей компании и право
зоны у него есть. Иначе зона «свободна»: строки и визу даёт любой действующий держатель права зоны (`holders`), а экран
называет их. Назначить на зону и звать колокольчиком можно только держателя права через роль и не служебную запись
(`is_service`, признак CRM, RESP-2). Суперпользователь (владелец платформы) с ролью из своих наборов — такой же держатель, как любой (RESP-3b, DECISIONS
2026-12-21): без роли права зоны у него нет, исполнителем не назначается и в «кто может» не стоит; служебная запись — никогда.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterable, Iterator, Optional

from django.db.models import Q

from accounts.models import CompanyRole, CustomUser
from core.tenant import own_company_id

from ..models import CalcTaskAssignee
from ..models import CalcZone as Zone
from ..models import Quote, QuoteItem

_HOLDERS: ContextVar[Optional[dict]] = ContextVar("zone_holders", default=None)


@contextmanager
def cached_holders() -> Iterator[None]:
    """Within the block who holds a right is read once: for a computation over many requests that changes no rights."""
    token = _HOLDERS.set({}) if _HOLDERS.get() is None else None
    try:
        yield
    finally:
        if token is not None:
            _HOLDERS.reset(token)


def cached(key: tuple, compute: Callable[[], Any]) -> Any:
    """`compute()`, remembered for the `cached_holders` block; outside one — computed every time."""
    memo = _HOLDERS.get()
    if memo is None:
        return compute()
    if key not in memo:
        memo[key] = compute()
    return memo[key]


def _permission(zone: str) -> str:
    from .calculation import ZONE_PERMISSION

    return ZONE_PERMISSION[zone]


def zone_permission(zone: str) -> str:
    return _permission(zone)


def _role_rows(company_id: int):
    return CompanyRole.objects.filter(
        company_id=company_id,
        members__company_id=company_id,
        members__is_active=True,
        members__user__is_active=True,
        members__user__is_service=False,  # RESP-2: служебная запись — не человек в «кто может», не исполнитель
    ).values_list("permissions", "members__user_id")


def holder_ids(perm: str) -> set[int]:
    """Действующие сотрудники своей компании, чьи роли дают право `perm`; служебная запись (`is_service`, RESP-2) не в счёт.
    Держатель права — тот, кому его выдала роль; суперпользователь без роли в списке не стоит, с ролью из его наборов (владелец-директор) — стоит, как любой держатель (RESP-3b).
    """

    def read() -> set[int]:
        company_id = own_company_id()
        if not company_id:
            return set()
        return {user_id for permissions, user_id in _role_rows(company_id) if perm in (permissions or [])}

    return cached(("holder", perm), read)


def _unlimited_ids() -> set[int]:
    """Держатели всех обычных прав ERP по ролям (роль «Руководитель»; закрытые права вроде цен поставщиков не в счёт): как «администратор без наборов» в CRM, выдают любое право,
    в том числе то, которого ERP не знает (права EDS: визы)."""
    from accounts.constants import RESTRICTIVE_PERMISSIONS, Permission

    company_id = own_company_id()
    if not company_id:
        return set()
    held: dict[int, set[str]] = {}
    for permissions, user_id in _role_rows(company_id):
        held.setdefault(user_id, set()).update(permissions or [])
    everything = {p for p in Permission.values if p not in RESTRICTIVE_PERMISSIONS}  # как роль «Руководитель»
    return {uid for uid, perms in held.items() if everything <= perms}


def provisioned_ids(user_ids: Iterable[int]) -> set[int]:
    """Those of `user_ids` who are Platform employees: CRM provisioned them (`CrmUserMapping`). An ERP account without
    it (made by hand, left from a test) cannot sign in to the Platform, so it is never named as a person who can and
    never told (ZONE-EXEC-2). Rights (`holder_ids`) are a different question and do not depend on it."""
    from integration.models import CrmUserMapping

    ids = frozenset(user_ids)
    if not ids:
        return set()
    return set(
        cached(
            ("provisioned", ids),
            lambda: set(CrmUserMapping.objects.filter(user_id__in=ids).values_list("user_id", flat=True)),
        )
    )


def platform_employees(company_id: Optional[int] = None):
    """RESP-2: the one queryset every «who can / hand over to / is told» list is built from: active accounts of Platform
    employees (CRM provisioned them) who are members of the company (the own one by default), never a service record.
    Rights are not checked here: each list adds its own."""
    company_id = company_id or own_company_id()
    if not company_id:
        return CustomUser.objects.none()
    return CustomUser.objects.filter(
        is_active=True,
        is_service=False,
        crm_user_mapping__isnull=False,
        memberships__company_id=company_id,
        memberships__is_active=True,
    ).distinct()


def taker_ids(perm: str) -> set[int]:
    """«Who counts as a person who can», one rule for names, candidates and signals: holds the right by role, active,
    not a service account, a Platform employee."""
    return cached(("taker", perm), lambda: provisioned_ids(holder_ids(perm)))


def holders_of(perm: str) -> list[CustomUser]:
    """The people who can, by name (`taker_ids`)."""
    ids = taker_ids(perm)
    if not ids:
        return []
    return list(CustomUser.objects.filter(pk__in=ids).order_by("first_name", "last_name", "email"))


def zone_holders(zone: str) -> list[CustomUser]:
    """Кто может взять зону или быть на неё назначен: по имени (`taker_ids`)."""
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


def needed_zones(quote) -> set[str]:
    """Зоны, в которых расчёту есть что делать: зоны со строками КП; пока строк нет, зона ещё не разобрана — нужны обе."""
    return line_zones(quote) or {Zone.GOODS, Zone.SERVICES}


def needed_zones_many(tasks) -> dict[int, set[str]]:
    """`needed_zones` для многих заданий сразу: два запроса (КП заданий и их строки) на любое число заданий."""
    from .calculation import zone_of

    tasks = list(tasks)
    latest: dict[int, Any] = {}
    quotes = Quote.objects.filter(deal_id__in={t.deal_id for t in tasks}, prepared_by__isnull=False)
    for quote in quotes.order_by("deal_id", "-version"):
        latest.setdefault(quote.deal_id, quote)  # последняя версия — как `calculation.calc_quote`
    zones: dict[int, set[str]] = {quote.pk: set() for quote in latest.values()}
    items = QuoteItem.objects.billable().filter(quote_id__in=list(zones)).select_related("product", "calc")
    for item in items:
        zones[item.quote_id].add(zone_of(item))
    both = {Zone.GOODS, Zone.SERVICES}
    out = {}
    for task in tasks:
        quote = latest.get(task.deal_id)
        out[task.pk] = (zones[quote.pk] & both if quote is not None else set()) or both
    return out


def _payment_terms_tasks(tasks, user_id: int) -> set[int]:
    """Задания, где человек исполнитель зоны «условия оплаты»: у зоны нет виз и права, «может действовать» к ней не
    применяется — исполнитель резолюции остаётся в «Мои»."""
    from integration.models import CrmUserMapping

    crm_ids = CrmUserMapping.objects.filter(user_id=user_id).values("crm_user_id")
    rows = CalcTaskAssignee.objects.filter(task_id__in=[t.pk for t in tasks], zone=Zone.PAYMENT_TERMS).filter(
        Q(user_id=user_id) | Q(user_id__isnull=True, crm_user_id__in=crm_ids)
    )
    return set(rows.values_list("task_id", flat=True))


def my_zones_many(tasks, user_id: Optional[int]) -> dict[int, dict[str, str]]:
    """Зоны заданий, которые ведёт этот человек, — одно правило для «Мои» и «Главной» (RESP-CALC-HOME), запросов столько
    же, сколько для одного задания. `assigned` — он исполнитель зоны и может действовать (`acting_assignees_many`);
    `free` — заявка в расчёте, зона нужна (`needed_zones`), исполнителя нет, а право зоны у него по роли. Суперпользователь
    без роли в списке не появляется (`holds_zone`); зона, которая не нужна, свободной не считается."""
    from .calc_tasks import acting_assignees_many
    from .calculation import OPEN_STAGES, ZONE_PERMISSION

    tasks = list(tasks)
    if not tasks or not user_id:
        return {task.pk: {} for task in tasks}
    held = {zone for zone, perm in ZONE_PERMISSION.items() if user_id in holder_ids(perm)}
    acting = acting_assignees_many(tasks)
    terms = _payment_terms_tasks(tasks, user_id)
    needed = needed_zones_many(tasks) if held else {}
    out: dict[int, dict[str, str]] = {}
    for task in tasks:
        rows = acting[task.pk]
        zones = {zone: "assigned" for _c, zone, uid in rows if uid == user_id}
        if task.pk in terms:
            zones[Zone.PAYMENT_TERMS] = "assigned"  # зона вне виз (условия оплаты): исполнитель резолюции, как прежде
        stage = task.deal.stage.code if task.deal.stage_id else None
        if held and stage in OPEN_STAGES:
            taken = {zone for _c, zone, _u in rows}
            for zone in needed[task.pk]:
                if zone in held and zone not in taken and zone not in zones:
                    zones[zone] = "free"
        out[task.pk] = zones
    return out


def my_zones(task, user_id: Optional[int]) -> dict[str, str]:
    """`my_zones_many` для одного задания."""
    return my_zones_many([task], user_id)[task.pk] if task is not None else {}


def step_zones(task, quote, user_id: Optional[int]) -> set[str]:
    """Зоны, которые закрывает шаг визы этого человека: зоны, где он исполнитель и может действовать, и свободные зоны со
    строками, право которых он держит. Шаг зоны, у которой есть свой исполнитель, чужим держателям права не отдаётся."""
    from .calc_tasks import visa_assignees

    if task is None or not user_id:
        return set()
    own = {zone for _c, zone, uid in visa_assignees(task, persist=False, acting_only=True) if uid == user_id}
    return own | {zone for zone in free_line_zones(task, quote) if holds_zone(user_id, zone)}


def people(users: Iterable[CustomUser], *, assign: bool = False) -> list[dict[str, Any]]:
    """Имя и должность — без почты и телефона (правило ACCESS-HINT: отказ называет людей, а не контакты).
    `assign=True` — это не держатели права, а те, кто может его назначить: у записи `assign: true`."""
    from accounts.services.staff_position import position_of

    from .calculation import person_name

    return [
        {"name": person_name(user), "position": position_of(user) or None, **({"assign": True} if assign else {})}
        for user in users
    ]


def assigners() -> list[CustomUser]:
    """Кто может назначить право, когда его не держит никто: держатели «Управлять командой и ролями» (`team.manage`) своей
    компании; суперпользователи и служебные записи не называются (WAY-1b, решение архитектора: отказ без выхода — тупик).
    """
    ids = taker_ids("team.manage")
    if not ids:
        return []
    return list(CustomUser.objects.filter(pk__in=ids).order_by("first_name", "last_name", "email"))


def _named_holders(perm: str) -> list[CustomUser]:
    """Кто может действие по праву `perm` — держатели права по ролям. Суперпользователи (в том числе служебные записи)
    не называются; «кто выдаст», если держателей нет, — `grantors_of` (WAY-1b): правило выдачи, как в CRM."""
    return holders_of(perm)


def grantors_of(*perms: str) -> list[CustomUser]:
    """Кто может выдать право `perm` — правило выдачи CRM (`/team/granters`, `can_grant_section`, ADR-0033 п. 6): право
    «Управлять командой и ролями» (раздел `admin` на изменение) и само выдаваемое право — не выше своего уровня.
    Держатель одного `team.manage` без выдаваемого права не назван, как «Администратор» без раздела в CRM. Права, которых ERP не знает
    (права EDS, визы), выдаёт тот, кто держит все права ERP по ролям (CRM: «администратор без наборов»). Суперпользователи и
    служебные записи не называются. Несколько прав — кто может выдать любое из них."""
    from accounts.constants import Permission

    managers = holder_ids("team.manage")
    ids: set[int] = set()
    for perm in perms:
        ids |= (managers & holder_ids(perm)) if perm in Permission.values else (managers & _unlimited_ids())
    if not perms:
        ids = managers & _unlimited_ids()
    ids = provisioned_ids(ids)
    if not ids:
        return []
    return list(CustomUser.objects.filter(pk__in=ids).order_by("first_name", "last_name", "email"))


def who_can_grant(*perms: str) -> list[dict[str, Any]]:
    """Кто может выдать право (имя и должность): отказ «некому поручить» называет их, а не держателей `admin`."""
    return people(grantors_of(*perms))


def who_can(perm: str) -> list[dict[str, Any]]:
    """Держатели права; нет ни одного — те, кто может его назначить (`assign: true`), а не пустой список."""
    holders = _named_holders(perm)
    return people(holders) if holders else people(assigners(), assign=True)


def who_can_any(rule: Any) -> list[dict[str, Any]]:
    """Кто может действие по правилу вьюхи (`required_permissions`): одно право или несколько («любое из»)."""
    perms = [rule] if isinstance(rule, str) else [p for p in (rule or ()) if isinstance(p, str)]
    seen: dict[int, CustomUser] = {}
    for perm in perms:
        for user in _named_holders(perm):
            seen.setdefault(user.pk, user)
    return people(seen.values()) if seen else people(assigners(), assign=True)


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
                "who_can": who_can(_permission(zone)),
            }
        )
    return out
