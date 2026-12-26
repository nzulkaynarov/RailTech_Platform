"""Deal ownership / work-queue of the back office (ADR-0006 Move 2).

The seller of every deal is the own company (BUSINESS §3.3 — ERP is not a marketplace), so a deal
has ONE owner: `Deal.assigned_to` (+ `assigned_at`, the time-to-first-touch SLA anchor). NULL =
unclaimed, sitting in the team's shared queue; a staff member claims it, releases it back, or a
holder of `deal.assign` by role assigns it to a colleague. Each function returns the Deal (the viewset
serializes it).

Thin services (Rule 8); the viewset is a wrapper.
"""

from typing import Optional, Tuple

from django.db import transaction
from django.utils import timezone

from accounts.models import CustomUser
from notifications.text_format import request_ref

from ..models import Deal


def assign_creator_as_owner(deal: Deal, actor: CustomUser) -> None:
    """Wave E F1 — a deal a staff member opened for their own offline client (or a company-less
    calculator draft) is «taken in work» by its creator from the start, so `claim_deal` is a no-op
    success for them and a teammate can still `release`/`assign` it. No-op for non-staff (a
    buyer-initiated request lands unclaimed in the back-office queue) and for an already-owned deal.
    """
    from accounts.services import is_seller

    if deal.assigned_to_id or not is_seller(actor):
        return
    deal.assigned_to = actor
    deal.assigned_at = timezone.now()
    deal.save(update_fields=["assigned_to", "assigned_at"])


def leader_can_act(person: Optional[CustomUser]) -> bool:
    """Ведущий может действовать: учётная запись действует, не служебная, участник своей компании (RESP-3). Иначе его
    заявка свободна — взять её может любой, кто полноценно работает с заявками."""
    from accounts.services import is_seller

    if person is None or not person.is_active or getattr(person, "is_service", False):
        return False
    if getattr(person, "crm_user_mapping", None) is None:  # RESP-2: ERP-only, cannot sign in to the Platform
        return False
    return is_seller(person)


def _locked_deal(deal_id: int) -> Optional[Deal]:
    """The deal row under select_for_update — serialises concurrent claims/releases."""
    return Deal.objects.select_for_update().filter(pk=deal_id).first()


@transaction.atomic
def claim_deal(deal_id: int, actor: CustomUser) -> Tuple[Optional[Deal], Optional[str]]:
    """A staff member claims the заявка (pull from the shared queue). The row lock serialises
    concurrent claims so two teammates can't both win."""
    from accounts.services import is_seller

    if not is_seller(actor):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    deal = _locked_deal(deal_id)
    if deal is None:
        return None, "DEAL_NOT_FOUND"
    if deal.assigned_to_id and deal.assigned_to_id != actor.id and leader_can_act(deal.assigned_to):
        return None, "DEAL_ALREADY_CLAIMED"  # a teammate owns it — release first (a service/inactive owner is no owner)
    if deal.assigned_to_id == actor.id:
        return deal, None  # already owned by this member — no-op (keep the assigned_at SLA anchor)
    deal.assigned_to = actor
    deal.assigned_at = timezone.now()
    deal.save(update_fields=["assigned_to", "assigned_at"])
    from .calc_tasks import reconcile_request

    reconcile_request(deal)
    _log(
        deal_id,
        actor,
        "Заявка взята в работу",
        f"{actor.email} взял заявку #{deal_id}",
        company_id=deal.company_id,
        event_code="deal.claimed",
        event_params={"actor_email": actor.email, "deal_id": deal_id},
    )
    return deal, None


def _may_manage_queue(actor: CustomUser) -> bool:
    """A staff member holding `deal.assign` by role in the own company (RESP-3: no administrator bypass)."""
    from accounts.services import holds_by_role

    return holds_by_role(actor, "deal.assign")


@transaction.atomic
def release_deal(deal_id: int, actor: CustomUser) -> Tuple[Optional[Deal], Optional[str]]:
    """Return the deal to the shared queue — the current owner, or a holder of `deal.assign` by role (no administrator bypass, RESP-3)."""
    from accounts.services import is_seller

    if not is_seller(actor):
        return None, "DEAL_NOT_FOUND"
    deal = _locked_deal(deal_id)
    if deal is None:
        return None, "DEAL_NOT_FOUND"
    if deal.assigned_to_id is None:
        return deal, None  # already in the queue — no-op
    if deal.assigned_to_id != actor.id and not _may_manage_queue(actor):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    deal.assigned_to = None
    deal.assigned_at = None
    deal.save(update_fields=["assigned_to", "assigned_at"])
    from .calc_tasks import reconcile_request

    reconcile_request(deal, actor_id=actor.pk)
    _log(
        deal_id,
        actor,
        "Заявка возвращена в очередь",
        f"{actor.email} освободил заявку #{deal_id}",
        company_id=deal.company_id,
        event_code="deal.released",
        event_params={"actor_email": actor.email, "deal_id": deal_id},
    )
    return deal, None


@transaction.atomic
def assign_deal(deal_id: int, actor: CustomUser, assignee_id: int) -> Tuple[Optional[Deal], Optional[str]]:
    """A holder of `deal.assign` by role in the own company assigns the deal to a colleague — an active
    member of the own company; never to an outsider (a client account or a foreign company)."""

    assignee = CustomUser.objects.filter(pk=assignee_id).first()
    if assignee is None:
        return None, "ASSIGNEE_NOT_FOUND"
    if not _may_manage_queue(actor):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    deal = _locked_deal(deal_id)
    if deal is None:
        return None, "DEAL_NOT_FOUND"
    if not leader_can_act(assignee):  # RESP-2: a working Platform employee only
        return None, "ASSIGNEE_NOT_IN_OWN_COMPANY"
    deal.assigned_to = assignee
    deal.assigned_at = timezone.now()
    deal.save(update_fields=["assigned_to", "assigned_at"])
    _notify_assignee(deal, assignee)
    from .calc_tasks import reconcile_request

    reconcile_request(deal)
    _log(
        deal_id,
        actor,
        "Заявка назначена",
        f"{actor.email} назначил заявку #{deal_id} → {assignee.email}",
        company_id=deal.company_id,
        event_code="deal.assigned",
        event_params={"actor_email": actor.email, "deal_id": deal_id, "assignee_email": assignee.email},
    )
    return deal, None


def _notify_assignee(deal: Deal, assignee: CustomUser) -> None:
    from notifications.models import Notification, NotificationType
    from notifications.services import push_notification_ws

    from .deal_recipients import screens_instead_of_costing

    info = NotificationType.objects.filter(code="INFO").first()
    screens = screens_instead_of_costing(deal, [assignee.pk])  # RESP-3: a link the assignee can open
    notif = Notification.objects.create(
        user=assignee,
        type=info,
        title="Вам назначена заявка",
        message=f"Заявка {request_ref(deal)} назначена вам — нужен КП",
        link=screens.get(assignee.pk, f"/crm/deals/{deal.pk}"),
        deal=deal,
        event_code="deal.assigned",
        event_params={"deal_id": deal.pk},
    )
    # Defer the WS push until the surrounding transaction commits (codebase on_commit convention) —
    # never announce a notification id that a rollback would delete.
    transaction.on_commit(lambda: push_notification_ws(notif))
    # W1 (spec-inbound-rfq): the addressed assignment also lands by EMAIL — the assignee may be
    # offline, and «вам назначена заявка» is exactly the message that must not wait for a login.
    from notifications.signals import notify_new_rfq_by_email

    notify_new_rfq_by_email(deal, [assignee.pk], assigned=True, screens=screens)


def _log(
    deal_id: int,
    actor: CustomUser,
    action: str,
    detail: str,
    company_id: Optional[int] = None,
    event_code: str = "",
    event_params: Optional[dict] = None,
) -> None:
    from ..models import ActivityLog

    ActivityLog.objects.create(
        action=action,
        detail=detail,
        event_code=event_code,
        event_params=event_params or {},
        user=actor,
        level="INFO",
        entity_type="deal",
        entity_id=deal_id,
        deal_id=deal_id,
        company_id=company_id,
    )
