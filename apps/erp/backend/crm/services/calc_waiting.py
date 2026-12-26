"""«Сейчас ждём» по заявке в расчёте (REQ-WAITING): чей сейчас ход, с какого момента и «Напомнить».

Факты, из которых шаг выводится (своего статуса нет):
* заявка без задания расчёта — ждёт резолюции директора (письмо в EDS), держателя в ERP нет;
* черновик КП, где есть строки без визы, — ждут исполнители зон этих строк (`CalcTaskAssignee`); зона со строками, но
  без исполнителя, — «не назначен исполнитель зоны»;
* КП «На утверждении» — ждёт директор (маршрут EDS), человека в ERP нет.
Остальное (расчёт не начат, все визы стоят, КП одобрено или у клиента) — ход за ответственным заявки, блока нет.

«Напомнить» — только ответственному заявки (менеджер или взявший в работу): колокольчик исполнителям зон без виз, как
«Задание на расчёт»; не чаще раза в час на шаг — время прошлого напоминания берётся из журнала заявки
(`calc.waiting_reminded`), отдельной таблицы нет. Тот же ответ и тот же предел, что у «Вы ждёте других» (EDS `waiting`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from django.db import transaction
from django.utils import timezone

from ..constants import DealStageCode, QuoteStatusCode
from ..models import ActivityLog, CalcTask, Deal, Quote
from . import calc_tasks
from . import calculation as calc
from . import zone_access

REMINDED = "calc.waiting_reminded"
#: Не чаще одного напоминания на шаг в час (как EDS `waiting.REMIND_INTERVAL`).
REMIND_INTERVAL = timedelta(hours=1)
STEPS = ("resolution", "calc", "quote_approval")


def _zones_without_visa(quote: Quote) -> set[str]:
    zones: set[str] = set()
    for item in calc._billable(quote):
        if not calc._signed(item):
            zones.add(calc.zone_of(item))
    return zones


def _last_reminder(deal: Deal, step: str) -> Optional[datetime]:
    logs = ActivityLog.objects.filter(deal=deal, event_code=REMINDED, event_params__step=step)
    return logs.order_by("-timestamp").values_list("timestamp", flat=True).first()


def _holders(task: CalcTask, zones: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Кто ведёт зоны без виз и зоны, у которых вести некому. Назначенный, который действовать не может, в расчёт не идёт
    (`visa_assignees`): свободную зону ведут те, кто может её взять (`zone_holders`). Покрытие зон считается парой
    «человек, зона»: один человек на двух зонах ведёт обе, свободной ни одна не становится (ZONE-EXEC-2). Повторы людей
    снимает тот, кто им пишет (`remind`)."""
    from integration.models import CrmUserMapping

    people: dict[tuple[int, str], dict[str, Any]] = {}
    named = calc_tasks.visa_assignees(task, persist=False, acting_only=True)
    for crm_id, zone, user_id in named:
        if zone in zones and user_id and (user_id, zone) not in people:
            row = task.assignees.filter(crm_user_id=crm_id).select_related("user").first()
            name = calc.person_name(row.user) if row and row.user_id else None
            people[user_id, zone] = {"user_id": user_id, "crm_user_id": crm_id, "zone": zone, "name": name}
    free = zones - {zone for _user_id, zone in people}
    for zone in sorted(free):
        holders = zone_access.zone_holders(zone)
        crm_ids = dict(CrmUserMapping.objects.filter(user__in=holders).values_list("user_id", "crm_user_id"))
        for holder in holders:
            name = calc.person_name(holder)
            people[holder.pk, zone] = {
                "user_id": holder.pk,
                "crm_user_id": crm_ids[holder.pk],
                "zone": zone,
                "name": name,
            }
    missing = zones - {zone for _user_id, zone in people}
    return list(people.values()), sorted(missing)


def _others(deal: Deal, task: CalcTask, zones: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Кого ждёт ответственный: исполнители зон без виз, кроме него самого; зона, которую держит только он, — его ход."""
    people, missing = _holders(task, zones)
    mine = {deal.manager_id, deal.assigned_to_id}
    return [p for p in people if p["user_id"] not in mine], missing


def current(deal: Deal, task: Optional[CalcTask], user) -> Optional[dict[str, Any]]:
    """Шаг, который держит не ответственный заявки; `None`, когда ход за ним самим или заявка вне расчёта."""
    stage = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    open_stages = (
        calc.OPEN_STAGES
        if task is not None
        else tuple(s for s in calc.CLOSABLE_STAGES if s != DealStageCode.QUOTE_SENT)
    )
    if stage not in open_stages or deal.is_project:
        return None
    if task is None:
        return _block("resolution", [], [], deal.created_at, deal, user)
    quote = calc.calc_quote(deal)
    if quote is None or not quote.status_id:
        return None
    if quote.status.code == QuoteStatusCode.PENDING_APPROVAL:
        return _block("quote_approval", [], [], quote.updated_at, deal, user)
    if quote.status.code != QuoteStatusCode.DRAFT:
        return None
    zones = _zones_without_visa(quote)
    if not zones:
        return None
    people, missing = _others(deal, task, zones)
    if not people and not missing:
        return None
    nudge = [p for p in people if p["user_id"] != user.pk]  # a person's own press: everyone waited for, but them
    return _block("calc", people, missing, task.decided_at or deal.created_at, deal, user, nudge=nudge)


def _block(step, people, missing_zones, since, deal, user, *, nudge=()) -> dict[str, Any]:
    owner = calc.may_act_on_request(deal, user)
    last = _last_reminder(deal, step)
    until = last + REMIND_INTERVAL if last else None
    open_now = until is None or timezone.now() >= until
    return {
        "step": step,
        "holders": [{"crm_user_id": p["crm_user_id"], "name": p["name"], "zone": p["zone"]} for p in people],
        "missing_zones": missing_zones,
        "since": since.isoformat() if since else None,
        "last_reminded_at": last.isoformat() if last else None,
        "remind_available_at": until.isoformat() if until and not open_now else None,
        "remindable": bool(owner and nudge),
    }


@transaction.atomic
def remind(deal_id: int, user) -> dict[str, Any]:
    """«Напомнить» исполнителям, которых ждёт расчёт; не чаще раза в час на шаг (429 `REMIND_TOO_SOON`)."""
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws
    from notifications.text_format import request_ref

    calc._require_staff(user)
    deal = calc._locked_deal_or_404(deal_id)
    deal = Deal.objects.select_related("stage", "manager").get(pk=deal.pk)
    task = calc.latest_task(deal.id)
    if not calc.may_act_on_request(deal, user):
        raise calc.request_refusal()
    block = current(deal, task, user)
    if block is None or not block["remindable"]:
        raise calc.CalcError("NO_ONE_TO_REMIND", 409)
    last = _last_reminder(deal, block["step"])
    if last is not None and timezone.now() < last + REMIND_INTERVAL:
        until = last + REMIND_INTERVAL
        raise calc.CalcError(
            "REMIND_TOO_SOON",
            429,
            available_at=until.isoformat(),
            retry_after_seconds=max(1, int((until - timezone.now()).total_seconds())),
        )
    assert task is not None
    waited: dict[int, dict[str, Any]] = {}  # one reminder per person, whatever number of zones they lead
    for p in _others(deal, task, {h["zone"] for h in block["holders"]})[0]:
        if p["user_id"] != user.pk:
            waited.setdefault(p["user_id"], {**p, "zones": []})["zones"].append(p["zone"])
    recipients = list(waited.values())
    sent: list[int] = []
    ntype = NotificationType.objects.filter(code="INFO").first()
    for person in recipients:
        notification = Notification.objects.create(
            user_id=person["user_id"],
            type=ntype,
            title="Напоминание: расчёт ждёт вас",
            message=f"Расчёт по заявке {request_ref(deal)}: нужна ваша виза. Напоминает {calc.person_name(user)}.",
            link=f"#deal/{deal.id}",
            deal=deal,
            event_code=REMINDED,
            event_params={"deal_id": deal.id, "step": block["step"], "zones": sorted(person["zones"])},
        )
        push_notification_ws(notification)
        sent.append(notification.pk)
    calc_tasks.stamp_calc_open(sent, deal)  # the row leaves the bell by the same facts as the task's one
    now = timezone.now()
    calc._log(
        deal,
        user,
        "Напоминание исполнителям расчёта",
        ", ".join(p["name"] or "—" for p in recipients),
        REMINDED,
        {"step": block["step"], "recipients": [p["crm_user_id"] for p in recipients]},
    )
    return {"reminded_at": now.isoformat()}
