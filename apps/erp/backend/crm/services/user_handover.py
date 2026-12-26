"""RESP-3b: сотрудника отключили в CRM — его заявки и зоны расчёта переходят принявшему (программа RESPONSIBLE).

CRM при отключении называет принявшего (`transfer_to`, его `crm_user_id`): выбрал отключающий или предложила система
(заместитель). Здесь — то, что ведёт человек в ERP:

- открытые заявки (`Deal.manager` — исполнитель, `Deal.assigned_to` — ведущий): принявшему, если он может вести заявки
  (`request_executor._eligible`); иначе или без принявшего — остаются на нём и попадают в «Без ответственного» (со словом,
  кто был: `list_orphans`), а действует общее правило «заявка свободна» (`calc.may_act_on_request`): её берёт любой, кто
  отправляет КП. Заявки и проекты — все, что ещё не закрыты (после КП и подписания договора тоже);
- исполнители зон расчёта открытых заданий: принявшему, если он держит право зоны (зона «условия оплаты» права не имеет —
  принявшему отдаётся всегда); иначе строка снимается, и зону ведёт любой держатель права зоны (`zone_access`).

Каждая передача — строка журнала сделки; объектов у отключённого после неё не остаётся ни при каком выборе.
"""

from __future__ import annotations

from typing import Optional

from django.db import transaction
from django.db.models import Max, Q

from accounts.models import CustomUser
from notifications.models import Notification

from ..models import CalcTask, CalcTaskAssignee
from ..models import CalcZone as Zone
from ..models import Deal
from . import calc_tasks
from . import calculation as calc
from . import request_executor, zone_access

#: Что ещё в работе у человека: заявки до КП, отправленное КП и проекты после подписания договора; закрытые — история.
ACTIVE_DEAL_STAGES = request_executor.IN_WORK_STAGES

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


def _without_executor(deal_ids: list[int]) -> int:
    """How many of these requests are in calculation with no executor of a visa zone at all (one query)."""
    latest = CalcTask.objects.filter(deal_id__in=deal_ids).values("deal_id").annotate(last=Max("id")).values("last")
    tasks = CalcTask.objects.filter(pk__in=latest, deal__stage__code__in=calc.OPEN_STAGES)
    return tasks.exclude(assignees__zone__in=(Zone.GOODS, Zone.SERVICES)).count()


def _notify_summary(deals: list[Deal], receiver: CustomUser, leaving: CustomUser) -> None:
    """Одно уведомление принявшему на всю передачу, а не по заявке на каждую (RESP-3b)."""
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws

    first = deals[0]
    waiting = _without_executor([d.pk for d in deals])
    costing = f" Расчёт без исполнителя: {waiting}." if waiting else ""
    notification = Notification.objects.create(
        user_id=receiver.pk,
        type=NotificationType.objects.filter(code="INFO").first(),
        title="Вам передали заявки",
        message=f"Заявок и проектов: {len(deals)}.{costing} Передал(а) {calc.person_name(leaving)}.",
        link=f"#deal/{first.id}",
        deal=first,
        event_code="calc.request_handed_over",
        event_params={"deal_ids": [d.id for d in deals][:50], "count": len(deals)},
    )
    push_notification_ws(notification)


@transaction.atomic
def hand_over(leaving: CustomUser, transfer_to_crm_user_id: Optional[int]) -> dict[str, int]:
    """Передать заявки и зоны расчёта `leaving`; возвращает, сколько заявок и зон передано/освобождено (для аудита)."""
    receiver = _receiver(transfer_to_crm_user_id)
    can_lead = receiver is not None and request_executor._eligible(receiver)
    moved = freed = zones_moved = zones_freed = 0
    moved_deals: list[Deal] = []
    freed_ids: list[int] = []

    ids = Deal.objects.filter(
        Q(manager=leaving) | Q(assigned_to=leaving), stage__code__in=ACTIVE_DEAL_STAGES
    ).values_list("pk", flat=True)
    deals = Deal.objects.select_for_update().filter(pk__in=list(ids))
    for deal in deals:
        if not can_lead:
            freed_ids.append(deal.pk)
            freed += 1  # остаётся на отключённом: видна в «Без ответственного» с его именем, берёт её любой, кто вправе
            continue
        target = receiver
        fields = []
        if deal.manager_id == leaving.pk:
            deal.manager = target
            fields.append("manager")
        if deal.assigned_to_id == leaving.pk:
            deal.assigned_to = target
            fields.append("assigned_to")
        deal.save(update_fields=fields)
        _log(deal, leaving, target)
        moved_deals.append(deal)
        moved += 1

    # CALC-SIGNAL-1: the leaver's own costing rows are done with
    Notification.objects.filter(
        user=leaving, is_read=False, event_code__in=(calc_tasks.ASSIGNED, calc_tasks.EXECUTOR_MISSING)
    ).update(is_read=True)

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
    # after the zones moved. One summary for the receiver (RESP-3b), no row per request
    if moved_deals and receiver is not None:
        _notify_summary(moved_deals, receiver, leaving)
    if freed_ids:
        calc_tasks.ask_about_unattended(freed_ids, gone=leaving.pk)
    return {"requests": moved, "requests_freed": freed, "zones": zones_moved, "zones_freed": zones_freed}


def list_orphans(user, limit: int = 200) -> list[dict]:
    """«Без ответственного» в ERP: незакрытые заявки и проекты, чей исполнитель или ведущий не может действовать
    (отключён, служебная запись, вышел из компании), с именем прежнего. Видит тот, кто вправе их передать
    (`calc.may_act_on_request`): держатель `deal.manage` по роли или любой, кто отправляет КП, раз заявка свободна.
    Заявка «в общей очереди» (никого не назначено) — не сирота. Запросов к базе — постоянное число: права зрителя
    считаются один раз, а «может ли действовать» — один раз на человека, не на заявку."""
    if not calc.is_seller(user):
        return []
    manage = calc.holds_by_role(user, calc.Permission.DEAL_MANAGE.value)
    send = calc.holds_by_role(user, calc.Permission.QUOTE_SEND.value)
    if not (manage or send):
        return (
            []
        )  # свободную заявку берёт держатель `deal.manage` или отправляющий КП; ведущим зритель тут быть не может
    deals = (
        Deal.objects.filter(Q(manager__isnull=False) | Q(assigned_to__isnull=False), stage__code__in=ACTIVE_DEAL_STAGES)
        .select_related("manager__crm_user_mapping", "assigned_to__crm_user_mapping")
        .order_by("id")
    )
    can_act: dict[int, bool] = {}

    def acts(person) -> bool:
        if person.pk not in can_act:
            can_act[person.pk] = calc.leader_can_act(person)
        return can_act[person.pk]

    rows: list[dict] = []
    for deal in deals:
        leaders = [p for p in (deal.manager, deal.assigned_to) if p is not None]
        if any(acts(p) for p in leaders):
            continue
        former = leaders[0]
        rows.append(
            {
                "id": deal.pk,
                "number": deal.number or "",
                "title": deal.title or "",
                "former": calc.person_name(former),
                "former_crm_user_id": getattr(getattr(former, "crm_user_mapping", None), "crm_user_id", None),
            }
        )
        if len(rows) >= limit:
            break
    return rows
