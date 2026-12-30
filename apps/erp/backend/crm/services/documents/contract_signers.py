"""Who is printed at the signature lines of a supply contract (CONTRACT-SHEET-1).

Only recorded facts, never a guess: a side with no known person keeps an empty line for handwriting.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Signer:
    name: str = ""
    position: str = ""
    #: who accepted the edition in the Cabinet, when it is not the person printed at the line
    accepted_by: str = ""
    #: who put the company's signature, when it is not the person printed at the line and no stamp block names them
    signed_by: str = ""


NOBODY = Signer()


def _text(obj, field: str) -> str:
    return (getattr(obj, field, "") or "").strip()


def our_signer(contract, profile) -> Signer:
    """Our side: the signatory stamped on the contract (registry, paper original, official signature); before anyone has
    signed — the company's signatory of the document profile. A click signature (`manager_signer`) prints its own name
    under the line, so nothing is repeated here."""
    stamped = _text(contract, "signatory_name")
    if stamped:
        return Signer(stamped, _text(contract, "signatory_position"))
    if getattr(contract, "manager_signed_at", None) or getattr(contract, "signed_at", None):
        return NOBODY
    name = _text(profile, "signatory_name")
    return Signer(name, _text(profile, "signatory_position")) if name else NOBODY


def authorised_signer(deal) -> Signer:
    """The client's side: the contact with the right to act for the company (`Contact.can_act`) — the deal's contact when
    it has the right, or the only one who has it."""
    from parties.models import Company
    from parties.models.contacts import active_contact_q

    company = getattr(deal, "company", None)
    if not isinstance(company, Company) or company.pk is None:
        return NOBODY  # sample previews pass a stand-in without contacts
    able = company.contacts.filter(active_contact_q(), can_act=True)
    chosen = able.filter(pk=deal.contact_id).first() if getattr(deal, "contact_id", None) else None
    if chosen is None:
        only = list(able[:2])
        chosen = only[0] if len(only) == 1 else None
    return Signer(_text(chosen, "name"), _text(chosen, "position")) if chosen is not None else NOBODY


def accepted_by(contract) -> Signer:
    """Who accepted THIS edition in the Cabinet: an acceptance older than the last «Доработать» belongs to the previous
    edition. A click signature (`client_signer`) names its person in its own block."""
    if not getattr(contract, "client_signed_at", None) or getattr(contract, "client_signer", None) is not None:
        return NOBODY
    from ...models import ActivityLog
    from ..contract_flow import TRANSITIONS

    agreed = TRANSITIONS["client_agreed"].event_code
    entry = (
        ActivityLog.objects.filter(
            entity_type="contract",
            entity_id=contract.pk,
            event_code__in=[agreed, TRANSITIONS["revise"].event_code],
        )
        .select_related("contact")
        .order_by("-pk")
        .first()
    )
    contact = entry.contact if entry is not None and entry.event_code == agreed else None
    return Signer(_text(contact, "name"), _text(contact, "position")) if contact is not None else NOBODY
