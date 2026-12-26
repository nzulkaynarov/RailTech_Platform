"""Сделка по решениям директора в EDS (EDS-01, runbook волны 12 §2.4): резолюция → задание расчёта, отказ → LOST.

* `apply_resolution` — `eds.letter.resolved`: задание расчёта по сделке (`CalcTask`, одно на письмо): исполнители с зоной,
  срок, порог маржи; сделка переходит в «Расчёт» (FSM `CALCULATING`, в контракте — `quoting`). Повтор того же события —
  без изменений; новая резолюция того же письма обновляет задание. Сотрудник CRM без пользователя ERP (`CrmUserMapping`) —
  исполнитель без пользователя и предупреждение в журнале сделки, не ошибка.
* `apply_letter_rejection` — `eds.letter.rejected`: сделка в `CLOSED_LOST` с причиной (обычный переход FSM: событие
  `deal.lost` с `lost_reason` публикуется в той же транзакции) — только до отправки КП клиенту; позже — WARNING в журнал.
  Сделка уже проиграна — без изменений.

Вызываются обработчиками шины (`integration/services/eds_inbound.py`) в транзакции записи inbox: исключение — автоповтор
шины, поэтому «нельзя применить» (стадия не пускает, сделка закрыта) — запись в журнал, а не исключение.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Iterable, Optional
from uuid import UUID

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from notifications.text_format import request_ref, text_date

from ..constants import DealStageCode
from ..models import ActivityLog, CalcTask, CalcTaskAssignee
from ..models import CalcZone as Zone
from ..models import Deal
from .zone_access import assigners, cached_holders, holders_of, holds_zone
from .zone_access import people as people_of
from .zone_access import zone_permission

logger = logging.getLogger(__name__)

_VISA_ZONES = (Zone.GOODS, Zone.SERVICES)

#: Стадии FSM, из которых резолюция переводит сделку в «Расчёт». Дальше сделка уже ушла (КП отправлено, договор) или
#: закрыта (выиграна, проиграна) — резолюция её не двигает и не переоткрывает: запись WARNING в журнал.
_BEFORE_CALCULATION = {
    DealStageCode.DRAFT,
    DealStageCode.KYC_PENDING,
    DealStageCode.RFQ_OPEN,
    DealStageCode.SOURCING,
}
#: Стадии, в которых отказ директора по письму закрывает сделку (до отправки КП клиенту). После отправки КП судьбу
#: сделки решает клиент и менеджер — отказ по письму пишется в журнал WARNING, сделка не закрывается.
_REJECTABLE = _BEFORE_CALCULATION | {DealStageCode.CALCULATING}


@dataclass
class Assignment:
    crm_user_id: int
    zone: str


@dataclass
class ResolutionOutcome:
    task: CalcTask
    created: bool
    changed: bool
    unknown_crm_user_ids: list[int] = field(default_factory=list)


def deal_log(
    deal: Optional[Deal],
    action: str,
    detail: str,
    *,
    event_code: str,
    event_params: Optional[dict] = None,
    level: str = "INFO",
) -> ActivityLog:
    """Строка журнала сделки от имени системы (решение пришло из EDS, пользователя ERP за ним нет)."""
    return ActivityLog.objects.create(
        action=action,
        detail=detail,
        user=None,
        level=level,
        entity_type="deal" if deal is not None else "eds_letter",
        entity_id=deal.id if deal is not None else None,
        deal=deal,
        company_id=deal.company_id if deal is not None else None,
        event_code=event_code,
        event_params=event_params or {},
    )


def latest_task(deal_id: Optional[int]) -> Optional[CalcTask]:
    """Действующее задание расчёта сделки — по последней резолюции."""
    if not deal_id:
        return None
    return CalcTask.objects.filter(deal_id=deal_id).order_by("-decided_at", "-id").first()


def visa_zones_of(task: Optional[CalcTask], crm_user_id: Optional[int]) -> list[str]:
    """Зоны виз (goods, services), в которых сотрудник (по `crm_user_id`: исполнителя могли завести в ERP позже
    резолюции) — исполнитель задания."""
    if task is None or not crm_user_id:
        return []
    zones = task.assignees.filter(crm_user_id=crm_user_id, zone__in=[Zone.GOODS, Zone.SERVICES]).values_list(
        "zone", flat=True
    )
    return sorted(set(zones))


def visa_assignees(
    task: Optional[CalcTask], *, persist: bool = True, acting_only: bool = False
) -> list[tuple[int, str, Optional[int]]]:
    """Исполнители зон goods/services задания: (crm_user_id, зона, пользователь ERP | None) по порядку назначения.

    Исполнителя, заведённого в ERP после резолюции, находит по `CrmUserMapping`; `persist=True` (отправка КП) записывает
    привязку в задание, `persist=False` (превью, только чтение) — нет.

    RESP-CALC: `acting_only=True` (экран расчёта, «Сейчас ждём») — только те, кто может действовать; нет учётной записи
    ERP, отключён, потерял право зоны по роли (суперпользователь без роли — тоже) — не исполнитель: зона свободна, её ведёт любой держатель
    права (`zone_access`). Цепочка виз КП и снимок EDS берут всех назначенных, как прежде.
    """
    if task is None:
        return []
    from .calculation import ZONE_PERMISSION
    from .zone_access import holder_ids

    rows = list(task.assignees.filter(zone__in=[Zone.GOODS, Zone.SERVICES]).order_by("id"))
    found = _users_by_crm_id({row.crm_user_id for row in rows if row.user_id is None})
    holders = {zone: holder_ids(perm) for zone, perm in ZONE_PERMISSION.items()}
    result = []
    for row in rows:
        user_id = row.user_id or found.get(row.crm_user_id)
        if acting_only and user_id not in holders[row.zone]:
            continue
        if persist and row.user_id is None and user_id:
            row.user_id = user_id
            row.save(update_fields=["user"])
        result.append((row.crm_user_id, row.zone, user_id))
    return result


def acting_assignees_many(tasks: Iterable[CalcTask]) -> dict[int, list[tuple[int, str, Optional[int]]]]:
    """`visa_assignees(acting_only=True, persist=False)` сразу для многих заданий — запросов столько же, сколько у одного
    (реестр заявок: без N+1)."""
    from .calculation import ZONE_PERMISSION
    from .zone_access import holder_ids

    ids = [task.pk for task in tasks]
    out: dict[int, list[tuple[int, str, Optional[int]]]] = {pk: [] for pk in ids}
    rows = list(CalcTaskAssignee.objects.filter(task_id__in=ids, zone__in=[Zone.GOODS, Zone.SERVICES]).order_by("id"))
    found = _users_by_crm_id({row.crm_user_id for row in rows if row.user_id is None})
    holders = {zone: holder_ids(perm) for zone, perm in ZONE_PERMISSION.items()}
    for row in rows:
        user_id = row.user_id or found.get(row.crm_user_id)
        if user_id in holders[row.zone]:
            out[row.task_id].append((row.crm_user_id, row.zone, user_id))
    return out


def required_visa_zones(task: Optional[CalcTask]) -> list[str]:
    """Чьи визы нужны расчёту: зоны goods/services исполнителей резолюции."""
    if task is None:
        return []
    zones = task.assignees.filter(zone__in=[Zone.GOODS, Zone.SERVICES]).values_list("zone", flat=True)
    return sorted(set(zones))


def _users_by_crm_id(crm_user_ids: Iterable[int]) -> dict[int, int]:
    from integration.models import CrmUserMapping

    rows = CrmUserMapping.objects.filter(crm_user_id__in=list(crm_user_ids), user__is_active=True)
    return dict(rows.values_list("crm_user_id", "user_id"))


#: CALC-SIGNAL-1: the two rows of a costing task — «yours to cost» and «a zone has nobody, told to the lead».
ASSIGNED = "deal.calc_assigned"
EXECUTOR_MISSING = "deal.calc_executor_missing"

_ZONE_WORDS = {Zone.GOODS: "товары", Zone.SERVICES: "услуги"}


def _notify(user_id: int, deal: Deal, task: CalcTask, *, title: str, message: str, code: str, **params) -> int:
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws

    notification = Notification.objects.create(
        user_id=user_id,
        type=NotificationType.objects.filter(code="INFO").first(),
        title=title,
        message=message,
        link=f"#deal/{deal.id}",
        deal=deal,  # ТЕСТ-2: по сделке шлюз уведомлений решает, тестовая ли она
        event_code=code,
        event_params={"deal_id": deal.id, "letter_number": task.letter_number, "due": task.due.isoformat(), **params},
    )
    push_notification_ws(notification)
    return notification.pk


#: The Platform bell cuts a row at this length, so the «нужен исполнитель» text is built to fit it.
BELL_TEXT = 160


def _names(names: list[str], shown: int) -> str:
    """Two names at most and «и ещё N»: the full list of who can take a zone is on the screen the row leads to."""
    rest = len(names) - shown
    return ", ".join(names[:shown]) + (f" и ещё {rest}" if rest > 0 else "")


def _takers(zones: list[str], gone: Optional[int], shown: int) -> str:
    """Who can take the zones, or who grants the right when nobody holds it. `gone` — a person being disabled right
    now, not named."""
    names: dict[str, None] = {}
    bare = []
    for zone in zones:
        holders = people_of([user for user in holders_of(zone_permission(zone)) if user.pk != gone])
        if not holders:
            bare.append(_ZONE_WORDS[zone])
        names.update(dict.fromkeys(person["name"] for person in holders))
    if not names:
        grant = [p["name"] for p in people_of([u for u in assigners() if u.pk != gone], assign=True)]
        return f"Права ни у кого нет, выдать может: {_names(grant, shown)}." if grant else "Права ни у кого нет."
    text = f"Взять могут: {_names(list(names), shown)}."
    return f"{text} На {' и '.join(bare)} права ни у кого нет." if bare else text


def _any_holder(zones: list[str], gone: Optional[int]) -> bool:
    return any(user.pk != gone for zone in zones for user in holders_of(zone_permission(zone)))


def _executor_text(deal: Deal, task: CalcTask, zones: list[str], *, gone: Optional[int] = None, more: str = "") -> str:
    """What matters comes first and the whole fits `BELL_TEXT`: the request and the client, the zones with nobody, the
    names. The second name is dropped before the client is shortened, then the names give way to «в заявке»; the
    deadline is added only when there is room. `more` — «Ещё заявок…», closes the row and has its room kept."""
    tail = f" {more}" if more else ""
    limit = BELL_TEXT - len(tail)
    head = request_ref(deal)
    lack = f": нет исполнителя: {', '.join(_ZONE_WORDS[zone] for zone in zones)}. "
    takers = _takers(zones, gone, 2)
    if len(head + lack + takers) > limit:
        takers = _takers(zones, gone, 1)
    if len(head + lack + takers) > limit:  # the screen the row leads to names everybody
        takers = "Кто может взять — в заявке." if _any_holder(zones, gone) else "Права нет — кто выдаст, в заявке."
    room = limit - len(head + lack + takers) - 2
    client = deal.company.name if deal.company_id else ""
    if client and room >= min(len(client), 8):
        head = f"{head}, {client if len(client) <= room else client[: room - 1].rstrip() + '…'}"
    text = head + lack + takers
    if len(text) > limit:  # a very long request number or prefix: cut between words, never inside one
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,.:—") + "…"
    due = f" Срок {text_date(task.due)}."
    return (text + due if len(text + due) <= limit else text) + tail


def _subject(deal: Deal, task: CalcTask, resolution: bool) -> str:
    subject = f"расчёт по заявке {request_ref(deal)} до {text_date(task.due)}"
    return f"Резолюция по {task.letter_number}: {subject}" if resolution else subject[0].upper() + subject[1:]


def _ask_for_executor(
    user_id: int,
    deal: Deal,
    task: CalcTask,
    zones: list[str],
    *,
    lead: Optional[int],
    gone: Optional[int],
    more: str,
    state: dict[str, str],
) -> int:
    """`more` — «Ещё заявок…» of a cut hand-over, kept in the row so that a later rewrite does not lose it."""
    return _notify(
        user_id,
        deal,
        task,
        title="Расчёту нужен исполнитель",
        message=_executor_text(deal, task, zones, gone=gone, more=more),
        code=EXECUTOR_MISSING,
        zones=zones,
        lead=lead,
        more=more,
        state=state,
    )


def _still_told(deal: Deal, letter_number: str) -> frozenset[tuple[str, int]]:
    """(zone, person) of the unread «Задание на расчёт» rows of this letter — also of the only holder of a free zone."""
    from notifications.models import Notification

    rows = Notification.objects.filter(
        deal=deal, event_code=ASSIGNED, is_read=False, event_params__letter_number=letter_number
    )
    return frozenset((zone, row.user_id) for row in rows for zone in (row.event_params or {}).get("zones") or [])


def open_executor_zones(deal: Deal, task: CalcTask, zones: Iterable[str]) -> list[str]:
    """Of `zones`, those still waiting for an executor: nobody named who can act, and the calculation needs the zone."""
    from .calculation import calc_quote
    from .zone_access import needed_zones

    taken = {zone for _c, zone, _u in visa_assignees(task, persist=False, acting_only=True)}
    quote = calc_quote(deal)
    still = set(zones) - taken
    return sorted(still if quote is None else still & needed_zones(quote))


def zones_without_executor(deal: Deal, task: CalcTask) -> set[str]:
    """The zones the calculation waits for an executor in: nobody named who can act, needed by the lines and not
    signed."""
    from .calc_zone_executor import signed_zones
    from .calculation import _billable, calc_quote

    free = set(open_executor_zones(deal, task, _VISA_ZONES))
    quote = calc_quote(deal) if free else None
    return free - signed_zones(_billable(quote)) if quote is not None else free


#: One change sends one recipient so many «нужен исполнитель» rows at most, and as many «Задание на расчёт»; one of them
#: says how many more requests wait.
UNATTENDED_CAP = 3


@dataclass
class _Plan:
    """What one request owes after a change, computed before anything is sent: the cap is counted over all of them."""

    deal: Deal
    task: CalcTask
    situation: dict[str, str]  # waiting zone -> «none», «one:<user>» or «several»
    doers: dict[int, list[str]]  # «Задание на расчёт» to send
    asked: list[int] = field(default_factory=list)  # recipients of a new «нужен исполнитель»
    zones: list[str] = field(default_factory=list)  # and the zones it names
    lead: Optional[int] = None
    rows: list = field(default_factory=list)  # unread «нужен исполнитель» rows that are there already
    read: list = field(default_factory=list)  # and the read ones
    covered: set[str] = field(default_factory=set)  # zones in the hands of a «Задание»
    notes: dict[int, str] = field(default_factory=dict)  # words in front of a «Задание»


def _takers_state(takers: set[int]) -> str:
    if len(takers) == 1:
        return f"one:{next(iter(takers))}"
    return "several" if takers else "none"


def _unchanged(written: str, now: str) -> bool:
    """A second person who got the right takes nothing away from the one who was told he is the only one."""
    return written == now or (written.startswith("one") and now == "several")


def _plan(
    deal: Deal,
    task: CalcTask,
    *,
    actor_id: Optional[int],
    gone: Optional[int],
    newcomer: Optional[int],
    named: list[tuple[str, int]],
    told: frozenset[tuple[str, int]],
    dropped: frozenset[tuple[str, int]],
    only: Optional[frozenset[str]],
    freed: frozenset[str],
) -> _Plan:
    """Brings the existing rows of the request up to date (closes and narrows them) and says what is still owed."""
    from notifications.models import Notification

    from .calculation import ZONE_PERMISSION
    from .deal_recipients import calc_lead_ids, calc_task_audience, executor_row_holders
    from .zone_access import taker_ids

    waiting = zones_without_executor(deal, task)
    takers = {zone: taker_ids(perm) - {gone} for zone, perm in ZONE_PERMISSION.items()}
    situation = {zone: _takers_state(takers[zone]) for zone in waiting}
    acting: dict[str, set[int]] = {}
    for _crm_id, zone, user_id in visa_assignees(task, persist=False, acting_only=True):
        acting.setdefault(zone, set()).add(user_id)
    lead = next(iter(calc_lead_ids(deal, gone=gone)), None)
    rows = list(Notification.objects.filter(deal=deal, event_code__in=(ASSIGNED, EXECUTOR_MISSING)).order_by("pk"))
    askers: set[int] = set()
    if any(row.event_code == EXECUTOR_MISSING for row in rows):
        askers = executor_row_holders(deal, sorted(waiting), lead, gone=gone)

    by_task: set[str] = set()
    in_row: set[str] = set()
    unread: list[Notification] = []
    read: list[Notification] = []
    for row in rows:
        params = dict(row.event_params or {})
        zones = params.get("zones") or []
        written = params.get("state")  # None: the row is older than the marker and is taken at today's situation
        state = {z: s for z, s in (written or {}).items() if z in waiting and _unchanged(s, situation[z])}
        if row.event_code == ASSIGNED:
            state = {z: s for z, s in state.items() if row.user_id in takers[z]}
            mine = [
                z
                for z in zones
                if z not in _VISA_ZONES
                or row.user_id in acting.get(z, ())
                or (
                    z in waiting
                    and row.user_id in takers[z]
                    # removed from the zone by the resolution while others can take it: nothing is asked of him
                    and ((z, row.user_id) not in dropped or takers[z] == {row.user_id})
                )
            ]
            if not row.is_read:
                row.is_read = not mine
                params["zones"] = mine or zones
            sole = {z for z in mine if z in waiting and takers[z] == {row.user_id}}
            if written is None:  # also the one who was alone until this change gave the right to another
                alone = _takers_state({row.user_id})
                lost = freed if row.is_read else frozenset()
                state = {z: alone for z in mine if z in waiting - lost and takers[z] - {newcomer} == {row.user_id}}
            # written about a free zone and still true, or unread at the only one who can (he was its executor)
            covers = {z for z in mine if z in state} | (sole if not row.is_read else set())
            by_task |= covers
        else:
            # it still answers the question «who answers for the request», and its reader can still act
            answers = params.get("lead") == lead and row.user_id in askers
            if not answers:
                state = {}
                row.is_read = True
                params["state"] = state
            else:
                if written is None or not row.is_read:
                    lost = freed if row.is_read else frozenset()
                    state = {z: situation[z] for z in zones if z in waiting - lost}
                covers = {z for z in zones if z in state}
                in_row |= covers
                (read if row.is_read else unread).append(row)
        if not row.is_read and row.event_code == ASSIGNED:
            state = {z: situation[z] for z in covers}  # what the reader is about to read is true today
        params["state"] = state
        if params != row.event_params or row.is_read:
            row.event_params = params
            row.save(update_fields=["event_params", "is_read"])
    if newcomer:  # the only one who can has just appeared: he is told, a row written before him is not enough
        in_row -= {z for z in waiting if takers[z] == {newcomer}}

    plan = _Plan(
        deal=deal, task=task, situation=situation, doers={}, lead=lead, rows=unread, read=read, covered=by_task
    )
    open_zones = waiting if only is None else waiting & only
    owed = calc_task_audience(deal, open_zones - by_task - in_row, [], actor_id=actor_id, gone=gone)
    if owed.unnamed:  # a new row replaces the unread one, so it is built over every zone no «Задание» covers
        owed = calc_task_audience(deal, open_zones - by_task, [], actor_id=actor_id, gone=gone)
        plan.asked, plan.zones = owed.lead, owed.unnamed
    plan.doers = owed.doers
    already = told | _still_told(deal, task.letter_number)
    for user_id, own in calc_task_audience(deal, {z for z, _u in named}, named, actor_id=actor_id).doers.items():
        if not all((zone, user_id) in already for zone in own):
            plan.doers[user_id] = sorted({*own, *plan.doers.get(user_id, [])})
    return plan


def _cap_tasks(plans: list[_Plan]) -> None:
    """No person gets more than `UNATTENDED_CAP` «Задание на расчёт» of one change; the last one says how many more."""
    mine: dict[int, list[_Plan]] = {}
    for plan in plans:  # by due date
        for uid in plan.doers:
            mine.setdefault(uid, []).append(plan)
    for uid, owed in mine.items():
        cut = owed[UNATTENDED_CAP:]
        if not cut:
            continue
        for plan in cut:
            del plan.doers[uid]
        owed[UNATTENDED_CAP - 1].notes[uid] = f"Ещё заявок: {len(cut)} (ждут расчёта в «Задачах»)."


def _drop_old_notes(deal_ids: list[int], sent: list[int]) -> None:
    """The number of an earlier change is not true after this one."""
    from notifications.models import Notification

    rows = Notification.objects.filter(
        deal_id__in=deal_ids, event_code=ASSIGNED, is_read=False, event_params__more__startswith="Ещё"
    ).exclude(pk__in=sent)
    for row in rows:
        words = row.event_params["more"]  # a row sent before them moved to the end still starts with them
        row.message = row.message.removeprefix(words).removesuffix(f" {words}")
        row.event_params = {**row.event_params, "more": ""}
        row.save(update_fields=["message", "event_params"])


def _cap(
    plans: list[_Plan], *, gone: Optional[int], handed: frozenset[int], receiver: Optional[int]
) -> dict[int, tuple[int, str]]:
    """Takes recipients off the requests over `UNATTENDED_CAP`; returns their words «Ещё заявок…» and the request whose
    row says them — the last one sent. A request a person
    already holds an unread row for is rewritten, not added, and not counted."""
    from .deal_recipients import calc_lead_ids

    new: dict[int, list[_Plan]] = {}
    for plan in plans:  # by due date
        holding = {row.user_id for row in plan.rows}
        for uid in plan.asked:
            if uid not in holding:
                new.setdefault(uid, []).append(plan)
    said = {}
    for uid, mine in new.items():
        cut = mine[UNATTENDED_CAP:]
        if not cut:
            continue
        where = set()
        for plan in cut:
            plan.asked = [other for other in plan.asked if other != uid]
            if not calc_lead_ids(plan.deal, gone=gone):
                where.add("в «Без ответственного»")
            else:
                where.add("в переданных" if uid == receiver and plan.deal.pk in handed else "в «Заявках»")
        said[uid] = (mine[UNATTENDED_CAP - 1].deal.pk, f"Ещё заявок: {len(cut)} ({' и '.join(sorted(where))}).")
    return said


def _strike(row, zones: set[str]) -> None:
    """The zones the row is no longer a notice of."""
    state = row.event_params.get("state") or {}
    row.event_params = {**row.event_params, "state": {z: s for z, s in state.items() if z not in zones}}
    row.save(update_fields=["event_params", "is_read"])


def _apply(
    plan: _Plan, said: dict[int, tuple[int, str]], *, gone: Optional[int], batch: bool, resolution: bool
) -> list[int]:
    deal, task = plan.deal, plan.task
    holding = {row.user_id: ((row.event_params or {}).get("more") or "").strip() for row in plan.rows}

    def words(uid: int) -> str:
        last, text = said.get(uid, (None, ""))
        if last == deal.pk:
            return text
        return "" if batch else holding.get(uid, "")

    state = {zone: plan.situation[zone] for zone in plan.zones}
    covered = plan.covered | {zone for own in plan.doers.values() for zone in own}
    ids: list[int] = []
    for row in plan.read:
        _strike(row, covered)  # a zone now told by a «Задание» is not told by an old row too
    for row in plan.rows:
        zones = sorted(z for z in row.event_params["zones"] if z in plan.situation and z not in covered)
        if plan.zones or not zones:  # replaced by the new one, or nothing left: what we close says nothing any more
            row.is_read = True
            _strike(row, set(row.event_params["zones"]))
            continue
        _strike(row, covered)
        more = words(row.user_id)
        message = _executor_text(deal, task, zones, gone=gone, more=more)
        if message != row.message:  # rewritten in place: nobody is rung twice
            row.message = message
            row.event_params = {**row.event_params, "zones": zones, "more": more}
            row.save(update_fields=["message", "event_params"])
    for uid in plan.asked:
        more = words(uid)
        ids.append(_ask_for_executor(uid, deal, task, plan.zones, lead=plan.lead, gone=gone, more=more, state=state))
    subject = f"{_subject(deal, task, resolution)}."
    for uid, own in plan.doers.items():
        seen = {zone: plan.situation[zone] for zone in own if zone in plan.situation}
        more = plan.notes.get(uid, "")
        message = subject
        if more:  # the request first; the number must not fall off the end of a long bell row
            tail = f" {more}"
            if len(subject) + len(tail) > BELL_TEXT:
                subject_room = BELL_TEXT - len(tail) - 1
                message = subject[:subject_room].rsplit(" ", 1)[0].rstrip(" ,.:—") + "…"
            message += tail
        ids.append(
            _notify(
                uid,
                deal,
                task,
                title="Задание на расчёт",
                message=message,
                code=ASSIGNED,
                zones=own,
                state=seen,
                more=more,
            )
        )
    return ids


@transaction.atomic
def reconcile_zone_signals(
    requests: list[tuple[Deal, CalcTask]],
    *,
    actor_id: Optional[int] = None,
    gone: Optional[int] = None,
    newcomer: Optional[int] = None,
    named: Optional[dict[int, list[tuple[str, int]]]] = None,
    told: frozenset[tuple[str, int]] = frozenset(),
    resolution: bool = False,
    batch: bool = False,
    handed: frozenset[int] = frozenset(),
    receiver: Optional[int] = None,
    dropped: frozenset[tuple[str, int]] = frozenset(),
    only: Optional[frozenset[str]] = None,
    freed: Optional[dict[int, set[str]]] = None,
) -> list[int]:
    """The one place that decides who is told about a costing task. Called after every change that can alter it.

    For every zone of `zones_without_executor` afterwards exactly one holds: it is named in a live «Расчёту нужен
    исполнитель» row of whoever answers for the request now, or the person who can take it holds a live «Задание на
    расчёт». Recipients of a signal are `calc_task_audience`. A live row names no zone that has an executor, and no
    «Задание» lives at a person who can no longer take its zone.

    **Live**: a row is a notice while it is unread; a read one — while its reader can still act and the zone has not
    changed since the row was written (it still waits, and «one taker / several / none» is the same; one becoming
    several changes nothing for the one told). The row keeps that in `event_params["state"]`; a zone that changed is
    struck out of it for good. Nobody is rung again about an unchanged zone.

    The only exception to the invariant: the one who can is the actor and answers for the request himself — he is not
    told of his own action, the request is in his «Мои» and «Задачи».

    `named` — per deal, (zone, executor) just named: they get their «Задание» unless `told` or an unread row has it.
    `dropped` — (zone, person) a resolution removed; `only` — signal free zones among these alone (the request is past
    the calculation). One change sends a person `UNATTENDED_CAP` rows of each kind at most.
    `freed` — per deal, the zones this change took an executor from: they were not waiting all along, so a read row
    without `state` (sent before the marker) is no notice of them.
    `gone` — a person being disabled right now; `newcomer` — one who has just got a zone right or a Platform account;
    `batch` — the call covers every open request, so the cap and «Ещё заявок…» are counted over them (`handed`,
    `receiver` — the requests a hand-over moved, and to whom). Returns the ids of the rows sent.
    """
    with cached_holders():  # rights do not change while the signals are computed
        plans = [
            _plan(
                deal,
                task,
                actor_id=actor_id,
                gone=gone,
                newcomer=newcomer,
                named=(named or {}).get(deal.pk, []),
                told=told,
                dropped=dropped,
                only=only,
                freed=frozenset((freed or {}).get(deal.pk, ())),
            )
            for deal, task in requests
        ]
        said = _cap(plans, gone=gone, handed=handed, receiver=receiver)
        _cap_tasks(plans)
        sent: list[int] = []
        for plan in plans:
            ids = _apply(plan, said, gone=gone, batch=batch, resolution=resolution)
            stamp_calc_open(ids, plan.deal)
            sent += ids
        if batch:
            _drop_old_notes([plan.deal.pk for plan in plans], sent)
    return sent


def reconcile_request(deal: Deal, *, actor_id: Optional[int] = None) -> None:
    """The lead of the request changed."""
    from .calculation import OPEN_STAGES

    task = latest_task(deal.pk)
    if task is not None and deal.stage_id and deal.stage.code in OPEN_STAGES:
        reconcile_zone_signals([(deal, task)], actor_id=actor_id)


def reconcile_open_requests(*, changed: int, rights: frozenset[str], always: frozenset[int] = frozenset(), **kwargs):
    """A person was disabled or their rights changed. `changed` and `rights` — who, and what of `costing_standing` of
    theirs differs; `always` — deals to reconcile whatever the rights say. `kwargs` — of `reconcile_zone_signals`."""
    with cached_holders():
        requests = _concerned_requests(changed, rights, always)
        reconcile_zone_signals(requests, batch=True, **kwargs)


def _concerned_requests(changed: int, rights: frozenset[str], always: frozenset[int]) -> list[tuple[Deal, CalcTask]]:
    """The open requests the change can touch, by due date, in a fixed number of queries: the person's own (leads,
    executes, has a row), those with a waiting zone of a zone right that changed, and — for a right to run or appoint —
    those with a waiting zone and no lead who can be reached."""
    from notifications.models import Notification

    from .calculation import OPEN_STAGES, ZONE_PERMISSION
    from .deal_recipients import calc_reachable_ids
    from .zone_access import needed_zones_many

    deals = Deal.objects.filter(stage__code__in=OPEN_STAGES, calc_tasks__isnull=False).select_related(
        "stage", "company"
    )
    deals = {deal.pk: deal for deal in deals}
    latest = CalcTask.objects.filter(deal_id__in=deals).order_by("deal_id", "-decided_at", "-id").distinct("deal_id")
    tasks = sorted(latest, key=lambda task: (task.due, task.pk))  # as `latest_task`
    mine = set(
        Notification.objects.filter(
            user_id=changed, deal_id__in=deals, event_code__in=(ASSIGNED, EXECUTOR_MISSING)
        ).values_list("deal_id", flat=True)
    )
    from integration.models import CrmUserMapping

    crm_ids = CrmUserMapping.objects.filter(user_id=changed).values("crm_user_id")
    mine |= set(
        CalcTaskAssignee.objects.filter(
            Q(user_id=changed) | Q(user_id__isnull=True, crm_user_id__in=crm_ids), task__in=tasks
        ).values_list("task__deal_id", flat=True)
    )
    zones = {zone for zone, permission in ZONE_PERMISSION.items() if permission in rights}
    chain = bool(rights & {"deal.assign", "deal.manage"})
    taken = acting_assignees_many(tasks)
    needed = needed_zones_many(tasks)
    leads = {uid for deal in deals.values() for uid in (deal.assigned_to_id, deal.manager_id) if uid}
    reachable = set(calc_reachable_ids(leads))
    found = []
    for task in tasks:
        deal = deals[task.deal_id]
        lead = {deal.assigned_to_id, deal.manager_id}
        waiting = needed[task.pk] - {zone for _c, zone, _u in taken[task.pk]}
        if (
            deal.pk in always | mine
            or changed in lead
            or waiting & zones
            or (chain and waiting and not lead & reachable)
        ):
            found.append((deal, task))
    return found


def costing_standing(user_id: int) -> frozenset[str]:
    """What of this person decides who is told about costing tasks; compared before and after a change."""
    from .calculation import ZONE_PERMISSION
    from .deal_recipients import calc_reachable_ids
    from .zone_access import holder_ids

    if not calc_reachable_ids([user_id]):
        return frozenset()
    rights = (*ZONE_PERMISSION.values(), "deal.assign", "deal.manage")
    return frozenset({"employee", *(right for right in rights if user_id in holder_ids(right))})


def zones_executed_by(user_id: int, crm_user_id: int, rights: frozenset[str]) -> dict[int, set[str]]:
    """Per open request, the zones this person was executor of by the rights he has just lost."""
    from .calculation import OPEN_STAGES, ZONE_PERMISSION

    zones = [zone for zone, permission in ZONE_PERMISSION.items() if permission in rights]
    rows = CalcTaskAssignee.objects.filter(
        Q(user_id=user_id) | Q(crm_user_id=crm_user_id), zone__in=zones, task__deal__stage__code__in=OPEN_STAGES
    ).values_list("task__deal_id", "task_id", "zone")
    found: dict[int, set[str]] = {}
    for deal_id, task_id, zone in rows:
        if task_id == latest_task(deal_id).pk:
            found.setdefault(deal_id, set()).add(zone)
    return found


def stamp_calc_open(notification_ids: Iterable[int], deal: Deal) -> None:
    """КОЛОКОЛ-3: записывает в строки задания, стоит ли сделка в «Расчёте» после резолюции (`calc_open`).
    Нет — расчёт ждёт человека при любой стадии сделки, и уход сделки со стадии строку не снимает."""
    from notifications.models import Notification

    deal.refresh_from_db(fields=["stage"])
    opened = bool(deal.stage_id) and deal.stage.code == DealStageCode.CALCULATING
    for row in Notification.objects.filter(pk__in=list(notification_ids)):
        row.event_params = {**(row.event_params or {}), "calc_open": opened}
        row.save(update_fields=["event_params"])


def _move_to_calculation(deal: Deal, letter_number: str, reason: Optional[str] = None) -> None:
    """Сделка → «Расчёт». Уже там — ничего; ушла дальше (КП отправлено, договор, выиграна) — запись в журнал."""
    from .deals import transition_deal_stage

    current = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if current == DealStageCode.CALCULATING:
        return
    if current not in _BEFORE_CALCULATION:
        deal_log(
            deal,
            "Стадия не изменена резолюцией",
            f"Резолюция по {letter_number}: сделка на стадии {current}, в «Расчёт» не переводится",
            event_code="deal.calc_stage_kept",
            event_params={"letter_number": letter_number, "stage_code": current},
            level="WARNING",
        )
        return
    reason = reason or f"Резолюция {letter_number}"
    error = None
    if current in (DealStageCode.DRAFT, DealStageCode.KYC_PENDING):
        # FSM ведёт заявку в «Расчёт» через «Подбор» (как отправка КП из RFQ_OPEN): своего перехода в обход матрицы нет.
        _, error = transition_deal_stage(deal, DealStageCode.SOURCING, actor=None, reason=reason)
    if not error:
        _, error = transition_deal_stage(deal, DealStageCode.CALCULATING, actor=None, reason=reason)
    if error:
        deal_log(
            deal,
            "Стадия не изменена резолюцией",
            f"Резолюция по {letter_number}: переход в «Расчёт» не выполнен ({error})",
            event_code="deal.calc_stage_kept",
            event_params={"letter_number": letter_number, "stage_code": current, "error": error},
            level="WARNING",
        )


@transaction.atomic
def apply_resolution(
    deal: Deal,
    *,
    eds_letter_id: UUID,
    letter_number: str,
    letter_subject: str,
    text: str,
    due: date,
    min_margin_pct: Optional[Decimal],
    decided_by_crm_user_id: Optional[int],
    decided_by_name: str,
    decided_at: datetime,
    assignees: list[Assignment],
    event_id: Optional[UUID] = None,
) -> ResolutionOutcome:
    """Задание расчёта по резолюции EDS и сделка в «Расчёт» (идемпотентно по письму и id события)."""
    deal = Deal.objects.select_for_update(of=("self",)).select_related("stage").get(pk=deal.pk)
    task = CalcTask.objects.select_for_update().filter(eds_letter_id=eds_letter_id).first()
    if task is not None and event_id is not None and task.eds_event_id == event_id:
        return ResolutionOutcome(task=task, created=False, changed=False)
    if task is not None and task.decided_at > decided_at:
        # События не по порядку: более старая резолюция пришла после новой — не откатываем задание.
        deal_log(
            deal,
            "Устаревшая резолюция не применена",
            f"Резолюция {letter_number} от {decided_at.isoformat()} старше действующей ({task.decided_at.isoformat()})",
            event_code="deal.calc_resolution_stale",
            event_params={"letter_number": letter_number, "decided_at": decided_at.isoformat()},
            level="WARNING",
        )
        return ResolutionOutcome(task=task, created=False, changed=False)

    freed = {zone for _c, zone, _u in visa_assignees(latest_task(deal.pk), persist=False, acting_only=True)}
    fields = {
        "deal": deal,
        "letter_number": letter_number,
        "letter_subject": letter_subject[:300],
        "resolution_text": text,
        "due": due,
        "min_margin_pct": min_margin_pct,
        "decided_by_crm_user_id": decided_by_crm_user_id,
        "decided_by_name": decided_by_name[:255],
        "decided_at": decided_at,
        "eds_event_id": event_id,
    }
    created = task is None
    if created:
        task = CalcTask.objects.create(eds_letter_id=eds_letter_id, **fields)
    else:
        for name, value in fields.items():
            setattr(task, name, value)
        task.save()

    named = {(a.crm_user_id, a.zone) for a in assignees}
    users = _users_by_crm_id({crm_user_id for crm_user_id, _ in named})
    # RESP-CALC: названный в резолюции без права зоны исполнителем не становится — зона свободна, её ведут держатели права
    # (как при «резолюция не нужна»). Сотрудник, которого в ERP ещё нет, остаётся назначенным: его привяжет вход в ERP.
    wanted = {
        (crm_user_id, zone)
        for crm_user_id, zone in named
        if crm_user_id not in users or zone not in _VISA_ZONES or holds_zone(users[crm_user_id], zone)
    }
    free_zones = sorted(
        zone for zone in {z for _c, z in named} & set(_VISA_ZONES) if zone not in {z for _c, z in wanted}
    )
    existing = {(a.crm_user_id, a.zone): a for a in task.assignees.all()}
    dropped = frozenset((a.zone, a.user_id) for key, a in existing.items() if key not in wanted and a.user_id)
    task.assignees.exclude(pk__in=[a.pk for key, a in existing.items() if key in wanted]).delete()
    told_before = frozenset((a.zone, a.user_id) for key, a in existing.items() if key in wanted and a.user_id)
    unknown: list[int] = []
    for crm_user_id, zone in sorted(wanted):
        user_id = users.get(crm_user_id)
        row = existing.get((crm_user_id, zone))
        if row is None:
            CalcTaskAssignee.objects.create(task=task, crm_user_id=crm_user_id, zone=zone, user_id=user_id)
        elif row.user_id != user_id:
            row.user_id = user_id
            row.save(update_fields=["user"])
        if user_id is None and crm_user_id not in unknown:
            unknown.append(crm_user_id)
    director = (
        _users_by_crm_id({decided_by_crm_user_id}).get(decided_by_crm_user_id) if decided_by_crm_user_id else None
    )
    deal_log(
        deal,
        "Резолюция директора: задание на расчёт" if created else "Резолюция директора обновлена",
        f"{letter_number}: {text}".strip()[:2000],
        event_code="deal.calc_task_created" if created else "deal.calc_task_updated",
        event_params={
            "letter_number": letter_number,
            "due": due.isoformat(),
            "min_margin_pct": None if min_margin_pct is None else str(min_margin_pct),
            "assignees": [{"crm_user_id": c, "zone": z} for c, z in sorted(wanted)],
            "free_zones": free_zones,
        },
    )
    for crm_user_id in unknown:
        deal_log(
            deal,
            "Исполнитель резолюции не найден в ERP",
            f"Сотрудник CRM #{crm_user_id} из резолюции {letter_number} не заведён в ERP: задание без пользователя, "
            "назначьте исполнителя после входа сотрудника в ERP",
            event_code="deal.calc_assignee_unknown",
            event_params={"letter_number": letter_number, "crm_user_id": crm_user_id},
            level="WARNING",
        )
    announced = [(zone, users[crm_user_id]) for crm_user_id, zone in wanted if crm_user_id in users]
    calculating = deal.stage_id is None or deal.stage.code in {*_BEFORE_CALCULATION, DealStageCode.CALCULATING}
    sent = reconcile_zone_signals(
        [(deal, task)],
        actor_id=director,
        named={deal.pk: announced},
        told=told_before,
        resolution=True,
        dropped=dropped,
        freed={deal.pk: freed},
        # past the calculation, or lost: nothing new about zones the resolution does not speak of
        only=None if calculating else frozenset(zone for _c, zone in named),
    )
    _move_to_calculation(deal, letter_number)
    stamp_calc_open(sent, deal)  # again: by the stage the request is in after the move
    return ResolutionOutcome(task=task, created=created, changed=True, unknown_crm_user_ids=unknown)


@transaction.atomic
def apply_without_resolution(
    deal: Deal, *, crm_user_id: int, due: date, file_pending: bool = False, actor_id: Optional[int] = None
) -> CalcTask:
    """РЕЗ-1: настройка компании «резолюция не нужна» — задание расчёта ответственному без письма директору.

    Одно такое задание на сделку (повтор возвращает его); ответственный — исполнитель тех зон виз, право которых он держит по роли.
    `actor_id` — пользователь ERP, чьё действие завело задание: о своём действии ему не сообщают (CALC-SIGNAL-1).
    """
    deal = Deal.objects.select_for_update(of=("self",)).select_related("stage").get(pk=deal.pk)
    existing = CalcTask.objects.filter(deal=deal, eds_letter_id__isnull=True).first()
    if existing is not None:
        return existing
    number = deal.number or f"D-{deal.pk}"
    task = CalcTask.objects.create(
        deal=deal,
        eds_letter_id=None,
        letter_number="",  # письма нет: номер заявки в `deal`, а не в номере письма (РЕЗ-1)
        letter_subject=(deal.title or "")[:300],
        resolution_text="",
        due=due,
        decided_at=timezone.now(),
        request_file_pending=file_pending,
    )
    # Ответственный — сотрудник CRM с действующим пользователем ERP (`responsible_crm_user_id`). RESP-CALC: зону ему
    # назначаем, только если он может в ней действовать; иначе зона свободна — её ведёт любой держатель права зоны.
    user_id = _users_by_crm_id({crm_user_id})[crm_user_id]
    free_zones: list[str] = []
    for zone in _VISA_ZONES:
        if holds_zone(user_id, zone):
            CalcTaskAssignee.objects.create(task=task, crm_user_id=crm_user_id, zone=zone, user_id=user_id)
        else:
            free_zones.append(zone)
    own = [(zone, user_id) for zone in _VISA_ZONES if zone not in free_zones]
    deal_log(
        deal,
        "Расчёт без резолюции: задание ответственному",
        f"{number}: по настройке компании резолюция не нужна, расчёт до {text_date(due)}",
        event_code="deal.calc_task_direct",
        event_params={"due": due.isoformat(), "crm_user_id": crm_user_id, "free_zones": free_zones},
    )
    sent = reconcile_zone_signals([(deal, task)], actor_id=actor_id, named={deal.pk: own})
    _move_to_calculation(deal, number, reason=f"Расчёт без резолюции {number}")
    stamp_calc_open(sent, deal)
    return task


@transaction.atomic
def apply_letter_rejection(deal: Deal, *, letter_number: str, reason: str) -> bool:
    """Сделка в `CLOSED_LOST` с причиной отказа директора. False — ничего не изменилось (уже проиграна или нельзя)."""
    from .deals import transition_deal_stage

    deal = Deal.objects.select_for_update(of=("self",)).select_related("stage").get(pk=deal.pk)
    current = deal.stage.code if deal.stage_id else DealStageCode.DRAFT
    if current == DealStageCode.CLOSED_LOST:
        return False
    if current not in _REJECTABLE:
        deal_log(
            deal,
            "Отказ по письму не применён",
            f"Письмо {letter_number} отклонено директором, но сделка на стадии {current} (КП уже у клиента или сделка "
            "закрыта) — сделка не закрывается",
            event_code="deal.letter_rejection_kept",
            event_params={"letter_number": letter_number, "stage_code": current, "reason": reason},
            level="WARNING",
        )
        return False
    _, error = transition_deal_stage(
        deal,
        DealStageCode.CLOSED_LOST,
        actor=None,
        reason=f"Отказ по {letter_number}: {reason}"[:2000],
        lost_reason=reason,
    )
    if error:
        deal_log(
            deal,
            "Отказ по письму не применён",
            f"Письмо {letter_number} отклонено директором, но сделка на стадии {current} не закрывается ({error})",
            event_code="deal.letter_rejection_kept",
            event_params={"letter_number": letter_number, "stage_code": current, "error": error, "reason": reason},
            level="WARNING",
        )
        return False
    deal_log(
        deal,
        "Письмо отклонено директором",
        f"{letter_number}: {reason}",
        event_code="deal.lost_by_letter_rejection",
        event_params={"letter_number": letter_number, "reason": reason},
    )
    return True
