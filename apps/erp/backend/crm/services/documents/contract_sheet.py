"""The facts the contract sheet prints, frozen when the contract is issued (CONTRACT-SHEET-1).

The client reads one file; acceptance and our signature render it again. So everything the sheet takes from live records
(company details, the client's address and contact, payment terms, units) is kept on the contract
(`Contract.sheet_snapshot`) from the moment it goes out. «Доработать» drops it, and the next edition takes a new one.

Contracts issued before this are marked `LEGACY` by the migration and keep the previous sheet: no payment line, the old
delivery phrase, empty signature lines.
"""

from copy import copy
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

from ...constants import ContractStatusCode
from .contract_frame import frame_of
from .contract_signers import NOBODY, Signer, accepted_by, authorised_signer, our_signer

#: `Contract.sheet_snapshot` of a contract issued before the migration (`sales/0040` writes it)
LEGACY = {"legacy": True}

_ORG_FIELDS = (
    "name",
    "inn",
    "legal_address",
    "registration_number",
    "country_id",
    "phone",
    "email",
    "website",
    "bank_account",
    "mfo",
)
_PROFILE_FIELDS = (
    "legal_name",
    "inn",
    "legal_address",
    "bank_details",
    "show_bank_in_header",
    "signatory_name",
    "signatory_position",
    "footer_text",
    "translations",
    "contract_acceptance_text",
    "contract_liability_text",
    "contract_extra_terms_text",
)
_BANK_FIELDS = (
    "holder_name",
    "holder_name_latin",
    "account",
    "bank_name",
    "bank_address",
    "mfo",
    "swift",
    "intermediary_swift",
    "intermediary_account",
)


@dataclass
class Sheet:
    legacy: bool
    supply: bool
    seller: Any
    profile: Any
    company: Any
    items: list
    delivery_terms: str
    payment_terms: str
    ours: Signer
    theirs: Signer
    executor: Any
    #: template body of a contract that has no frozen one
    body: str


def frozen_facts(snapshot) -> bool:
    """The contract carries the facts of its sheet (not empty and not the mark of an earlier issue)."""
    return snapshot is not None and not snapshot.get("legacy")


def is_legacy(contract) -> bool:
    """Issued before the sheet was frozen: the file the parties have seen must stay as it was."""
    snapshot = getattr(contract, "sheet_snapshot", None)
    return snapshot is not None and bool(snapshot.get("legacy")) and not _still_being_prepared(contract)


def _still_being_prepared(contract) -> bool:
    """A draft nobody has signed and nobody is signing (the signer refused, the request went stale): live again."""
    return (
        getattr(contract, "status_code", None) == ContractStatusCode.DRAFT
        and contract.manager_signed_at is None
        and not _signing_requested(contract)
    )


def _signing_requested(contract, statuses: tuple = ("pending", "signed")) -> bool:
    from integration.models import CommercialSigningRequest as Request

    return Request.objects.filter(kind="contract", object_id=contract.pk, status__in=statuses).exists()


def freeze_sheet(contract) -> None:
    """Take the snapshot of the facts as they are now and keep it on the contract."""
    contract.sheet_snapshot = _facts_of(contract)
    contract.save(update_fields=["sheet_snapshot"])


def unsign_sheet(contract) -> None:
    """Our signature was taken off: the frozen sheet stops naming the person who had signed. The other facts stay."""
    data = contract.sheet_snapshot
    if frozen_facts(data):
        contract.sheet_snapshot = {**data, "ours": _facts_of(contract)["ours"]}


def save_issue(contract, fields: list) -> None:
    """THE way a contract leaves the unsigned draft or gets the company's signature: set the status and the signatory
    on the instance, then save through here, so that the facts of the sheet are taken with them.

    What was already issued, or is on signature right now, keeps the facts its reader was shown. A cancelled contract is
    not issued and takes nothing."""
    still_a_draft = contract.status_code == ContractStatusCode.DRAFT and contract.manager_signed_at is None
    if not still_a_draft and contract.status_code != ContractStatusCode.CANCELLED:
        stored = type(contract).objects.values("status__code", "manager_signed_at").get(pk=contract.pk)
        unsigned_draft = stored["status__code"] == ContractStatusCode.DRAFT and stored["manager_signed_at"] is None
        on_signature = _signing_requested(contract, ("pending",))
        if contract.sheet_snapshot is None and (on_signature or not unsigned_draft):
            # issued, signed or put on signature by the previous code version (between the migration and the switch, or
            # after a rollback): the reader was shown the previous sheet, and the request keeps its fingerprint
            contract.sheet_snapshot = dict(LEGACY)
            fields = [*fields, "sheet_snapshot"]
        elif unsigned_draft and not on_signature:
            contract.sheet_snapshot = _facts_of(contract)
            fields = [*fields, "sheet_snapshot"]
    contract.save(update_fields=fields)


def _facts_of(contract) -> dict:
    from ..quotes import _quote_seller_company
    from .brand import document_brand_context
    from .projection import client_billable_lines

    brand = document_brand_context(_quote_seller_company(contract.quote))
    items = client_billable_lines(contract.quote) if contract.quote_id else []
    return _capture(contract, brand.get("seller"), brand.get("seller_profile"), items)


def sheet_of(contract, items, *, seller, seller_profile) -> Sheet:
    """What this render prints: the snapshot, the live facts of a draft, or the previous sheet of a `legacy` one."""
    items = list(items)
    supply = frame_of(getattr(contract, "template", None)).supply
    if is_legacy(contract):
        return _legacy_sheet(contract, items, seller, seller_profile, supply)
    data = getattr(contract, "sheet_snapshot", None)
    if not frozen_facts(data) or _still_being_prepared(contract):
        data = _capture(contract, seller, seller_profile, items)

    banks = data["banks"]
    seller = _overlay(seller, data["seller"], banks["seller"], banks["seller_footer"])
    profile = _overlay(seller_profile, data["profile"])
    company = _overlay(getattr(contract.deal, "company", None), data["buyer"], banks["buyer"])
    lines = data["lines"]
    printed = []
    for item in items:
        key = _get(item, "id")  # a stand-in line of a sample has none
        line = lines.get(str(key)) if key is not None else None
        printed.append(_printed(item, **line) if line else _printed(item, **_line(item, _unit_of(item))))

    ours = Signer(*data["ours"])
    stamped = (getattr(contract, "signatory_name", "") or "").strip()
    if stamped and stamped != ours.name:
        if ours.name:
            ours = replace(ours, signed_by=stamped)
        else:
            ours = Signer(stamped, (getattr(contract, "signatory_position", "") or "").strip())
    theirs = Signer(*data["theirs"])
    accepted = accepted_by(contract) if supply else NOBODY
    if accepted.name and accepted.name != theirs.name:
        theirs = Signer(theirs.name, theirs.position, accepted.name) if theirs.name else accepted

    executor = data["executor"]
    return Sheet(
        legacy=False,
        supply=supply,
        seller=seller,
        profile=profile,
        company=company,
        items=printed,
        delivery_terms=data["delivery_terms"],
        payment_terms=data["payment_terms"],
        ours=ours,
        theirs=theirs,
        executor=_person(executor) if executor else None,
        body=data["body"],
    )


def adds_to_the_file(contract) -> bool:
    """Would a render after the Cabinet acceptance print something the stored file does not have."""
    if getattr(contract, "client_signer", None) is not None:
        return True
    if contract.sheet_snapshot is None:
        return True
    if contract.sheet_snapshot.get("legacy") or not frame_of(contract.template).supply:
        return False
    accepted = accepted_by(contract)
    return bool(accepted.name) and accepted.name != contract.sheet_snapshot["theirs"][0]


def _legacy_sheet(contract, items, seller, profile, supply: bool) -> Sheet:
    from ..document_blocks import legacy_delivery_terms
    from .rt_documents import _deal_executor

    ours = NOBODY
    if getattr(contract, "verification_code", ""):
        ours = Signer(contract.signatory_name)
    return Sheet(
        legacy=True,
        supply=supply,
        seller=seller,
        profile=profile,
        company=contract.deal.company,
        items=[_printed(item, **_line(item, _get(item, "unit") or "")) for item in items],
        delivery_terms=legacy_delivery_terms(contract.quote if contract.quote_id else None),
        payment_terms="",
        ours=ours,
        theirs=NOBODY,
        executor=_deal_executor(contract.deal),
        body="",
    )


def _capture(contract, seller, profile, items) -> dict:
    """The live facts as plain JSON."""
    from accounts.services.bank_accounts import default_account

    from ..document_blocks import _contract_delivery_terms, company_template_for, contract_payment_terms
    from .projection import line_units
    from .rt_documents import _deal_executor, _default_bank, _executor_phone

    quote = contract.quote if getattr(contract, "quote_id", None) else getattr(contract, "quote", None)
    deal = getattr(contract, "deal", None)
    company = getattr(deal, "company", None)
    supply = frame_of(getattr(contract, "template", None)).supply
    ours = our_signer(contract, profile) if supply else NOBODY
    if not supply and getattr(contract, "verification_code", ""):
        ours = Signer(contract.signatory_name)
    theirs = NOBODY
    if (
        supply
        and getattr(contract, "client_signer", None) is None
        and (getattr(contract, "status_code", None) != ContractStatusCode.SIGNED)
    ):
        theirs = authorised_signer(deal)  # signed outside the platform: who signed is not recorded
    executor = _deal_executor(deal) if deal is not None else None
    if executor is not None and not getattr(executor, "is_active", True):
        executor = None
    body = ""
    if getattr(contract, "pk", None) is not None and not contract.frozen_template_body:
        template = company_template_for(seller, "CONTRACT")
        body = template.body_html if template is not None else ""
    return {
        "seller": _fields(seller, _ORG_FIELDS),
        "profile": _fields(profile, _PROFILE_FIELDS),
        "buyer": _fields(company, _ORG_FIELDS),
        "banks": {
            "seller": _bank(default_account(seller) if _saved_company(seller) else None),
            "seller_footer": _bank(_default_bank(seller) if _saved_company(seller) else None),
            "buyer": _bank(default_account(company) if _saved_company(company) else None),
        },
        "lines": {
            str(_get(item, "id")): _line(item, unit) for item, unit in zip(items, line_units(items), strict=True)
        },
        "delivery_terms": _contract_delivery_terms(quote),
        "payment_terms": contract_payment_terms(quote),
        "ours": [ours.name, ours.position],
        "theirs": [theirs.name, theirs.position],
        "executor": (
            {
                "name": executor.get_full_name() or executor.email,
                "phone": _executor_phone(executor),
                "email": getattr(executor, "email", "") or "",
            }
            if executor is not None
            else None
        ),
        "body": body,
    }


def _saved_company(org) -> bool:
    from parties.models import Company

    return isinstance(org, Company) and org.pk is not None


def _get(item, field: str):
    return item.get(field) if isinstance(item, dict) else getattr(item, field, None)


def _unit_of(item) -> str:
    from .projection import line_units

    return line_units([item])[0]


def _line(item, unit: str) -> dict:
    from .rt_documents import _designation_of

    product = _get(item, "product")
    name = (product.name if product is not None else _get(item, "imported_raw_name")) or ""
    designation = "" if isinstance(item, dict) else _designation_of(item)
    return {"name": name, "unit": unit, "designation": designation}


class _Printed:
    """A line of the specification with what the sheet prints for it; everything else is read from the line itself (the
    line may be a projection proxy, which cannot be copied)."""

    def __init__(self, item, *, name: str, unit: str, designation: str):
        self._item = item
        self.printed_name, self.printed_unit, self.printed_designation = name, unit, designation

    def __getattr__(self, field: str):
        item = self.__dict__["_item"]
        return item[field] if isinstance(item, dict) else getattr(item, field)


def _printed(item, **values) -> _Printed:
    return _Printed(item, **values)


def _fields(obj, names: tuple) -> dict | None:
    if obj is None:
        return None
    return {name: getattr(obj, name) for name in names if hasattr(obj, name)}


def _bank(account) -> dict | None:
    if account is None:
        return None
    return {
        **{name: getattr(account, name, "") or "" for name in _BANK_FIELDS},
        "country": getattr(account.bank_country, "code", "") or "",
    }


def _account(bank: dict | None):
    if bank is None:
        return None
    fields = {name: bank[name] for name in _BANK_FIELDS}
    return SimpleNamespace(bank_country=SimpleNamespace(code=bank["country"]), **fields)


def _overlay(obj, values: dict | None, bank: dict | None = None, footer_bank: dict | None = None):
    """A copy of a live record, never saved, that reads the frozen values."""
    if values is None:
        return None
    clone = copy(obj) if obj is not None else SimpleNamespace()
    for name, value in values.items():
        setattr(clone, name, value)
    if _saved_company(clone):
        clone.frozen_account = _account(bank)  # read by `default_account`
        clone.frozen_footer_account = _account(footer_bank)  # read by the letterhead footer
    return clone


def _person(data: dict):
    return SimpleNamespace(is_active=True, get_full_name=lambda: data["name"], email=data["email"], phone=data["phone"])
