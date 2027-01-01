"""Templated email delivery — single entry point for all outbound mail of ERP.

Usage:
    from notifications.emails import send_templated_email

    send_templated_email(
        'setup_password',
        {'first_name': 'Алиса', 'setup_url': 'https://...'},
        to=['user@example.com'],
        user=user_obj,               # optional — for searchability in admin
        ref=('quote', quote.pk),     # optional — объект ERP, к которому относится письмо (итог доставки)
    )

Every call renders three templates from backend/templates/emails/ (or an active DB EmailTemplate row):
    emails/{name}_subject.txt   — subject line (stripped)
    emails/{name}.txt           — plain-text body
    emails/{name}.html          — HTML body (extends emails/base.html)

Доставка (W18A-P1, B-INB-6): ERP письма сама не шлёт и SMTP не знает. Шаблон рендерит ERP (шаблоны — у системы-владельца),
а письмо уходит событием шины `uz.railtech.erp.mail.requested.v1` почтовому сервису CRM (`notifications/bus_backend.py`,
`notifications/mail_bus.py`) — один отправитель на ансамбль, SMTP задаёт админ в карточке «Почта» Платформы. Строка
`EmailLog` пишется в той же транзакции со статусом QUEUED («в очереди почты»); итог (SENT / FAILED с причиной) приходит
обратным событием CRM (`uz.railtech.crm.mail.sent|failed.v1`). Пауза почты — выключатель «Почта» в CRM: очередь CRM копит
письма и отправляет их после включения.
"""

from __future__ import annotations

import logging
import re
from datetime import date, time
from decimal import Decimal
from typing import Iterable, Optional

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import DatabaseError, transaction
from django.template import Context, Template, TemplateDoesNotExist
from django.template.loader import get_template, render_to_string
from django.utils import translation
from django.utils.functional import Promise

from .bus_backend import (
    HEADER_LANGUAGE,
    HEADER_NOTIFY,
    HEADER_PURPOSE,
    HEADER_REF_ID,
    HEADER_REF_KIND,
    HEADER_REQUEST_KEY,
    HEADER_SIGNATURE_EXECUTOR,
    HEADER_SIGNATURE_KIND,
)
from .models import EmailLog

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Письмо не передано почтовому сервису CRM (публикация не удалась). Callers decide whether to retry or roll back."""


def _render_plaintext(template_path: str, context: dict) -> str:
    """Render a text/plain template with HTML auto-escaping DISABLED.

    Django escapes template output by default, which turns '&' in a URL query
    into '&amp;'. That is correct inside an HTML body (the browser decodes it),
    but a text/plain body has nothing to decode — so a setup link
    '?uid=X&token=Y' arrives as '?uid=X&amp;token=Y' and the 'token' param is
    silently lost, breaking the password-setup / reset flows. Plain text must
    never be HTML-escaped.
    """
    template = get_template(template_path)
    return template.template.render(Context(context, autoescape=False))


def _render_string_plaintext(source: str, context: dict) -> str:
    """Render a stored (DB) template string with HTML auto-escaping DISABLED.

    Same rationale as `_render_plaintext`: a text/plain body must not be
    HTML-escaped, or '&' in a URL query becomes '&amp;' and the link breaks.
    """
    return Template(source).render(Context(context, autoescape=False))


def _render_string_html(source: str, context: dict) -> str:
    """Render a stored (DB) HTML template string with normal auto-escaping ON."""
    return Template(source).render(Context(context))


#: Letters that carry a sign-in link, a one-time code or a password reset link (SEC-ERP-1): they keep their system
#: text. A stored row with such a key is never used and cannot be created or activated.
PROTECTED_MAIL_TEMPLATES = frozenset(
    {
        "account_created_by_operator",
        "document_link_code",
        "invite_member",
        "portal_invitation",
        "portal_magic_link",
        "quote_acceptance_code",
        "reset_password",
        "setup_password",
    }
)


def _names(line: str) -> frozenset[str]:
    return frozenset(line.split())


#: What a stored (editable) template may see: closed unless listed. A new context name is added here on purpose.
_COMMON_LETTER_NAMES = _names(
    "platform_name brand_name brand_accent brand_contrast seller_name support_email frontend_url staff_mail "
    "telegram_notifications_url signed signature_open signature_close first_name contact_name company_name "
    "recipient_name"
)
_LETTER_NAMES = {
    "document_link_sent": _names("kind reminder number total due_date balance_due public_link"),
    "generated_document": _names("document_title document_number public_link"),
    "new_rfq_seller": _names(
        "request_number buyer_name deal_title deal_url assigned client_manager entered_by by_colleague by_assistant "
        "target"
    ),
    "partner_card_published": _names("product_name name card_url count"),
    "partner_card_returned": _names("product_name name card_url reason count"),
    "partner_document_sent": _names("kind buyer_name platform number total expected_date public_link"),
    "payment_received": _names(
        "invoice_number deal_title buyer_name amount paid_total total is_fully_paid opens_invoice open_url"
    ),
    "portal_notice": _names(
        "kind company number amount due_date deal stage eta previous_eta reason reminder name device place until count "
        "open_url settings_url"
    ),
    "price_request": _names("supplier_name reference sender_name sender_email note answer_in_cabinet"),
    "quote_accepted_contact": _names("quote_number contract_number manager_name manager_email public_link in_cabinet"),
    "quote_sent": _names(
        "deal_id quote_number quote_version replaces_version previous valid_until total_incl_vat public_link"
    ),
    "supplier_order": _names(
        "supplier_name number expected_date note sender_name with_prices currency confirm_in_cabinet cabinet_link"
    ),
}
#: Lists of rows: only the listed plain fields of each row.
_LETTER_ROWS = {
    "partner_card_published": {"cards": _names("name card_url")},
    "partner_card_returned": {"issues": _names("label comment"), "cards": _names("name card_url")},
    "price_request": {"lines": _names("name article quantity unit")},
    "supplier_order": {"lines": _names("name article quantity unit unit_price")},
}
_PLAIN_VALUES = (str, int, float, Decimal, date, time, Promise, type(None))


def _stored_template_context(key: str, context: dict) -> dict:
    """The part of the context a stored template of this letter sees: listed names with plain values, listed rows."""
    listed = _COMMON_LETTER_NAMES | _LETTER_NAMES.get(key, frozenset())
    rows = _LETTER_ROWS.get(key, {})
    seen: dict = {}
    for name, value in context.items():
        lower = name.lower()
        if lower in rows and isinstance(value, (list, tuple)):
            seen[name] = [
                {f: v for f, v in row.items() if f in rows[lower] and isinstance(v, _PLAIN_VALUES)}
                for row in value
                if isinstance(row, dict)
            ]
        elif lower in listed and isinstance(value, _PLAIN_VALUES):
            seen[name] = value
    return seen


def _db_template(template_name: str):
    """Return the active DB EmailTemplate row for this key, or None (always None for a protected letter).

    A missing table (migrations not yet applied) or any DB error degrades
    gracefully to the file fallback — the email must still go out.
    """
    if template_name in PROTECTED_MAIL_TEMPLATES:
        return None
    try:
        from .models import EmailTemplate

        # L2: сначала оверрайд ИМЕННО на языке письма, затем «на все языки» (пустой
        # language — так выглядят строки, заведённые до L2). Порядок сортировки ставит
        # языковой раньше всеязычного.
        language = translation.get_language() or settings.LANGUAGE_CODE
        rows = EmailTemplate.objects.filter(key=template_name, is_active=True, language__in=[language, ""])
        return rows.order_by("-language").first()
    except DatabaseError:
        logger.exception("EmailTemplate lookup failed for key=%s — using file fallback", template_name)
        return None


def render_bodies_from_row(db_template, context: dict) -> tuple[str, str, str]:
    """Тема, текст и HTML письма из строки `EmailTemplate` (активность и язык строки здесь не проверяются)."""
    context = _stored_template_context(db_template.key, context)
    subject = _render_string_plaintext(db_template.subject, context).strip()
    text_body = _render_string_plaintext(db_template.text_body, context)
    html_body = _render_string_html(db_template.html_body, context) if db_template.html_body else ""
    return subject, text_body, html_body


def _render_bodies(template_name: str, context: dict) -> tuple[str, str, str]:
    """Render subject, text body, HTML body.

    Prefers an active DB EmailTemplate row (Platform-Operator editable); falls
    back to the file templates in backend/templates/emails/ when no active row
    exists. Raises TemplateDoesNotExist early if neither source has the template.
    """
    db_template = _db_template(template_name)
    if db_template is not None:
        return render_bodies_from_row(db_template, context)

    subject = _render_plaintext(f"emails/{template_name}_subject.txt", context).strip()
    text_body = _render_plaintext(f"emails/{template_name}.txt", context)
    try:
        html_body = render_to_string(f"emails/{template_name}.html", context)
    except TemplateDoesNotExist:
        html_body = ""
    return subject, text_body, html_body


def rendered_subject(template_name: str, context: dict) -> str:
    """Тема письма без отправки — та же, что у `send_templated_email` (строка `EmailTemplate` или файл шаблона)."""
    return _render_bodies(template_name, context)[0]


def email_brand(company) -> dict:
    """White-label header bundle for a CLIENT-facing email (D1e): the SELLER's name + accent go in
    the header, the platform stays named in the footer (Stripe/DocuSign pattern). Spread into the
    email context (``**email_brand(seller)``). Returns ``{}`` (→ platform default header) when the
    company is None or has no filled brand. Read-only."""
    if not company:
        return {}
    from accounts.models import CompanyDocumentProfile
    from crm.services.documents import accent_contrast

    profile = CompanyDocumentProfile.objects.filter(company=company).first()
    name = (getattr(profile, "legal_name", "") or getattr(company, "name", "") or "").strip()
    accent = (getattr(profile, "accent_color", "") or "").strip()
    brand = {}
    if name:
        brand["brand_name"] = name
        brand["seller_name"] = name  # одно написание компании в шапке, тексте, подписи и подвале
    if accent:
        brand["brand_accent"] = accent
        brand["brand_contrast"] = accent_contrast(accent)
    return brand


#: Письма контакту клиента или партнёра (NOTIFY-1, ADR-0023 п. 3): в подвале — «Получать мгновенно в Telegram» со ссылкой на
#: Профиль → «Уведомления» кабинета. Токен привязки в письмо не кладётся: 15-минутная ссылка к прочтению письма почти всегда
#: просрочена, а письма пересылают — токен выпускается из сессии на странице Профиля (`portal/services/telegram_link.py`).
CLIENT_MAIL_TEMPLATES = frozenset(
    {"portal_invitation", "quote_sent", "quote_acceptance_code", "quote_accepted_contact", "generated_document"}
)

#: Письма сотрудникам: клиентская строка подвала «Отправлено из кабинета …» им не пишется.
STAFF_MAIL_TEMPLATES = frozenset(
    {
        "new_rfq_seller",
        "payment_received",
        "reset_password",
        "setup_password",
        "invite_member",
        "account_created_by_operator",
    }
)


def real_support_email(value: str | None) -> str:
    """Адрес поддержки для письма или пусто: заглушка `…@example.com` клиенту не показывается (СЦ-4).

    Значение по умолчанию у `SystemSetting.support_email` — заглушка; пока администратор не задал настоящий адрес, строки
    «Возникли вопросы?» в письме нет — чужой адрес в теле письма вводит клиента в заблуждение и вредит доставке."""
    email = (value or "").strip()
    return "" if not email or email.lower().endswith(("@example.com", "@example.org")) else email


def in_cabinet(emails: Iterable[str]) -> bool:
    """Есть ли среди адресатов контакт, который уже в кабинете (приглашён или входил)."""
    from django.db.models import Q
    from parties.models import Contact

    addresses = [e.strip() for e in emails if e and e.strip()]
    if not addresses:
        return False
    known = Q()
    for address in addresses:
        known |= Q(email__iexact=address)
    return Contact.objects.filter(known).filter(Q(invited_at__isnull=False) | Q(last_login_at__isnull=False)).exists()


def telegram_notifications_url() -> str:
    """Профиль → «Уведомления» в Cabinet (`CABINET_URL`); без входа Cabinet вернёт сюда после входа."""
    return f"{getattr(settings, 'CABINET_URL', 'http://cabinet.localhost').rstrip('/')}/profile#notifications"


def send_templated_email(
    template_name: str,
    context: dict,
    to: Iterable[str],
    *,
    channel: str = "transactional",
    user=None,
    attachments: Optional[Iterable[tuple]] = None,
    fail_silently: bool = False,
    language: Optional[str] = None,
    purpose: Optional[str] = None,
    ref: Optional[tuple] = None,
    notify: bool = True,
    reply_to: Optional[Iterable[str]] = None,
    redact: Iterable[str] = (),
    signature: Optional[dict] = None,
) -> EmailLog:
    """Render a template bundle and hand the letter to the CRM mail service (W18A-P1).

    Returns the EmailLog row (QUEUED — письмо в очереди почты CRM; итог придёт событием). Если письмо передать не удалось
    (публикация в шину упала: нет сопряжения с CRM, нет хранилища для вложения…):
      - fail_silently=False (default) → raises EmailDeliveryError AFTER logging FAILED.
      - fail_silently=True            → logs FAILED and returns normally.

    `channel` — историческая метка журнала (transactional / system), на доставку не влияет. `purpose` — назначение письма
    в журнале доставки CRM (по умолчанию — код шаблона); `ref` — `(kind, id)` объекта ERP, итог доставки которого нужен
    (КП → `Quote.send_report`); `notify` — получать ли итог (по умолчанию да: журнал ERP узнаёт SENT / FAILED).
    `signature` (SIG-1) — письмо с документом: `{"kind": "document", "executor_id": <сотрудник в CRM или None>}`
    (`crm.services.request_executor.signature_request`). ERP подпись не собирает: шаблон ставит метки места подписи, CRM
    строит подпись из данных сотрудника и подставляет её при приёме письма (событие `erp.mail.requested.v1`, поле `signature`).
    `redact` — одноразовые секреты письма (код входа, B-MAIL-1): в копии письма в `EmailLog` они заменены на
    `[REDACTED]`, клиенту уходят как есть.

    L2 (spec-bilingual-ru-en): письмо рендерится на языке ПОЛУЧАТЕЛЯ — канон Odoo
    (`partner.lang`) и Stripe (`preferred_locales`). Счёт выставляет продавец, а письмо
    читает покупатель, поэтому язык того, кто нажал кнопку, здесь ни при чём. Порядок:
    явный `language` (внешний адресат без учётной записи) → настройка `user` → язык
    платформы.
    """
    recipients = list(to)
    if not recipients:
        raise ValueError("`to` must contain at least one recipient")

    # Platform-wide defaults every email template may reference (footer support contact, links).
    # Merged UNDER the caller's context so an explicit value always wins.
    platform_name = getattr(settings, "PLATFORM_NAME", "")
    support_email = getattr(settings, "SUPPORT_EMAIL", "")
    try:
        from core.models.settings import SystemSetting

        sys_settings = SystemSetting.load()
        if sys_settings.platform_name:
            platform_name = sys_settings.platform_name
        # СЦ-3: заглушка в базе не перекрывает настоящий адрес из окружения.
        support_email = real_support_email(sys_settings.support_email) or real_support_email(support_email)
    except Exception:
        pass

    # The stock «ERP» placeholder (env default) is a system word, never a company name: show nothing instead.
    if (platform_name or "").strip().upper() == "ERP":
        platform_name = ""
    context = {
        "platform_name": platform_name,
        "brand_name": platform_name,
        "support_email": real_support_email(support_email),
        "frontend_url": getattr(settings, "FRONTEND_URL", ""),
        "staff_mail": template_name in STAFF_MAIL_TEMPLATES,
        # «Получать мгновенно в Telegram» ведёт в профиль кабинета: ссылка — только тому, кто в кабинет может войти
        # (`ui-standard.md` §14 п. 2: действие, которое не может получиться, не предлагается).
        **(
            {"telegram_notifications_url": telegram_notifications_url()}
            if template_name in CLIENT_MAIL_TEMPLATES
            and (template_name == "portal_invitation" or in_cabinet(recipients))  # приглашение само даёт вход
            else {}
        ),
        **context,
        **(
            {"signed": True, "signature_open": SIGNATURE_TEXT_OPEN, "signature_close": SIGNATURE_TEXT_CLOSE}
            if signature
            else {}
        ),
    }

    from core.i18n import resolve_user_language, supported_languages

    requested = (language or "").strip().lower()
    target_language = requested if requested in supported_languages() else resolve_user_language(user)
    # Рендер (и только он) выполняется на языке адресата: активировать язык шире было бы
    # неверно — вызывающий код продолжает работать в своём контексте.
    with translation.override(target_language):
        subject, text_body, html_body = _render_bodies(template_name, context)

    headers = {
        HEADER_PURPOSE: purpose or template_name,
        HEADER_NOTIFY: "true" if notify else "false",
        HEADER_LANGUAGE: target_language or "",
    }
    if ref is not None:
        headers[HEADER_REF_KIND], headers[HEADER_REF_ID] = str(ref[0]), str(ref[1])
    if signature:
        headers[HEADER_SIGNATURE_KIND] = str(signature.get("kind") or "document")
        if signature.get("executor_id") is not None:
            headers[HEADER_SIGNATURE_EXECUTOR] = str(signature["executor_id"])

    try:
        with transaction.atomic():
            log = EmailLog.objects.create(
                template=template_name,
                channel=channel,
                subject=subject[:255],
                from_email=MAIL_SENDER,
                to_emails=recipients,
                user=user,
                body_text=_redact_secrets(text_body, redact),
                body_html=_redact_secrets(html_body, redact),
                status=EmailLog.STATUS_QUEUED,
                error="",
            )
            headers[HEADER_REQUEST_KEY] = f"erp:email_log:{log.pk}"
            message = EmailMultiAlternatives(
                subject=subject,
                body=text_body,
                to=recipients,
                reply_to=list(reply_to) if reply_to else None,
                headers=headers,
                connection=get_connection(fail_silently=False),
            )
            if html_body:
                message.attach_alternative(html_body, "text/html")
            # Optional binary attachments, e.g. a rendered КП PDF: (filename, content_bytes, mimetype).
            for filename, content, mimetype in attachments or []:
                message.attach(filename, content, mimetype)
            message.send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 — любой сбой передачи письма → EmailLog(FAILED)
        error_text = f"{getattr(exc, 'code', exc.__class__.__name__)}: {exc}"[:2000]
        logger.exception("Email hand-off to CRM failed: template=%s channel=%s", template_name, channel)
        failed_log = _record_log(
            template_name,
            channel,
            subject,
            MAIL_SENDER,
            recipients,
            user,
            _redact_secrets(text_body, redact),
            _redact_secrets(html_body, redact),
            EmailLog.STATUS_FAILED,
            error_text,
        )
        if fail_silently:
            return failed_log
        raise EmailDeliveryError(error_text) from exc
    return log


#: Кто отправляет письма ERP: почтовый сервис CRM (адрес отправителя — в карточке «Почта» Платформы).
MAIL_SENDER = "crm"


# SEC-02: one-time credential params carried in email links (setup/reset). The SENT email
# keeps the real link; the copy PERSISTED to EmailLog (viewable in Unfold / DB backups) must
# not expose a still-valid token, or a Platform Engineer / backup reader could take over the
# account before the legitimate click (OWASP A09).
# Prefix handles `?`, raw `&`, AND the HTML-escaped `&amp;` (the html_body renders links escaped).
_SECRET_QS_RE = re.compile(r"((?:\?|&amp;|&)(?:token|uid|code)=)[^&\s\"'<>]+", re.IGNORECASE)
# FIX-14 (P-9): ссылка входа в портал несёт токен в пути (`/auth/magic/<token>`), не в query.
_SECRET_PATH_RE = re.compile(r"(/auth/magic/)[^/?#&\s\"'<>]+")
# FIX-21: ссылка входа из писем — `/auth/magic#token=<token>` (токен во фрагменте, контракт 0.2.0); прежний вид
# с токеном в пути остаётся для устаревшего `GET /auth/magic/{token}`, поэтому прячем оба.
_SECRET_FRAGMENT_RE = re.compile(r"(/auth/magic#token=)[^&\s\"'<>]+")


#: Метки места подписи письма с документом (SIG-1): подпись подставляет CRM; в журнале ERP, который видят люди
#: (админка), меток быть не должно.
#: Запасная подпись (компания без имени) стоит между парой меток: старый CRM отправит письмо как есть, поэтому метки
#: не должны быть видны клиенту — в HTML это комментарии, в тексте невидимые символы (без `[[…]]`). Новый CRM заменяет
#: всю область между метками. Те же символы — в CRM, `app/domain/mail_signature.py`.
SIGNATURE_MARKS = ("<!--rt-signature-->", "<!--/rt-signature-->", "\u2063\u2060\u2063", "\u2060\u2063\u2060")
SIGNATURE_TEXT_OPEN, SIGNATURE_TEXT_CLOSE = SIGNATURE_MARKS[2], SIGNATURE_MARKS[3]


def _redact_secrets(body: Optional[str], extra: Iterable[str] = ()) -> str:
    redacted = body or ""
    for mark in SIGNATURE_MARKS:
        redacted = redacted.replace(mark, "")
    redacted = _SECRET_QS_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _SECRET_FRAGMENT_RE.sub(r"\1[REDACTED]", _SECRET_PATH_RE.sub(r"\1[REDACTED]", redacted))
    for secret in extra:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def _record_log(
    template, channel, subject, from_email, recipients, user, text_body, html_body, status, error_text
) -> EmailLog:
    try:
        return EmailLog.objects.create(
            template=template,
            channel=channel,
            subject=subject,
            from_email=from_email,
            to_emails=recipients,
            user=user,
            body_text=_redact_secrets(text_body),
            body_html=_redact_secrets(html_body),
            status=status,
            error=error_text,
        )
    except DatabaseError:
        # Log-write failure must never break the caller. Transport succeeded,
        # audit trail didn't — record to app log and move on.
        logger.exception("EmailLog write failed (template=%s)", template)
        return None  # type: ignore[return-value]
