"""Every file letter of ERP with the worst-case (long, invented) values: input of the layout guard."""

import re
from pathlib import Path

from django.conf import settings

from notifications.emails import STAFF_MAIL_TEMPLATES
from notifications.services_email_templates import sample_context_for

EMAILS = Path(settings.BASE_DIR) / "templates" / "emails"
KEYS = sorted(path.name.removesuffix("_subject.txt") for path in EMAILS.glob("*_subject.txt"))

LONG_COMPANY = "ООО «Пример Производственно-Торговая Компания Регионального Снабжения»"
LONG_URL = "https://cabinet.example.com/d/" + "sample0token" * 8
LONG_ARTICLE = "ARTICLE-0000000000-EXTRA-LONG-CODE-1201"
LONG_EMAIL = "long.mailbox.name.for.supplier.questions@mail.example.com"

#: Footer and header values every letter gets from `send_templated_email`.
COMMON = {
    "platform_name": "Пример",
    "brand_name": LONG_COMPANY,
    "seller_name": LONG_COMPANY,
    "support_email": LONG_EMAIL,
    "telegram_notifications_url": "https://cabinet.example.com/profile#notifications",
}


def _notice_variants() -> list[dict]:
    body = (EMAILS / "_portal_notice_body.txt").read_text(encoding="utf-8")
    found = re.findall(r'kind == "(\w+)"(?: and stage == "(\w+)")?', body)
    return [{"kind": kind, **({"stage": stage} if stage else {})} for kind, stage in found]


#: Names a template shows that the preview samples lack: without them the guard would measure empty «».
FILLED = {"company_name": LONG_COMPANY, "product_name": LONG_ARTICLE, "quote_number": "QT-2026-000118"}


#: The other side of every `{% if %}` of a letter: each set of values is one more case of that letter.
BRANCHES: dict[str, list[dict]] = {
    "document_link_sent": [
        {"kind": kind, "seller_name": "", "public_link": LONG_URL} for kind in ("invoice", "contract", "act")
    ]
    + [{"reminder": True}, {"recipient_name": "", "due_date": "", "balance_due": ""}],
    "generated_document": [{"company_name": "", "public_link": ""}],
    "new_rfq_seller": [
        {"client_manager": True, "entered_by": LONG_COMPANY, "assigned": True, "target": "inbox"},
        {"client_manager": True, "entered_by": "", "by_colleague": True},
        {"client_manager": True, "by_assistant": True, "deal_title": "", "target": ""},
        {"buyer_name": "", "deal_title": "", "target": "client"},
    ],
    "partner_card_published": [{"contact_name": ""}],
    "partner_card_returned": [{"contact_name": "", "issues": []}],
    "partner_document_sent": [
        {"kind": kind, "buyer_name": "", "recipient_name": "", "total": "", "expected_date": ""}
        for kind in ("supplier_order", "price_request")
    ],
    "payment_received": [
        {"is_fully_paid": True, "opens_invoice": True, "deal_title": "", "buyer_name": ""},
    ],
    "portal_invitation": [
        {"portal_role": "partner", "contact_name": "", "telegram_notifications_url": ""},
        {"portal_role": "partner"},
    ],
    "portal_magic_link": [{"contact_name": ""}],
    "price_request": [{"answer_in_cabinet": True, "note": "", "lines": [{"name": "Крепёж М12", "quantity": "40"}]}],
    "quote_accepted_contact": [
        {"in_cabinet": True, "manager_name": "", "public_link": ""},
        {"manager_email": ""},
    ],
    "quote_sent": [
        {"replaces_version": 1, "seller_name": "", "recipient_name": "", "public_link": ""},
        {"replaces_version": 1},
    ],
    "reset_password": [{"first_name": ""}],
    "setup_password": [{"first_name": "", "signed": True}],
    "supplier_order": [
        {
            "expected_date": "",
            "with_prices": False,
            "currency": "",
            "note": "",
            "lines": [{"name": "Крепёж М12", "article": LONG_ARTICLE, "quantity": "40"}],
        },
        {"currency": ""},
    ],
    "portal_notice": [
        {"kind": "unknown", "contact_name": ""},
        {"kind": "invoice_issued", "due_date": ""},
        {"kind": "act_issued", "reminder": True},
        {"kind": "delivery_eta_changed", "previous_eta": ""},
        {"kind": "partner_card_returned", "reason": ""},
        {"kind": "bank_requisites_change_rejected", "reason": ""},
        {"kind": "new_device_login", "place": "profile_sign_ins", "device": ""},
        {"kind": "new_device_login", "place": "company_sign_ins"},
        {"kind": "new_device_login", "place": ""},
    ],
}


def _long_values(context: dict) -> dict:
    out = {}
    for name, value in context.items():
        if value in ("", []):
            out[name] = value
        elif name.endswith(("_url", "_link")):
            out[name] = LONG_URL
        elif name.endswith("_email"):
            out[name] = LONG_EMAIL
        elif name in ("company_name", "buyer_name", "company"):
            out[name] = LONG_COMPANY
        elif name == "lines":
            out[name] = [{**row, "article": LONG_ARTICLE} for row in value]
        else:
            out[name] = value
    return out


def _variants(key: str) -> list[tuple[str, dict]]:
    sample = sample_context_for(key)
    if key == "portal_notice":
        extra = {
            "deal": "Поставка крепежа",
            "eta": "30.11.2026",
            "previous_eta": "20.11.2026",
            "reason": "Не хватает фотографии изделия.",
            "name": "Алиса",
            "device": "Windows, Chrome",
            "place": "profile",
            "until": "31.12.2027",
            "text": "Уточнили срок поставки в разделе о порядке расчётов.",
        }
        return [
            ("_".join(filter(None, (key, v["kind"], v.get("stage")))), {**sample, **extra, **v})
            for v in _notice_variants()
        ]
    if key in ("partner_card_published", "partner_card_returned"):
        cards = [{"name": f"Крепёж М{i} {LONG_ARTICLE}", "card_url": LONG_URL} for i in range(1, 278)]
        return [(key, sample), (f"{key}_list", {**sample, "cards": cards, "count": len(cards)})]
    if key in ("document_link_sent", "partner_document_sent"):
        kinds = ("invoice", "contract", "act") if key == "document_link_sent" else ("supplier_order", "price_request")
        return [(f"{key}_{kind}", {**sample, "kind": kind, "balance_due": "10 000 000,00 UZS"}) for kind in kinds]
    if key == "supplier_order":
        return [(key, sample), (f"{key}_cabinet", {**sample, "cabinet_link": LONG_URL, "confirm_in_cabinet": True})]
    return [(key, sample)]


def cases() -> list[tuple[str, str, dict]]:
    """`(case name, letter key, context)` for every file letter."""
    found = []
    for key in KEYS:
        common = {**COMMON, **FILLED, "staff_mail": key in STAFF_MAIL_TEMPLATES}
        variants = _variants(key)
        base = variants[0][1]
        variants += [(f"{key}_other{i}", {**base, **values}) for i, values in enumerate(BRANCHES.get(key, []))]
        found += [(name, key, {**common, **_long_values(context)}) for name, context in variants]
    return found
