"""SIGN-DEPUTY-2: a signature that stands because of a replacement, as the screens show it.

Its own module: the letter hint, the signing tasks, the project card and the ERP refusal share it.
The rule and its words are EDS's; here only ids and names, the screen speaks the user's language.
"""

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel

SigningBlockCause = Literal[
    "no_authority", "limit", "currency", "deputy_absent", "deputy_disabled", "assigned"
]


class SigningBlockPerson(BaseModel):
    id: int
    name: str


class SigningBlock(BaseModel):
    signer: SigningBlockPerson
    deputy: SigningBlockPerson
    #: last day of the replacement
    until: dt.date
    cause: SigningBlockCause
    #: the deputy is replaced too: only ending the signer's replacement helps
    deputy_away: bool = False
    #: who can give the deputy a signing authority
    grant_by: list[SigningBlockPerson]


def block_person(raw: Any) -> SigningBlockPerson:
    return SigningBlockPerson(id=raw["crm_user_id"], name=raw["full_name"])


def to_block(raw: Any) -> SigningBlock | None:
    """`SigningBlock` of EDS; `None` or an unexpected shape — no block."""
    if not isinstance(raw, dict):
        return None
    try:
        return SigningBlock(
            signer=block_person(raw["signer"]),
            deputy=block_person(raw["deputy"]),
            until=raw["until"],
            cause=raw["cause"],
            deputy_away=raw.get("deputy_away") is True,
            grant_by=[block_person(p) for p in raw["grant_by"]],
        )
    except (KeyError, TypeError, ValueError):
        return None


class SignatureBar(BaseModel):
    """SIGN-DEPUTY-3: the signer put a visa of this route for an absent one, so may not sign it."""

    signer: SigningBlockPerson
    visas_for: list[SigningBlockPerson]
    #: those of them who can put the visa themselves on a new round
    own_visa_by: list[SigningBlockPerson]
    #: the replaced holders who keep their own right included
    other_signers: list[SigningBlockPerson]
    #: holders without an account: they sign on paper
    off_system_signers: list[str] = []
    #: false for a signature recorded on paper: there is nothing to refuse
    refusable: bool = True
    #: false — no window to choose a signer on this route: nobody else is named
    choosable: bool = True
    #: the step sits with the signer's deputy, who can sign
    deputy_signs: SigningBlockPerson | None = None
    #: the signer is the barred deputy, and the holder they cover can take the step
    holder_signs: SigningBlockPerson | None = None
    #: whose replacement brought the task to the signer
    end_replacement_by: list[SigningBlockPerson]
    #: who can give a signing authority to another person
    grant_by: list[SigningBlockPerson]


def to_bar(raw: Any) -> SignatureBar | None:
    """`SignatureBar` of EDS; `None` or an unexpected shape — no bar (EDS still refuses)."""
    if not isinstance(raw, dict):
        return None
    try:
        return SignatureBar(
            signer=block_person(raw["signer"]),
            visas_for=[block_person(p) for p in raw["visas_for"]],
            own_visa_by=[block_person(p) for p in raw["own_visa_by"]],
            other_signers=[block_person(p) for p in raw["other_signers"]],
            off_system_signers=list(raw.get("off_system_signers") or []),
            refusable=raw.get("refusable") is not False,
            choosable=raw.get("choosable") is not False,
            deputy_signs=block_person(raw["deputy_signs"]) if raw.get("deputy_signs") else None,
            holder_signs=block_person(raw["holder_signs"]) if raw.get("holder_signs") else None,
            end_replacement_by=[block_person(p) for p in raw["end_replacement_by"]],
            grant_by=[block_person(p) for p in raw["grant_by"]],
        )
    except (KeyError, TypeError, ValueError):
        return None
