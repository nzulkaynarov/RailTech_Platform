"""Signature sets and the rule «which set for whom» (SIG-1, documents-standard section 9).

Two sets of lines instead of «full / short»:

* `company` - the face of the company: name, position, company, company phone, the common company
  mailbox, site, country;
* `direct` - a direct contact: name, position, company, the phone of the person (empty - the phone
  of the company), the e-mail of the person, site, country, the client cabinet.

What each set prints is a setting (which of the ten rows are on). Which set a letter gets is a rule
over the facts of the letter; the facts come from data (lead, request, deal, document, a known
counterparty), never from number prefixes. The footer (full or one line) is a separate axis: it
depends on the position of the letter in a thread, not on the set. A pure module.
"""

from dataclasses import dataclass
from typing import Final, Literal, get_args

SigSet = Literal["company", "direct"]
Row = Literal[
    "name",
    "position",
    "company",
    "company_phone",
    "company_email",
    "staff_phone",
    "staff_email",
    "site",
    "country",
    "cabinet",
]
#: The case of a letter: the key of the rule (the last one, `other`, can never be removed).
Case = Literal["lead_plain", "lead_active", "document", "inbound_known", "other"]

SETS: Final[tuple[SigSet, ...]] = get_args(SigSet)
ROWS: Final[tuple[Row, ...]] = get_args(Row)
CASES: Final[tuple[Case, ...]] = get_args(Case)

DEFAULT_ROWS: Final[dict[SigSet, tuple[Row, ...]]] = {
    "company": (
        "name",
        "position",
        "company",
        "company_phone",
        "company_email",
        "site",
        "country",
    ),
    "direct": (
        "name",
        "position",
        "company",
        "staff_phone",
        "staff_email",
        "site",
        "country",
        "cabinet",
    ),
}
DEFAULT_RULES: Final[dict[Case, SigSet]] = {
    "lead_plain": "company",  # a lead without a request or a deal
    "lead_active": "direct",  # a lead (client) with a request or a deal
    "document": "direct",  # a letter with a document of a client with a request or a deal
    "inbound_known": "direct",  # an answer to a letter of a counterparty from the base
    "other": "company",  # everything else
}


@dataclass(frozen=True, slots=True)
class LetterFacts:
    """What is known about a letter, from data."""

    is_lead: bool = False
    #: the lead has a request or a deal
    lead_has_deal: bool = False
    #: the letter carries a document (КП, invoice, contract...)
    is_document: bool = False
    #: an answer to a letter of a counterparty that the base knows (a client)
    inbound_known: bool = False


def case_of(facts: LetterFacts) -> Case:
    """The case of a letter: one function, by the facts."""
    if facts.is_document:
        return "document"
    if facts.inbound_known:
        return "inbound_known"
    if facts.is_lead:
        return "lead_active" if facts.lead_has_deal else "lead_plain"
    return "other"


def pick_set(
    facts: LetterFacts, rules: dict[Case, SigSet] | None = None, manual: SigSet | None = None
) -> SigSet:
    """The set of a letter: the choice of the person (`manual`) overrides the rule."""
    if manual is not None:
        return manual
    return (rules or DEFAULT_RULES).get(case_of(facts), DEFAULT_RULES["other"])
