"""STAFF-SIGNAL-1: which staff members hear about a deal event. One rule, one place (program RESPONSIBLE).

A signal about a deal goes to the person who leads it and to whoever has to make the next move; never to every employee
(owner decision 2026-12-23). The lead is `assigned_to` (else the legacy `manager`) while that person can act (RESP-3).
A deal without such a lead goes to those who appoint one (`deal.assign`), then to those who run requests (`deal.manage`),
then to an owner holding `deal.assign` through a role of their own set, so the signal is never lost. Service accounts are
never recipients; superusers are not added for being superusers, only when the deal or the document is personally theirs.
"""

from typing import Iterable, List, Optional


def permission_holder_user_ids(permission: str) -> List[int]:
    """Активные сотрудники своей компании с правом `permission` в ролях (СОТР-1): кому адресовано действие, а не
    «всем продавцам». Суперпользователи не берутся: у администратора есть все права, но задача — не его."""
    from accounts.models import CompanyMember
    from core.tenant import own_company_id

    company_id = own_company_id()
    if not company_id:
        return []
    members = CompanyMember.objects.filter(
        company_id=company_id,
        is_active=True,
        user__is_active=True,
        user__is_superuser=False,
        user__is_service=False,  # RESP-2: служебная запись — не держатель права «для людей»
    ).prefetch_related("company_roles")
    return [m.user_id for m in members if any(permission in (role.permissions or []) for role in m.company_roles.all())]


def acting_user_ids(user_ids: Iterable[Optional[int]]) -> List[int]:
    """Those of `user_ids` who can still act: active, not a service account, a member of the own company (RESP-3)."""
    from accounts.models import CustomUser

    from .assignment import leader_can_act

    wanted = [uid for uid in dict.fromkeys(user_ids) if uid]
    users = CustomUser.objects.in_bulk(wanted)
    return [uid for uid in wanted if leader_can_act(users.get(uid))]


def responsible_seller_ids(deal) -> List[int]:
    """Ответственный сделки — взявший её из очереди (`assigned_to`), иначе прежний `manager`; только пока он может
    действовать."""
    return acting_user_ids([deal.assigned_to_id, deal.manager_id])[:1]


def _unassigned_deal_user_ids() -> List[int]:
    """The fallback for a deal nobody leads: the people who appoint a lead, never the whole team."""
    from .zone_access import holder_ids

    return (
        permission_holder_user_ids("deal.assign")
        or permission_holder_user_ids("deal.manage")
        or sorted(holder_ids("deal.assign"))
    )


def doer_or_holders(user_id: Optional[int], permission: str) -> List[int]:
    """The person who did the step this event answers; gone or unknown — the holders of the right for that step."""
    return acting_user_ids([user_id]) or permission_holder_user_ids(permission)


def deal_event_recipients(
    deal, *next_step: str, people: Iterable[Optional[int]] = (), actor_id: Optional[int] = None
) -> List[int]:
    """Staff recipients of one deal event.

    `next_step` — rights whose holders make the next move; `people` — named doers (e.g. who issued the invoice);
    `actor_id` — who caused the event: nobody is told about their own action.
    """
    recipients = responsible_seller_ids(deal) or _unassigned_deal_user_ids()
    recipients += acting_user_ids(people)
    for permission in next_step:
        recipients += permission_holder_user_ids(permission)
    return [uid for uid in dict.fromkeys(recipients) if uid != actor_id]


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
        people=doer_or_holders(invoice_issuer_id(invoice), "finance.invoice"),
        actor_id=payment.recorded_by_id,
    )
