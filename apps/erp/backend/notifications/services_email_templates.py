"""Business logic for the Platform-Operator email-template editor.

Keeps the DRF viewset thin (CONVENTIONS.md Rule 8): the viewset authorizes + validates
and calls exactly one of these functions. Two operations beyond plain CRUD:

  * `preview_template`  — render a key's subject/html/text against a SAMPLE
                          context, WITHOUT sending. Lets the editor see the
                          result of merge-variable interpolation.
  * `test_send_template` — render via the real `send_templated_email` pipeline
                          (DB row preferred, file fallback) and deliver to one
                          address, so the operator can confirm copy + transport.

The sample contexts mirror the real merge variables each calling service passes
(grep send_templated_email). They are illustrative ONLY — never persisted, never
sent to real users.
"""

from __future__ import annotations

from django.template import TemplateDoesNotExist, TemplateSyntaxError
from django.template.loader import get_template

from .emails import _db_template, _render_bodies, render_bodies_from_row, send_templated_email

# Sample merge contexts per template key — what the editor sees in a preview.
# Mirrors the context dicts the production services build (accounts/services/*,
# crm/tasks.py). Values are obviously-fake placeholders.
SAMPLE_CONTEXTS: dict[str, dict] = {
    "setup_password": {
        "first_name": "Алиса",
        "setup_url": "https://erp.example.com/setup-password?uid=NDA&token=sample-token",
    },
    "invite_member": {
        "first_name": "Алиса",
        "company_name": "ООО «Пример»",
        "setup_url": "https://erp.example.com/setup-password?uid=NDA&token=sample-token",
    },
    "quote_sent": {
        # Mirrors the REAL merge variables passed by crm.tasks.send_quote_email — an operator
        # editing this template by the preview must see the same names the live send substitutes.
        "recipient_name": "Алиса",
        "seller_name": "ООО «Поставщик»",
        "deal_id": 1024,
        "quote_version": 1,
        "valid_until": "08.08.2026",
        "total_incl_vat": "20 608 000,00",
        "public_link": "https://cabinet.example.com/quotes/1",
    },
    "reset_password": {
        "first_name": "Алиса",
        "reset_url": "https://erp.example.com/reset-password?uid=NDA&token=sample-token",
    },
    "portal_invitation": {
        "contact_name": "Алиса",
        "company_name": "ООО «Покупатель»",
        "invite_url": "https://cabinet.example.com/auth/magic#token=sample-token",
        "login_code": "123456",
        "telegram_notifications_url": "https://cabinet.example.com/profile#notifications",
    },
    "document_link_sent": {
        "kind": "invoice",
        "recipient_name": "Алиса",
        "seller_name": "ООО «Поставщик»",
        "number": "INV-0042",
        "total": "20 608 000,00 UZS",
        "due_date": "08.12.2026",
        "public_link": "https://cabinet.example.com/d/sample-token",
    },
    "partner_document_sent": {
        "kind": "supplier_order",
        "recipient_name": "Дилшод",
        "buyer_name": "ООО «Покупатель»",
        "number": "ЗП-2026-031",
        "total": "12 500 000,00 UZS",
        "expected_date": "30.11.2026",
        "public_link": "https://cabinet.example.com/d/sample-token",
    },
    "document_link_code": {
        "code": "123456",
        "document_number": "QT-0118",
        "seller_name": "ООО «Поставщик»",
        "expires_minutes": 10,
    },
    "portal_magic_link": {
        "contact_name": "Алиса",
        "company_name": "ООО «Покупатель»",
        "login_url": "https://cabinet.example.com/auth/magic#token=sample-token",
        "login_code": "123456",
        "expires_minutes": 60,
    },
    "price_request": {
        "supplier_name": "ООО «Поставщик»",
        "reference": "PR-0007",
        "lines": [{"name": "Крепёж М12", "article": "A-1201", "quantity": "40", "unit": "шт"}],
        "note": "Нужен срок поставки до конца месяца.",
        "sender_name": "Алиса",
        "sender_email": "supply@example.com",
    },
    "supplier_order": {
        "supplier_name": "ООО «Поставщик»",
        "number": "ЗП-2026-031",
        "expected_date": "30.11.2026",
        "lines": [
            {"name": "Крепёж М12", "article": "A-1201", "quantity": "40", "unit": "шт", "unit_price": "12 500,00"}
        ],
        "with_prices": True,
        "currency": "UZS",
        "note": "Отгрузка одной партией.",
        "sender_name": "Алиса",
    },
    "account_created_by_operator": {
        "name": "Алиса",
        "setup_url": "https://erp.example.com/setup-password?uid=NDA&token=sample-token",
    },
    "generated_document": {
        "company_name": "ООО «Покупатель»",
        "document_title": "Спецификация",
        "document_number": "DOC-0012",
        "public_link": "https://cabinet.example.com/d/sample-token",
    },
    "new_rfq_seller": {
        "request_number": "RQ-0031",
        "buyer_name": "ООО «Покупатель»",
        "deal_title": "Поставка крепежа",
        "deal_url": "https://erp.example.com/requests/31",
        "target": "client",
    },
    "partner_card_published": {
        "contact_name": "Алиса",
        "product_name": "Крепёж М12",
        "name": "Крепёж М12",
        "card_url": "https://cabinet.example.com/catalog/sample",
    },
    "partner_card_returned": {
        "contact_name": "Алиса",
        "name": "Крепёж М12",
        "reason": "Не хватает фотографии.",
        "issues": [{"label": "Фото", "comment": "Добавьте фото изделия."}],
        "card_url": "https://cabinet.example.com/catalog/sample",
    },
    "payment_received": {
        "invoice_number": "INV-0042",
        "deal_title": "Поставка крепежа",
        "buyer_name": "ООО «Покупатель»",
        "amount": "10 000 000,00 UZS",
        "paid_total": "20 000 000,00 UZS",
        "total": "20 608 000,00 UZS",
        "open_url": "https://erp.example.com/invoices/42",
    },
    "portal_notice": {
        "kind": "invoice_issued",
        "contact_name": "Алиса",
        "company": "ООО «Покупатель»",
        "number": "INV-0042",
        "amount": "20 608 000,00 UZS",
        "due_date": "08.12.2026",
        "open_url": "https://cabinet.example.com/invoices/42",
        "settings_url": "https://cabinet.example.com/profile#notifications",
    },
    "quote_acceptance_code": {
        "code": "123456",
        "quote_number": "QT-0118",
        "seller_name": "ООО «Поставщик»",
        "expires_minutes": 10,
    },
    "quote_accepted_contact": {
        "quote_number": "QT-0118",
        "contract_number": "CT-0045",
        "manager_name": "Алиса",
        "manager_email": "manager@example.com",
        "seller_name": "ООО «Поставщик»",
        "public_link": "https://cabinet.example.com/quotes/1",
    },
}

# Fallback context for keys we don't have a curated sample for (e.g. a brand-new
# custom key the operator created). Common variables most templates reference.
_GENERIC_SAMPLE_CONTEXT = {
    "first_name": "Алиса",
    "company_name": "ООО «Пример»",
    "frontend_url": "https://erp.example.com",
}


def sample_context_for(key: str) -> dict:
    """Return the SAMPLE merge context used to preview/test a template key."""
    return SAMPLE_CONTEXTS.get(key, dict(_GENERIC_SAMPLE_CONTEXT))


class EmailTemplateNotFound(Exception):
    """Для ключа нет ни строки в БД, ни файловых шаблонов — показывать нечего (защита; через API недостижимо)."""


class EmailTemplateRenderFailed(Exception):
    """Шаблон не собирается: `{% include %}`/`{% extends %}` мимо файла или ошибка синтаксиса (вьюха отвечает 400)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message[:300]


def _has_file_templates(key: str) -> bool:
    try:
        get_template(f"emails/{key}_subject.txt")
    except TemplateDoesNotExist:
        return False
    return True


def preview_template(key: str, context: dict | None = None, *, template=None) -> dict:
    """Render subject/html/text for a key against a sample context. No send.

    Uses the same `_render_bodies` pipeline as production, so it transparently
    reflects whether a DB override or the file template is active for the key.
    Ключ без файла (оператор завёл произвольный `key`) и без АКТИВНОЙ строки на языке запроса раньше давал
    `TemplateDoesNotExist` → 500; теперь показывается сама просматриваемая строка `template` (D2-0, Q-D20-1.4).
    Нет ни её, ни файла — `EmailTemplateNotFound`. Сбой самого рендера (include/extends мимо файла, синтаксис) —
    `EmailTemplateRenderFailed` с причиной, а не 500.
    """
    rendering_context = context if context is not None else sample_context_for(key)
    try:
        if _db_template(key) is not None or _has_file_templates(key):
            subject, text_body, html_body = _render_bodies(key, rendering_context)
        elif template is not None:
            subject, text_body, html_body = render_bodies_from_row(template, rendering_context)
        else:
            raise EmailTemplateNotFound(key)
    except TemplateDoesNotExist as exc:
        raise EmailTemplateRenderFailed("template_does_not_exist", f"TemplateDoesNotExist: {exc}") from exc
    except TemplateSyntaxError as exc:
        raise EmailTemplateRenderFailed("template_syntax_error", f"TemplateSyntaxError: {exc}") from exc
    return {
        "key": key,
        "subject": subject,
        "text_body": text_body,
        "html_body": html_body,
        "context_used": rendering_context,
    }


def test_send_template(key: str, to_email: str, *, user=None, context: dict | None = None):
    """Send the rendered template to a single address via the real pipeline.

    Returns the EmailLog row written by `send_templated_email`, so the caller can
    surface delivery status. The send is audited like any other outbound mail.
    """
    rendering_context = context if context is not None else sample_context_for(key)
    return send_templated_email(
        key,
        rendering_context,
        to=[to_email],
        channel="transactional",
        user=user,
    )
