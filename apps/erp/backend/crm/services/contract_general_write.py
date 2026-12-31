"""CONTRACT-TERMS-2: what the general create and update of a contract may not do.

A contract is formed from an accepted quote, its terms change through the decision of the «Право» zone holder
(`contract_templates.decide_deviation`), its other fields are written by the contract actions."""

from typing import Optional

from rest_framework.exceptions import APIException

#: Writable in the request schema of `ContractSerializer`; the general update takes only the stored values of them.
_WRITTEN_BY_ACTIONS = ("deal", "quote", "currency", "signed_file", "valid_from", "valid_until")


class ContractWriteRefused(APIException):
    status_code = 409

    def __init__(self, code: str):
        super().__init__({"detail": code})


def general_update_refusal(contract, values: dict) -> Optional[str]:
    """`values` — the validated data of the request. A value equal to the stored one is not a change."""
    # the serializer trims the text it receives, so the stored one is compared trimmed too
    if "notes" in values and values["notes"] != (contract.notes or "").strip():
        return "CONTRACT_TERMS_BY_DECISION"
    for name in _WRITTEN_BY_ACTIONS:
        if name not in values:
            continue
        stored = getattr(contract, name)
        if name == "signed_file":
            changed = bool(values[name]) or bool(stored)  # a file in the request is a new file; null clears
        else:
            changed = values[name] != stored
        if changed:
            return "CONTRACT_FIELD_BY_ACTION"
    return None
