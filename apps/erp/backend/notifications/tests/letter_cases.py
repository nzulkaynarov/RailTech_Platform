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


def _long_values(context: dict) -> dict:
    out = {}
    for name, value in context.items():
        if name.endswith(("_url", "_link")):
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
    return [(key, sample)]


def cases() -> list[tuple[str, str, dict]]:
    """`(case name, letter key, context)` for every file letter."""
    return [
        (name, key, {**COMMON, **FILLED, "staff_mail": key in STAFF_MAIL_TEMPLATES, **_long_values(context)})
        for key in KEYS
        for name, context in _variants(key)
    ]
