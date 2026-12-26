"""STAFF-SIGNAL-1: which staff members hear about a deal event. One rule, one place (program RESPONSIBLE).

A signal about a deal goes to the person who leads it and to whoever has to make the next move; never to every employee
(owner decision 2026-12-23). The lead is `assigned_to` (else the legacy `manager`) while that person can act (RESP-3).
A deal without such a lead goes to those who appoint one (`deal.assign`), then to those who run requests (`deal.manage`),
then to an owner holding `deal.assign` through a role of their own set, so the signal is never lost. Service accounts are
never recipients; superusers are not added for being superusers, only when the deal or the document is personally theirs.
"""

import logging
from dataclasses import dataclass
from functools import cached_property
from typing import Callable, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)


def permission_holder_user_ids(permission: str) -> List[int]:
    """Сотрудники Платформы (`zone_access.platform_employees`) с правом `permission` в ролях (СОТР-1): кому адресовано
    действие, а не «всем продавцам». Суперпользователи не берутся: у администратора есть все права, но задача — не его.
    """
    from .zone_access import cached

    return list(cached(("role", permission), lambda: _role_holder_ids(permission)))


def _role_holder_ids(permission: str) -> List[int]:
    from accounts.models import CompanyMember
    from core.tenant import own_company_id

    from .zone_access import platform_employees

    company_id = own_company_id()
    if not company_id:
        return []
    members = CompanyMember.objects.filter(
        company_id=company_id,
        is_active=True,
        user__in=platform_employees(company_id),  # RESP-2: not a service, disabled or ERP-only account
        user__is_superuser=False,
    ).prefetch_related("company_roles")
    return [m.user_id for m in members if any(permission in (role.permissions or []) for role in m.company_roles.all())]


def acting_user_ids(user_ids: Iterable[Optional[int]]) -> List[int]:
    """Those of `user_ids` who can still be told: active, not a service account, a member of the own company (RESP-3) and
    a Platform employee (RESP-2): an account that cannot sign in would be the only one told."""
    from accounts.models import CustomUser

    from .assignment import leader_can_act

    wanted = [uid for uid in dict.fromkeys(user_ids) if uid]
    users = CustomUser.objects.in_bulk(wanted)
    return [uid for uid in wanted if leader_can_act(users.get(uid))]


def responsible_seller_ids(deal) -> List[int]:
    """Ответственный сделки — взявший её из очереди (`assigned_to`), иначе прежний `manager`; только пока он может
    действовать."""
    return acting_user_ids([deal.assigned_to_id, deal.manager_id])[:1]


def other_client_manager_id(deal, actor_id: Optional[int]) -> Optional[int]:
    """RESP-3: the client's manager who does not lead this request and did not cause it — else nobody.

    A manager who cannot act (service or disabled record) counts as none: the client is free (the «free object» rule),
    and the request's own signal already covers whoever leads it or appoints a lead.
    """
    from portal.services.client_manager import client_responsible  # local: portal pulls integration

    from .assignment import leader_can_act

    if deal.company_id is None:
        return None
    manager = client_responsible(deal.company)
    if not leader_can_act(manager) or manager.pk == actor_id or manager.pk in responsible_seller_ids(deal):
        return None
    return manager.pk


def screens_instead_of_costing(deal, user_ids: Iterable[int]) -> dict[int, str]:
    """RESP-3: a signal about a request carries a link its recipient can open. Person -> the screen that replaces the
    request's costing screen, only for those who have no costing (`quote.build`): an appointer goes to «Входящие» (the
    Platform grants `deal.assign` only next to it), anybody else — the lead, the client's manager — to the client card.
    Everybody else keeps the usual link. Every request signal asks here."""
    from integration.models import CrmClientMapping

    if deal.is_project:  # the usual link is the project card, not the costing screen
        return {}
    blind = set(user_ids) - set(permission_holder_user_ids("quote.build"))
    if not blind:
        return {}
    screens = {uid: "/eds/inbox" for uid in blind & set(permission_holder_user_ids("deal.assign"))}
    crm_id = CrmClientMapping.objects.filter(company_id=deal.company_id).values_list("crm_client_id", flat=True)
    client = crm_id.first()
    if client is not None:
        for uid in blind - set(screens):
            screens[uid] = f"/crm/clients?client={client}&panel=open&tab=card"
    return screens


def calc_lead_ids(deal, *, gone: Optional[int] = None) -> List[int]:
    """The lead a costing signal can reach: as `responsible_seller_ids`, without the person being disabled right now."""
    return calc_reachable_ids(uid for uid in (deal.assigned_to_id, deal.manager_id) if uid != gone)[:1]


def calc_reachable_ids(user_ids: Iterable[Optional[int]]) -> List[int]:
    """Those of `user_ids` a costing signal can reach: can act and is a Platform employee (`acting_user_ids`)."""
    return acting_user_ids(user_ids)


def executor_row_holders(deal, waiting: list[str], lead: Optional[int], *, gone: Optional[int] = None) -> set[int]:
    """Whose «нужен исполнитель» row still counts: the lead, whoever appoints one, else whoever the chain of
    `executor_askers` ends on."""
    from .zone_access import holder_ids

    found = {*permission_holder_user_ids("deal.assign"), *holder_ids("deal.assign")}
    if lead is None:
        found |= set(permission_holder_user_ids("deal.manage"))
    found = set(_platform(sorted(found)))
    if waiting:
        found |= set(executor_askers(deal, waiting, [lead] if lead else [], None, gone=gone))
    return found - {gone}


def _platform(user_ids: Iterable[int]) -> List[int]:
    """Those of `user_ids` who are Platform employees (`zone_access.provisioned_ids`), order kept."""
    from .zone_access import provisioned_ids

    wanted = list(user_ids)
    provisioned = provisioned_ids(wanted)
    return [uid for uid in wanted if uid in provisioned]


def _appointer_ids(*excluded: Optional[int], keep: Callable[[Iterable[int]], List[int]] = list) -> List[int]:
    """Holders of `deal.assign` (an owner holding it through an own role set only when there is no other)."""
    from .zone_access import taker_ids

    def others(user_ids) -> List[int]:
        return keep(uid for uid in user_ids if uid not in excluded)

    return others(permission_holder_user_ids("deal.assign")) or others(sorted(taker_ids("deal.assign")))


def _unassigned_deal_user_ids(
    actor_id: Optional[int], gone: Optional[int] = None, *, keep: Callable[[Iterable[int]], List[int]] = list
) -> List[int]:
    """The fallback for a deal nobody leads: the people who appoint a lead, never the whole team.

    The one who caused the event is dropped at every step, so a chain ending on them moves on to the next one."""
    from .zone_access import taker_ids

    def others(user_ids) -> List[int]:
        return keep(uid for uid in user_ids if uid not in (actor_id, gone))

    return (
        others(permission_holder_user_ids("deal.assign"))
        or others(permission_holder_user_ids("deal.manage"))
        or others(sorted(taker_ids("deal.assign")))
    )


def doer_or_holders(user_id: Optional[int], permission: str) -> List[int]:
    """The person who did the step this event answers; gone or unknown — the holders of the right for that step."""
    return acting_user_ids([user_id]) or permission_holder_user_ids(permission)


def deal_event_recipients(
    deal, *next_step: str, event: str, people: Iterable[Optional[int]] = (), actor_id: Optional[int] = None
) -> List[int]:
    """Staff recipients of one deal event.

    `next_step` — rights whose holders make the next move; `people` — named doers (e.g. who issued the invoice);
    `actor_id` — who caused the event: nobody is told about their own action. Nobody to tell even with the actor
    counted — a warning in the log (`event` and the deal id only), never a silent drop; only the actor — silent.
    """
    people = list(people)

    def audience(without: Optional[int]) -> List[int]:
        found = responsible_seller_ids(deal) or _unassigned_deal_user_ids(without)
        found += acting_user_ids(people)
        for permission in next_step:
            found += permission_holder_user_ids(permission)
        return [uid for uid in dict.fromkeys(found) if uid != without]

    recipients = audience(actor_id)
    if not recipients and (actor_id is None or not audience(None)):
        logger.warning("deal event %s of deal %s has no staff recipient", event, deal.pk)
    return recipients


class ClaimClosers:
    """CLAIM-LATE-2: a work row goes only to a person who can do the action. Who has the claim of a deal as a task: a
    recipient of the claim event (`delivery.line_disputed`) who may close it — the «Разобрать» row of «Задачи» and the
    bell's «требует действия» both ask here. The lead without that right only hears about the claim.

    CLAIM-LATE-3: one object per answer about one person, so what does not depend on the deal is read once."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def _may_mark(self) -> bool:
        from sales.services.delivery_progress import may_mark

        return may_mark(self.user)

    @cached_property
    def _holders(self) -> set[int]:
        return set(permission_holder_user_ids("fulfillment.manage"))

    @cached_property
    def _without_lead(self) -> set[int]:
        return set(_unassigned_deal_user_ids(None))

    def __call__(self, deal) -> bool:
        if not self._may_mark:
            return False
        if self.user.pk in self._holders:
            return True  # a holder of the right is a recipient of every claim
        # an administrator outside the holders: only a deal that is theirs or one that may have no lead can reach them
        if self.user.pk not in {deal.assigned_to_id, deal.manager_id} and self.user.pk not in self._without_lead:
            return False
        return self.user.pk in deal_event_recipients(deal, "fulfillment.manage", event="delivery.line_disputed")


@dataclass(frozen=True)
class CalcAudience:
    """Who hears about a costing task (CALC-SIGNAL-1)."""

    doers: dict[int, list[str]]  # person -> the zones that are theirs to cost
    unnamed: list[str]  # free zones with no single person: nobody or several hold the right
    lead: List[int]  # who is asked to find an executor for `unnamed`; their own zones are in `doers`


def calc_task_audience(
    deal, zones: Iterable[str], named: Iterable[Tuple[str, int]], *, actor_id: Optional[int], gone: Optional[int] = None
) -> CalcAudience:
    """Recipients of the costing task signals, never every holder of a zone right.

    `zones` — the zones of the task; `named` — (zone, person) of the named executors who can act. A named zone goes to
    its executor; a free zone to the only holder of its right, or to the only one left once the actor and the lead are
    not counted; otherwise nobody in that zone is told and the lead is asked for an executor instead. `actor_id` caused
    the signal and gets no «Задание на расчёт», even for a zone of their own; a free zone only they can take goes to
    whoever answers for the request, unless that is they. The lead keeps their own task next to the request for an
    executor.
    """
    from .calculation import ZONE_PERMISSION
    from .zone_access import taker_ids

    named = list(named)
    responsible = calc_lead_ids(deal, gone=gone)
    doers: dict[int, list[str]] = {}
    unnamed: list[str] = []
    for zone in sorted(set(zones)):
        people = [user_id for named_zone, user_id in named if named_zone == zone]
        if not people and zone in ZONE_PERMISSION:
            holders = taker_ids(ZONE_PERMISSION[zone]) - {gone}
            others = holders - {actor_id, *responsible}
            if holders == {actor_id}:
                # not told of his own action: the zone goes to whoever answers, unless that is he himself
                if executor_askers(deal, [zone], responsible, None, gone=gone) != [actor_id]:
                    unnamed.append(zone)
            elif len(holders) == 1:
                people = list(holders)
            elif len(others) == 1:
                people = list(others)
            else:
                unnamed.append(zone)
        for user_id in people:
            if user_id != actor_id:  # never told about their own action: the work list shows it to them
                doers.setdefault(user_id, []).append(zone)
    lead = executor_askers(deal, unnamed, responsible, actor_id, gone=gone) if unnamed else []
    return CalcAudience(doers=doers, unnamed=unnamed, lead=lead)


def executor_askers(
    deal, unnamed: list[str], responsible: List[int], actor_id: Optional[int], *, gone: Optional[int] = None
) -> List[int]:
    """Who is asked to find an executor. With a lead: the lead, else those who appoint one, else the lead even as the
    actor (their next step, not news of their own action) — one broader right (`deal.manage`) is never asked past a
    living lead. Without a lead: those who appoint one, then those who run requests, then whoever is left.
    `gone` is a person being disabled right now: still active in the database, never a recipient. Only Platform
    employees are asked; a link of the chain without one is passed over."""
    from .calculation import ZONE_PERMISSION
    from .zone_access import assigners, taker_ids

    if responsible:
        others = [uid for uid in responsible if uid != actor_id]
        return others or _appointer_ids(actor_id, gone, keep=_platform) or responsible
    found = (
        _unassigned_deal_user_ids(actor_id, gone, keep=_platform)
        or _unassigned_deal_user_ids(None, gone, keep=_platform)
        or _platform(acting_user_ids([actor_id]))
        or [user.pk for user in assigners() if user.pk != gone]
        or sorted({uid for zone in unnamed for uid in taker_ids(ZONE_PERMISSION[zone]) if uid != gone})
    )
    if not found:  # no lead, nobody who appoints one or holds the zones: there is no person to write to
        logger.error("costing task of deal %s: nobody to tell about a zone without an executor", deal.pk)
    return found


def invoice_issuer_id(invoice) -> Optional[int]:
    """Who issued this invoice (the journal entry of «Выставить»); no such entry — who created it."""
    from ..models import ActivityLog

    issued = (
        ActivityLog.objects.filter(
            deal_id=invoice.deal_id, event_code="invoice.issued", event_params__number=invoice.number
        )
        .exclude(user=None)
        .order_by("-pk")
        .values_list("user_id", flat=True)
        .first()
    )
    return issued or invoice.created_by_id


def payment_recipients(payment) -> List[int]:
    """Money arrived: the lead of the deal and whoever issued this invoice."""
    invoice = payment.invoice
    return deal_event_recipients(
        invoice.deal,
        event="payment.recorded",
        people=doer_or_holders(invoice_issuer_id(invoice), "finance.invoice"),
        actor_id=payment.recorded_by_id,
    )
