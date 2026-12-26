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
from django.db.models import Max, Q
from django.utils import timezone

from notifications.text_format import request_ref, text_date

from ..constants import DealStageCode
from ..models import ActivityLog, CalcTask, CalcTaskAssignee
from ..models import CalcZone as Zone
from ..models import Deal
from .zone_access import assigners, holders_of, holds_zone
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


def _executor_text(deal: Deal, task: CalcTask, zones: list[str], *, gone: Optional[int] = None, first: str = "") -> str:
    """What matters comes first and the whole fits `BELL_TEXT`: the request and the client, the zones with nobody, the
    names. The second name is dropped before the client is shortened, then the names give way to «в заявке»; the
    deadline is added only when there is room."""
    head = f"{first}{request_ref(deal)}"
    lack = f": нет исполнителя: {', '.join(_ZONE_WORDS[zone] for zone in zones)}. "
    takers = _takers(zones, gone, 2)
    if len(head + lack + takers) > BELL_TEXT:
        takers = _takers(zones, gone, 1)
    if len(head + lack + takers) > BELL_TEXT:  # the screen the row leads to names everybody
        takers = "Кто может взять — в заявке." if _any_holder(zones, gone) else "Права нет — кто выдаст, в заявке."
    room = BELL_TEXT - len(head + lack + takers) - 2
    client = deal.company.name if deal.company_id else ""
    if client and room >= min(len(client), 8):
        head = f"{head}, {client if len(client) <= room else client[: room - 1].rstrip() + '…'}"
    text = head + lack + takers
    if len(text) > BELL_TEXT:  # a very long request number or prefix: cut between words, never inside one
        text = text[:BELL_TEXT].rsplit(" ", 1)[0].rstrip(" ,.:—") + "…"
    due = f" Срок {text_date(task.due)}."
    return text + due if len(text + due) <= BELL_TEXT else text


def _signal(
    deal: Deal,
    task: CalcTask,
    zones: Iterable[str],
    named: Iterable[tuple[str, int]],
    *,
    actor_id: Optional[int],
    resolution: bool,
    already_told: frozenset[tuple[str, int]] = frozenset(),
    gone: Optional[int] = None,
    notes: Optional[dict[int, Optional[str]]] = None,
) -> list[int]:
    """The one sender of the costing task bell, recipients by `calc_task_audience`. A person may get two rows: their
    own task and the request for an executor of another zone.
    A request for an executor replaces the unread one, so it is built over every zone of the request that waits
    (`zones_without_executor`), from one computation (`_other_waiting`): afterwards each is named in the new row or its
    only holder has an unread «Задание на расчёт», sent here if the old row was what told about the zone.
    `already_told` — (zone, person) named before this call: an updated resolution does not repeat their row.
    `gone` — a person being disabled right now; `notes` — the cap of `_tell_free`: per recipient of the request for an
    executor the words in front of the row (see `_ask_for_executor`), `None` — no row for them."""
    from .deal_recipients import calc_lead_ids, calc_task_audience

    zones = set(zones)
    audience = calc_task_audience(deal, zones, named, actor_id=actor_id, gone=gone)
    doers = {user_id: list(own) for user_id, own in audience.doers.items()}
    said = {uid: (notes or {}).get(uid, "") for uid in audience.lead}
    said = {uid: first for uid, first in said.items() if first is not None}
    row_zones: list[str] = []
    if said:
        in_row, sole = _other_waiting(deal, task, zones, actor_id=actor_id, gone=gone)
        row_zones = sorted(set(audience.unnamed) | in_row)
        for zone, user_id in sole:
            doers.setdefault(user_id, []).append(zone)
    ids: list[int] = []
    if said:
        _close_executor_rows(deal)
        lead = next(iter(calc_lead_ids(deal, gone=gone)), None)
        ids += [
            _ask_for_executor(uid, deal, task, row_zones, lead=lead, gone=gone, first=first)
            for uid, first in said.items()
        ]
    for user_id, own in doers.items():
        if all((zone, user_id) in already_told for zone in own):
            continue
        message = f"{_subject(deal, task, resolution)}."
        ids.append(_notify(user_id, deal, task, title="Задание на расчёт", message=message, code=ASSIGNED, zones=own))
    return ids


def _other_waiting(
    deal: Deal, task: CalcTask, zones: set[str], *, actor_id: Optional[int], gone: Optional[int]
) -> tuple[set[str], list[tuple[str, int]]]:
    """The waiting zones a new «нужен исполнитель» has to account for beside those of its own signal: those the row
    names, and (zone, only holder) owed a «Задание на расчёт» instead. A zone with one holder is owed only when the row
    being replaced told about it, and not twice; a zone of the actor's own stays in the row."""
    from .zone_access import taker_ids

    waiting = zones_without_executor(deal, task) - zones
    if not waiting:
        return set(), []
    told = _named_in_executor_rows(deal)
    unread = _still_told(deal, task.letter_number)
    in_row: set[str] = set()
    sole: list[tuple[str, int]] = []
    for zone in sorted(waiting):
        holders = taker_ids(zone_permission(zone)) - {gone}
        if len(holders) != 1:
            in_row.add(zone)
            continue
        (user_id,) = holders
        if (zone, user_id) in unread or zone not in told:
            continue
        if user_id == actor_id:
            in_row.add(zone)
        else:
            sole.append((zone, user_id))
    return in_row, sole


def _named_in_executor_rows(deal: Deal) -> set[str]:
    from notifications.models import Notification

    rows = Notification.objects.filter(deal=deal, event_code=EXECUTOR_MISSING, is_read=False)
    return {zone for row in rows for zone in (row.event_params or {}).get("zones") or []}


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
    gone: Optional[int] = None,
    first: str = "",
) -> int:
    """`first` — «Ещё заявок…» of a cut hand-over, kept in the row so that a later rewrite does not lose it."""
    return _notify(
        user_id,
        deal,
        task,
        title="Расчёту нужен исполнитель",
        message=_executor_text(deal, task, zones, gone=gone, first=first),
        code=EXECUTOR_MISSING,
        zones=zones,
        lead=lead,
        more=first,
    )


def _still_told(deal: Deal, letter_number: str) -> frozenset[tuple[str, int]]:
    """(zone, person) of the unread «Задание на расчёт» rows of this letter — also of the only holder of a free zone."""
    from notifications.models import Notification

    rows = Notification.objects.filter(
        deal=deal, event_code=ASSIGNED, is_read=False, event_params__letter_number=letter_number
    )
    return frozenset((zone, row.user_id) for row in rows for zone in (row.event_params or {}).get("zones") or [])


def _executor_rows_of(user_id: int, deals: list[Deal]) -> dict[int, str]:
    """Deals of `deals` the person holds an unread «нужен исполнитель» for, with its «Ещё заявок…»."""
    from notifications.models import Notification

    rows = Notification.objects.filter(user_id=user_id, deal__in=deals, event_code=EXECUTOR_MISSING, is_read=False)
    return {row.deal_id: (row.event_params or {}).get("more") or "" for row in rows}


def _close_executor_rows(deal: Deal) -> None:
    """A repeated «нужен исполнитель» replaces the unread one instead of standing next to it."""
    from notifications.models import Notification

    Notification.objects.filter(deal=deal, event_code=EXECUTOR_MISSING, is_read=False).update(is_read=True)


def tell_named(deal: Deal, task: CalcTask, zone: str, user_id: int, *, actor_id: int) -> None:
    """ZONE-EXEC-1: an executor was named by hand. The named person gets one row (none when he took the zone himself,
    none when an unread one for this zone is already there); the request for an executor of the zone is closed."""
    ids = _signal(
        deal,
        task,
        [zone],
        [(zone, user_id)],
        actor_id=actor_id,
        resolution=False,
        already_told=_still_told(deal, task.letter_number),
    )
    stamp_calc_open(ids, deal)
    _narrow_executor_rows(deal, task)


def _narrow_executor_rows(deal: Deal, task: CalcTask) -> None:
    """The unread «нужен исполнитель» rows keep only the zones still waiting; with none left they are read. The row is
    rewritten in place, so nobody is rung twice and «Ещё заявок…» in front of it stays."""
    from notifications.models import Notification

    for row in Notification.objects.filter(deal=deal, event_code=EXECUTOR_MISSING, is_read=False):
        zones = (row.event_params or {}).get("zones") or []
        left = open_executor_zones(deal, task, zones)
        if left == sorted(zones):
            continue
        if not left:
            row.is_read = True
            row.save(update_fields=["is_read"])
            continue
        row.message = _executor_text(deal, task, left, first=(row.event_params or {}).get("more") or "")
        row.event_params = {**row.event_params, "zones": left}
        row.save(update_fields=["message", "event_params"])


def open_executor_zones(deal: Deal, task: CalcTask, zones: Iterable[str]) -> list[str]:
    """Of `zones`, those still waiting for an executor: nobody named who can act, and the calculation needs the zone."""
    from .calculation import calc_quote
    from .zone_access import needed_zones

    taken = {zone for _c, zone, _u in visa_assignees(task, persist=False, acting_only=True)}
    quote = calc_quote(deal)
    still = set(zones) - taken
    return sorted(still if quote is None else still & needed_zones(quote))


#: One hand-over of a disabled person sends so many «нужен исполнитель» rows at most; the first of them says how many more
#: requests wait and where they are.
UNATTENDED_CAP = 3


@transaction.atomic
def tell_new_lead(deal: Deal, *, actor_id: Optional[int] = None, gone: Optional[int] = None) -> None:
    """The lead of the request changed: the previous «нужен исполнитель» row is closed and, while a zone still waits for
    an executor, the new lead gets it; with no lead left it goes by the chain of `executor_askers`. `gone` — a person
    being disabled right now."""
    from notifications.models import Notification

    from .calculation import OPEN_STAGES
    from .deal_recipients import calc_lead_ids, executor_askers

    if not deal.stage_id or deal.stage.code not in OPEN_STAGES:
        return
    task = latest_task(deal.pk)
    last = Notification.objects.filter(deal=deal, event_code=EXECUTOR_MISSING).order_by("-pk").first()
    if task is None or last is None:
        return
    lead = next(iter(calc_lead_ids(deal, gone=gone)), None)
    if (last.event_params or {}).get("lead") == lead:
        return
    _close_executor_rows(deal)
    zones = open_executor_zones(deal, task, (last.event_params or {}).get("zones") or [])
    if not zones:
        return
    recipients = [lead] if lead else executor_askers(deal, zones, [], actor_id, gone=gone)
    rows = [_ask_for_executor(uid, deal, task, zones, lead=lead, gone=gone) for uid in recipients]
    stamp_calc_open(rows, deal)


def _zones_waiting_many(tasks: list[CalcTask], *, gone: int) -> dict[int, list[str]]:
    """Per task, the zones somebody has to be found for: needed by the lines, nobody named who can act, and not already
    in the hands of the only person who can and was told. A fixed number of queries for any number of tasks. A zone the
    leaver held himself is not judged here: it is released, see `zones_without_executor`."""
    from notifications.models import Notification

    from .calculation import ZONE_PERMISSION
    from .zone_access import needed_zones_many, taker_ids

    taken = acting_assignees_many(tasks)
    needed = needed_zones_many(tasks)
    only = {}
    for zone, permission in ZONE_PERMISSION.items():
        holders = taker_ids(permission) - {gone}
        if len(holders) == 1:
            only[zone] = next(iter(holders))
    rows = Notification.objects.filter(
        deal_id__in=[t.deal_id for t in tasks], user_id__in=set(only.values()), event_code=ASSIGNED
    ).values_list("deal_id", "user_id", "event_params")
    told = {(deal_id, user_id, zone) for deal_id, user_id, params in rows for zone in (params or {}).get("zones") or []}
    return {
        task.pk: sorted(
            zone
            for zone in needed[task.pk] - {zone for _c, zone, uid in taken[task.pk] if uid != gone}
            if (task.deal_id, only.get(zone), zone) not in told
        )
        for task in tasks
    }


def zones_held_by(user_id: int) -> dict[int, set[str]]:
    """Deal -> the visa zones of its open calculation this person is an executor of and can act in. Taken before a
    change of the person or of their rights, to see afterwards which zones the change released."""
    from integration.models import CrmUserMapping

    from .calculation import OPEN_STAGES

    crm_ids = CrmUserMapping.objects.filter(user_id=user_id).values("crm_user_id")
    mine = CalcTaskAssignee.objects.filter(
        Q(user_id=user_id) | Q(user_id__isnull=True, crm_user_id__in=crm_ids),
        task__deal__stage__code__in=OPEN_STAGES,
    )
    tasks = _latest_tasks(mine.values("task__deal_id"))
    acting = acting_assignees_many(tasks)
    held = {task.deal_id: {zone for _c, zone, uid in acting[task.pk] if uid == user_id} for task in tasks}
    return {deal_id: zones for deal_id, zones in held.items() if zones}


def _latest_tasks(deal_ids) -> list[CalcTask]:
    latest = CalcTask.objects.filter(deal_id__in=deal_ids).values("deal_id").annotate(last=Max("id")).values("last")
    return list(CalcTask.objects.filter(pk__in=latest).order_by("due", "pk"))


def zones_without_executor(deal: Deal, task: CalcTask, zones: Iterable[str] = _VISA_ZONES) -> set[str]:
    """Of `zones`, those the calculation waits for an executor in: nobody named who can act, needed by the lines and not
    signed."""
    from .calc_zone_executor import signed_zones
    from .calculation import _billable, calc_quote

    free = set(open_executor_zones(deal, task, zones))
    quote = calc_quote(deal) if free else None
    return free - signed_zones(_billable(quote)) if quote is not None else free


def _tell_free(
    waiting: list[tuple[Deal, CalcTask, list[str]]],
    *,
    gone: Optional[int],
    handed: frozenset[int] = frozenset(),
    receiver: Optional[int] = None,
) -> None:
    """Zones that wait for an executor again, told the way a new request is (`calc_task_audience`): the only person who
    can gets «Задание на расчёт», otherwise the lead or whoever appoints one is asked. A «Задание» row that was closed is
    no notice — only an unread one is not repeated. A recipient gets `UNATTENDED_CAP` requests for an executor at most,
    each saying how many more of theirs wait and where; a request they already hold a row for is rewritten and not
    counted. `handed` — deals moved to `receiver` by this hand-over."""
    from .deal_recipients import calc_lead_ids, calc_task_audience

    asked: dict[int, list[Deal]] = {}  # recipient -> the requests they would be asked about, by due date
    for deal, task, zones in waiting:
        for uid in calc_task_audience(deal, zones, [], actor_id=None, gone=gone).lead:
            asked.setdefault(uid, []).append(deal)
    notes: dict[int, dict[int, Optional[str]]] = {}  # deal -> recipient -> words in front, None: over the cap
    for uid, deals in asked.items():
        rowed = _executor_rows_of(uid, deals)  # rewriting a row adds none: such a request keeps all its zones
        for pk, said in rowed.items():
            notes.setdefault(pk, {})[uid] = said
        cut = [deal for deal in deals if deal.pk not in rowed][UNATTENDED_CAP:]
        if not cut:
            continue
        where = set()
        for deal in cut:
            if not calc_lead_ids(deal, gone=gone):
                where.add("в «Без ответственного»")
            else:
                where.add("в переданных" if uid == receiver and deal.pk in handed else "в «Заявках»")
        more = f"Ещё заявок: {len(cut)} ({' и '.join(sorted(where))}). "
        for deal in deals:
            notes.setdefault(deal.pk, {})[uid] = None if deal in cut else more
    for deal, task, zones in waiting:
        rows = _signal(
            deal,
            task,
            zones,
            [],
            actor_id=None,
            resolution=False,
            already_told=_still_told(deal, task.letter_number),
            gone=gone,
            notes=notes.get(deal.pk),
        )
        stamp_calc_open(rows, deal)


@transaction.atomic
def tell_released(held: dict[int, set[str]], *, gone: Optional[int] = None) -> None:
    """`held` — `zones_held_by` before the change: whatever of it waits for an executor now is told once."""
    deals = {d.pk: d for d in Deal.objects.filter(pk__in=held).select_related("stage", "company")}
    waiting = []
    for task in _latest_tasks(deals):
        deal = deals[task.deal_id]
        zones = zones_without_executor(deal, task, held[deal.pk])
        if zones:
            waiting.append((deal, task, sorted(zones)))
    _tell_free(waiting, gone=gone)


@transaction.atomic
def ask_after_hand_over(
    deal_ids: list[int],
    *,
    gone: int,
    held: dict[int, set[str]],
    handed: frozenset[int] = frozenset(),
    receiver: Optional[int] = None,
) -> None:
    """The requests a disabled person leaves behind, moved to a successor or not, and the zones they were the executor of
    (`held`): for those still waiting for an executor the signal goes by `_tell_free`."""
    from .calculation import OPEN_STAGES

    deals = Deal.objects.filter(pk__in=[*deal_ids, *held], stage__code__in=OPEN_STAGES)
    deals = {d.pk: d for d in deals.select_related("stage", "company")}
    tasks = _latest_tasks(deals)
    if not tasks:
        return
    zones = _zones_waiting_many(tasks, gone=gone)
    waiting = []
    for task in tasks:
        deal = deals[task.deal_id]
        mine = held.get(deal.pk, set())
        # a released zone is judged by itself: an old «Задание» of the only person who can does not silence it
        free = set(zones[task.pk]) - mine if deal.pk in set(deal_ids) else set()
        free |= zones_without_executor(deal, task, mine) if mine else set()
        if free:
            waiting.append((deal, task, sorted(free)))
    _tell_free(waiting, gone=gone, handed=handed, receiver=receiver)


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
    held_before = {zone for _c, zone, _u in visa_assignees(latest_task(deal.pk), persist=False, acting_only=True)}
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
    if not created:
        told_before |= _still_told(deal, letter_number)
    director = (
        _users_by_crm_id({decided_by_crm_user_id}).get(decided_by_crm_user_id) if decided_by_crm_user_id else None
    )
    released: set[str] = set()
    if deal.stage_id is None or deal.stage.code in {*_BEFORE_CALCULATION, DealStageCode.CALCULATING}:
        released = zones_without_executor(deal, latest_task(deal.pk), held_before)
    notification_ids = _signal(
        deal,
        task,
        {zone for _c, zone in named} | released,
        [(zone, users[crm_user_id]) for crm_user_id, zone in wanted if crm_user_id in users],
        actor_id=director,
        resolution=True,
        already_told=told_before,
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
    _move_to_calculation(deal, letter_number)
    stamp_calc_open(notification_ids, deal)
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
    notification_ids = _signal(deal, task, _VISA_ZONES, own, actor_id=actor_id, resolution=False)
    deal_log(
        deal,
        "Расчёт без резолюции: задание ответственному",
        f"{number}: по настройке компании резолюция не нужна, расчёт до {text_date(due)}",
        event_code="deal.calc_task_direct",
        event_params={"due": due.isoformat(), "crm_user_id": crm_user_id, "free_zones": free_zones},
    )
    _move_to_calculation(deal, number, reason=f"Расчёт без резолюции {number}")
    stamp_calc_open(notification_ids, deal)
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
