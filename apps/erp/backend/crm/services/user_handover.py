"""RESP-3b: сотрудника отключили в CRM — его заявки и зоны расчёта переходят принявшему (программа RESPONSIBLE).

CRM при отключении называет принявшего (`transfer_to`, его `crm_user_id`): выбрал отключающий или предложила система
(заместитель). Здесь — то, что ведёт человек в ERP:

- открытые заявки (`Deal.manager` — исполнитель, `Deal.assigned_to` — ведущий): принявшему, если он может вести заявки
  (`request_executor._eligible`); иначе или без принявшего — освобождаются, и действует общее правило «заявка свободна»
  (`calc.may_act_on_request`): её берёт любой, кто отправляет КП;
- исполнители зон расчёта открытых заданий: принявшему, если он держит право зоны (зона «условия оплаты» права не имеет —
  принявшему отдаётся всегда); иначе строка снимается, и зону ведёт любой держатель права зоны (`zone_access`).

Каждая передача — строка журнала сделки; объектов у отключённого после неё не остаётся ни при каком выборе.
"""

from __future__ import annotations

from typing import Optional

from django.db import transaction
from django.db.models import Q

from accounts.models import CustomUser

from ..models import CalcTaskAssignee
from ..models import CalcZone as Zone
from ..models import Deal
from . import calculation as calc
from . import request_executor, zone_access

HANDED_OVER = "request.handed_over_on_leave"


def _receiver(crm_user_id: Optional[int]) -> Optional[CustomUser]:
    """Принявший — действующий сотрудник ERP, сопоставленный с сотрудником CRM; нет такого — объекты освобождаются."""
    from integration.models import CrmUserMapping

    if not crm_user_id:
        return None
    mapping = CrmUserMapping.objects.filter(crm_user_id=crm_user_id).select_related("user").first()
    return mapping.user if mapping and mapping.user.is_active else None


def _log(deal: Deal, leaving: CustomUser, receiver: Optional[CustomUser]) -> None:
    calc._log(
        deal,
        None,
        "Заявка передана",
        f"{calc.person_name(leaving)} → {calc.person_name(receiver) if receiver else 'свободна'}",
        HANDED_OVER,
        {
            "from_user_id": leaving.pk,
            "from": calc.person_name(leaving),
            "to_user_id": receiver.pk if receiver else None,
            "to": calc.person_name(receiver) if receiver else None,
        },
    )


@transaction.atomic
def hand_over(leaving: CustomUser, transfer_to_crm_user_id: Optional[int]) -> dict[str, int]:
    """Передать заявки и зоны расчёта `leaving`; возвращает, сколько заявок и зон передано/освобождено (для аудита)."""
    receiver = _receiver(transfer_to_crm_user_id)
    can_lead = receiver is not None and request_executor._eligible(receiver)
    moved = freed = zones_moved = zones_freed = 0

    ids = Deal.objects.filter(
        Q(manager=leaving) | Q(assigned_to=leaving), stage__code__in=calc.CLOSABLE_STAGES, is_project=False
    ).values_list("pk", flat=True)
    deals = Deal.objects.select_for_update().filter(pk__in=list(ids))
    for deal in deals:
        target = receiver if can_lead else None
        fields = []
        if deal.manager_id == leaving.pk:
            deal.manager = target
            fields.append("manager")
        if deal.assigned_to_id == leaving.pk:
            deal.assigned_to = target
            fields.append("assigned_to")
        deal.save(update_fields=fields)
        _log(deal, leaving, target)
        if target is not None:
            request_executor._notify_new_executor(deal, target, leaving)
            moved += 1
        else:
            freed += 1

    mapping = getattr(leaving, "crm_user_mapping", None)
    crm_ids = [mapping.crm_user_id] if mapping is not None else []
    rows = CalcTaskAssignee.objects.filter(
        Q(user=leaving) | Q(crm_user_id__in=crm_ids), task__deal__stage__code__in=calc.OPEN_STAGES
    ).select_related("task")
    for row in rows:
        keeps = receiver is not None and (
            row.zone == Zone.PAYMENT_TERMS or zone_access.holds_zone(receiver.pk, row.zone)
        )
        twin = (
            keeps
            and CalcTaskAssignee.objects.filter(
                task=row.task, zone=row.zone, crm_user_id=transfer_to_crm_user_id
            ).exists()
        )
        if keeps and not twin:
            row.crm_user_id, row.user = transfer_to_crm_user_id, receiver
            row.save(update_fields=["crm_user_id", "user"])
            zones_moved += 1
        else:
            row.delete()  # у принявшего зона уже есть или права на неё нет: зона свободна, её ведёт держатель права
            zones_freed += 1
    return {"requests": moved, "requests_freed": freed, "zones": zones_moved, "zones_freed": zones_freed}


def list_orphans(user, limit: int = 200) -> list[dict]:
    """«Без ответственного» в ERP: открытые заявки, чей исполнитель или ведущий не может действовать (отключён, служебная
    запись, вышел из компании). Видит тот, кто вправе их передать (`calc.may_act_on_request`): держатель `deal.manage` по
    роли или любой, кто отправляет КП, раз заявка свободна. Заявка «в общей очереди» (никого не назначено) — не сирота.
    """
    if not calc.is_seller(user):
        return []
    deals = (
        Deal.objects.filter(
            Q(manager__isnull=False) | Q(assigned_to__isnull=False),
            stage__code__in=calc.CLOSABLE_STAGES,
            is_project=False,
        )
        .select_related("manager", "assigned_to", "company")
        .order_by("id")
    )
    rows: list[dict] = []
    for deal in deals:
        if not calc.request_is_free(deal) or not calc.may_act_on_request(deal, user):
            continue
        former = deal.manager if deal.manager_id else deal.assigned_to
        rows.append(
            {
                "id": deal.pk,
                "number": deal.number or "",
                "title": deal.title or "",
                "former": calc.person_name(former) if former else None,
            }
        )
        if len(rows) >= limit:
            break
    return rows
