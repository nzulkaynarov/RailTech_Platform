"""SIGN-NEXT-1: «Ваш менеджер» — one rule for every place of the Cabinet, so the client never sees two people.

The owner of the client in CRM (the owner's decision of 2026-11-21 (4)); without one, for a supplier partner, the
responsible of the partner relationship. A person who cannot act (`leader_can_act`: disabled, service, not a member of
the own company, not a Platform employee) is not shown, and nobody is substituted for them (DECISIONS 2026-12-14).
"""

from __future__ import annotations

from typing import Optional

from integration.models import CrmClientMapping
from integration.services.client_requests import manager_for
from parties.models import CompanyRelationship, RelationshipRole

from crm.services.assignment import leader_can_act
from crm.services.zone_access import provisioned_ids


def client_owner(company):
    """The ERP user who owns the client in CRM; `None` without a mapping."""
    owner_id = CrmClientMapping.objects.filter(company=company).values_list("owner_crm_user_id", flat=True).first()
    return manager_for(owner_id)


def shown_to_client(user) -> bool:
    """A colleague the client may see by name or write to: one who can act and is a Platform employee (RESP-2)."""
    return leader_can_act(user) and bool(provisioned_ids([user.pk]))


def _card(user) -> Optional[dict]:
    """A colleague as the client sees them: name and work phone (`None` without one), never an e-mail."""
    if not shown_to_client(user):
        return None
    name = (user.get_full_name() or "").strip()
    if not name:
        return None
    return {"name": name, "phone": (user.phone or "").strip() or None}


def client_manager_card(company) -> Optional[dict]:
    if company is None:
        return None
    owner = client_owner(company)
    if owner is not None:
        return _card(owner)
    relation = (
        CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER)
        .select_related("responsible")
        .first()
    )
    return _card(relation.responsible) if relation is not None else None
