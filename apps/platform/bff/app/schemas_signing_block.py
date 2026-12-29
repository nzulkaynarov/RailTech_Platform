"""SIGN-DEPUTY-2: a signature that stands because of a replacement, as the screens show it.

Its own module: the letter hint, the signing tasks, the project card and the ERP refusal share it.
The rule and its words are EDS's; here only ids and names, the screen speaks the user's language.
"""

import datetime as dt
from typing import Any

from pydantic import BaseModel


class SigningBlockPerson(BaseModel):
    id: int
    name: str


class SigningBlock(BaseModel):
    signer: SigningBlockPerson
    deputy: SigningBlockPerson
    #: last day of the replacement
    until: dt.date
    #: the deputy has an authority of his own, but the step is assigned to the absent signer
    deputy_authorized: bool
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
            deputy_authorized=raw["deputy_authorized"],
            grant_by=[block_person(p) for p in raw["grant_by"]],
        )
    except (KeyError, TypeError, ValueError):
        return None
