"""What a kind of letter may carry: one table for intake, the waiting batch and «Send again».

A kind is the template / purpose code of the journal row (`portal_notice.<what>` counts as
`portal_notice`). A code that is not in the table is treated as carrying a secret: its text is not
kept and nothing repeats it, until the kind is added here (`tests/unit/test_mail_kinds.py` walks the
templates of CRM and ERP). Pure data, no I/O.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from app.domain.start_link import LEAD_LINK_TTL


@dataclass(frozen=True, slots=True)
class Kind:
    #: A password, a sign-in link or a code is in the text: never kept, never sent again.
    secret: bool = False
    #: Goes only by a new issue (ERP writes a new link and code), never as the old text.
    reissued: bool = False
    #: The letter may carry a link of ours that stops working after this long.
    link_ttl: timedelta | None = None


PLAIN: Final = Kind()
SECRET: Final = Kind(secret=True)
INVITATION: Final = "portal_invitation"
#: The bot link of a letter to a lead.
_BOT_LINK: Final = Kind(link_ttl=LEAD_LINK_TTL)

_PLAIN_CODES: Final = (
    # CRM: notices to employees and clients, letters a person writes
    "access_changed",
    "erp_event",
    "inbound_reply",
    "lead_reply",
    "request_accepted",
    "service_alert",
    "telegram_linked",
    "web_lead",
    "web_lead_overdue",
    "web_lead_repeat",
    # ERP and EDS: documents, notices, staff letters without a sign-in
    "act_awaiting_acceptance",
    "document_link_sent",
    "erp_mail",
    "generated_document",
    "invoice_issued",
    "new_rfq_seller",
    "outgoing_letter",
    "partner_card_published",
    "partner_card_returned",
    "partner_document_sent",
    "payment_received",
    "payment_reminder",
    "portal_notice",
    "price_request",
    "quote_accepted_contact",
    "quote_sent",
    "supplier_order",
)
_SECRET_CODES: Final = (
    "account_created_by_operator",  # a set-password link
    "document_link_code",
    "invite",
    "invite_member",
    "login",
    "password_reset",
    "password_reset_link",
    "portal_magic_link",
    "quote_acceptance_code",
    "reset_password",
    "setup_password",
    "test",  # a probe of the connection: nothing to repeat
)

KINDS: Final[dict[str, Kind]] = {
    **dict.fromkeys(_PLAIN_CODES, PLAIN),
    **dict.fromkeys(_SECRET_CODES, SECRET),
    INVITATION: Kind(secret=True, reissued=True, link_ttl=timedelta(hours=24)),
    "phone_request": _BOT_LINK,
    "web_confirmation": _BOT_LINK,
}


def kind_of(template: str, purpose: str | None = None) -> Kind:
    return KINDS.get((purpose or template).partition(".")[0], SECRET)
