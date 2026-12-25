"""SIGN-NEXT-1: «Ваш менеджер» — one rule for every place of the Cabinet, so the client never sees two people.

The responsible manager of the client, in this order: the owner of the client in CRM (the owner's decision of
2026-11-21 (4)); for a supplier partner, the responsible of the partner relationship; without either, who leads the
company's latest project. Service and disabled accounts are never shown.
"""

from __future__ import annotations

from typing import Optional

from integration.models import CrmClientMapping
from integration.services.client_requests import manager_for
from parties.models import CompanyRelationship, RelationshipRole
from sales.models import Deal


def _card(user) -> Optional[dict]:
    """A colleague as the client sees them: name and work phone (`None` without one)."""
    if user is None or not user.is_active or user.is_service:
        return None
    name = (user.get_full_name() or user.email or "").strip()
    if not name:
        return None
    return {"name": name, "phone": (user.phone or "").strip() or None}


def client_manager_card(company) -> Optional[dict]:
    if company is None:
        return None
    owner = CrmClientMapping.objects.filter(company=company).values_list("owner_crm_user_id", flat=True).first()
    card = _card(manager_for(owner))
    if card:
        return card
    relation = (
        CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER)
        .select_related("responsible")
        .first()
    )
    if relation is not None:
        card = _card(relation.responsible)
        if card:
            return card
    for deal in (
        Deal.objects.filter(company=company).select_related("manager", "assigned_to").order_by("-created_at", "-id")
    ):
        card = _card(deal.assigned_to) or _card(deal.manager)
        if card:
            return card
    return None
