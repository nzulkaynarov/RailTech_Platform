"""ZONE-EXEC-1: a free costing zone gets its named executor by a button (program RESPONSIBLE, WAY-OUT).

No right is added: a holder of the zone's right takes a free zone himself (he may cost it anyway), a holder of
`deal.assign` names a holder of the zone's right. A zone with an executor who can act is not re-named here (that is the
hand-over). Who is told about it stays with `calc_tasks` and `deal_recipients.calc_task_audience`.
"""

from __future__ import annotations

from typing import Any, Optional

from django.db import transaction

from accounts.constants import Permission
from accounts.services.permissions import holds_by_role, is_seller

from ..models import CalcTask, CalcTaskAssignee, Deal, Quote
from . import calc_tasks
from . import calculation as calc
from . import zone_access

EVENT = "calc.zone_executor_set"
_ZONE_NAMES = {"goods": "товары", "services": "услуги"}


def _mapped(user_ids: set[int]) -> dict[int, int]:
    """user -> CRM employee: an executor row is keyed by the CRM id, without it a person cannot be named."""
    from integration.models import CrmUserMapping

    return dict(CrmUserMapping.objects.filter(user_id__in=user_ids).values_list("user_id", "crm_user_id"))


def signed_zones(items) -> set[str]:
    """Zones whose lines all carry a valid visa: the costing of the zone is done."""
    by_zone: dict[str, bool] = {}
    for item in items:
        zone = calc.zone_of(item)
        by_zone[zone] = by_zone.get(zone, True) and calc.is_signed(item)
    return {zone for zone, done in by_zone.items() if done}


def _in_calculation(deal: Deal) -> bool:
    return bool(deal.stage_id) and deal.stage.code in calc.OPEN_STAGES and not deal.is_project


def _acting(task: CalcTask) -> dict[str, int]:
    """Zone -> the first named executor who can act."""
    named: dict[str, int] = {}
    for _crm_id, zone, user_id in calc_tasks.visa_assignees(task, persist=False, acting_only=True):
        if user_id:
            named.setdefault(zone, user_id)
    return named


def awaiting_zones(deal: Deal, task: CalcTask, quote: Optional[Quote]) -> set[str]:
    """Zones an executor can be named for: in calculation, needed by the lines, nobody named who can act, not signed."""
    if not _in_calculation(deal):
        return set()
    return zone_access.needed_zones(quote) - set(_acting(task)) - signed_zones(calc._billable(quote))


def candidates(zone: str) -> list:
    """Who can be named now: holders of the zone's right by role who are known to CRM, by name."""
    holders = zone_access.zone_holders(zone)
    known = _mapped({user.pk for user in holders})
    return [user for user in holders if user.pk in known]


def zone_states(deal: Deal, task: CalcTask, quote: Optional[Quote], user) -> list[dict[str, Any]]:
    """`zone_access.zone_states` with what this person may do about a zone that waits for an executor."""
    awaiting = awaiting_zones(deal, task, quote)
    seller = is_seller(user)
    assigns = bool(awaiting) and seller and holds_by_role(user, Permission.DEAL_ASSIGN.value)
    states = zone_access.zone_states(task, user)
    for state in states:
        zone = state["zone"]
        open_zone = zone in awaiting
        named = [person.pk for person in candidates(zone)] if open_zone else []
        state["awaits_executor"] = open_zone
        state["can_take"] = seller and user.pk in named
        state["can_assign"] = assigns and any(pk != user.pk for pk in named)
    return states


def list_candidates(deal_id: int, zone: str, user) -> list[dict[str, Any]]:
    calc._require_staff(user)
    # Чтение: тот же общий шлюз, что у остальных списков (матрица прав чтения), — назначение проверяется по роли
    if not calc.has_perm(user, Permission.DEAL_ASSIGN.value):
        raise _assigners_only()
    _require_zone(zone)
    deal = calc._deal_or_404(deal_id)
    calc._task_or_404(deal)
    return [{"id": person.pk, "name": calc.person_name(person)} for person in candidates(zone)]


def _require_zone(zone: str) -> None:
    if zone not in calc.ZONE_PERMISSION:
        raise calc.CalcError("NOT_FOUND", 404)


def _assigners_only() -> "calc.CalcError":
    return calc.CalcError(
        "ROLE_NOT_PERMITTED",
        403,
        reason="role_not_permitted",
        who_can=zone_access.who_can(Permission.DEAL_ASSIGN.value),
    )


@transaction.atomic
def name_executor(deal_id: int, zone: str, user, executor_id: Optional[int] = None) -> dict:
    """«Взять расчёт» (`executor_id` empty or the person himself) and «Назначить исполнителя». The request row is
    locked, so of two windows one names and the other is told who did. Asking for what already is — no change."""
    calc._require_staff(user)
    _require_zone(zone)
    calc._locked_deal_or_404(deal_id)
    deal = Deal.objects.select_related("company", "stage", "manager", "assigned_to").get(pk=deal_id)
    task = calc._task_or_404(deal)
    target_id = executor_id or user.pk
    if target_id != user.pk:
        if not holds_by_role(user, Permission.DEAL_ASSIGN.value):
            raise _assigners_only()
    elif not zone_access.holds_zone(user.pk, zone):
        permission = zone_access.zone_permission(zone)
        raise calc.CalcError(
            "ZONE_NOT_PERMITTED",
            403,
            zone=zone,
            reason="zone_not_permitted",
            who_can=zone_access.who_can(permission),
        )
    current = _acting(task).get(zone)
    if current == target_id:
        return calc._sheet(deal, task, user)
    if not _in_calculation(deal):
        raise calc.CalcError("ZONE_REQUEST_CLOSED", 409)
    if current is not None:
        from accounts.models import CustomUser

        raise calc.CalcError("ZONE_TAKEN", 409, executor=calc.person_name(CustomUser.objects.get(pk=current)))
    quote = calc.calc_quote(deal)
    if zone not in zone_access.needed_zones(quote):
        raise calc.CalcError("ZONE_NOT_NEEDED", 409)
    if zone in signed_zones(calc._billable(quote)):
        raise calc.CalcError("ZONE_ALREADY_SIGNED", 409)
    target = next((person for person in candidates(zone) if person.pk == target_id), None)
    if target is None:
        raise calc.CalcError("ZONE_CANDIDATE_NOT_ELIGIBLE", 400)

    crm_id = _mapped({target.pk})[target.pk]
    # Rows of people who cannot act (disabled, right taken away, never entered ERP) would keep asking for their visa
    CalcTaskAssignee.objects.filter(task=task, zone=zone).delete()
    CalcTaskAssignee.objects.create(task=task, crm_user_id=crm_id, zone=zone, user=target)
    name = calc.person_name(target)
    calc._log(
        deal,
        user,
        "Назначен исполнитель расчёта",
        f"{_ZONE_NAMES[zone]}: {name}",
        EVENT,
        {"zone": zone, "to_user_id": target.pk, "to": name, "taken": target.pk == user.pk},
    )
    calc_tasks.tell_named(deal, task, zone, target.pk, actor_id=user.pk)
    return calc._sheet(deal, task, user)
