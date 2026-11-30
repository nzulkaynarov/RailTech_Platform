"""Проверка подлинности коммерческого предложения по QR (IQ-1, МКП-1).

У каждого выпущенного (отправленного) КП есть код проверки и запись `PortalDocumentVerification` — независимо от того,
подписано ли оно электронной подписью. Подпись в EDS — отдельная надстройка: она добавляет подписанта и хеш файла, но
код не обязателен для проверки. QR на PDF и на онлайн-копии ведёт на `<кабинет>/v/<код>`.
"""

from __future__ import annotations

import secrets
from typing import Optional

from django.conf import settings
from django.utils import timezone

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # без похожих знаков: 0/O, 1/I


def _new_code() -> str:
    from portal.models import PortalDocumentVerification
    from sales.models import Quote

    while True:
        code = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        if not Quote.objects.filter(verification_code=code).exists() and not PortalDocumentVerification.objects.filter(
            code=code
        ):
            return code


def quote_is_signed(quote) -> bool:
    """КП подписано ЭЦП в EDS: появился подписант. Один лишь код проверки — не подпись."""
    return bool(quote.signatory_name)


def quote_verify_url(quote) -> Optional[str]:
    """Адрес страницы проверки `<кабинет>/v/<код>` или None (нет кода или адрес кабинета не задан)."""
    code = quote.verification_code
    cabinet = (getattr(settings, "CABINET_URL", "") or "").rstrip("/")
    return f"{cabinet}/v/{code}" if code and cabinet else None


def quote_verify_label(url: Optional[str]) -> Optional[str]:
    """«host/v/code» — адрес для печати под QR, без схемы."""
    return url.split("://", 1)[-1] if url else None


def _issue_date(quote):
    """Дата выпуска КП — день отправки клиенту (`frozen_at` в локальной зоне), а не день создания записи проверки."""
    frozen = getattr(quote, "frozen_at", None)
    return timezone.localtime(frozen).date() if frozen else timezone.localdate()


def ensure_quote_verification(quote) -> str:
    """Выдать КП код проверки и запись для страницы `/v/<код>`; повторный вызов ничего не меняет. Возвращает код."""
    from portal.models import PortalDocumentVerification

    from core.tenant import own_company
    from crm.services.quotes._shared import _quote_seller_company

    code = quote.verification_code
    if getattr(quote, "pk", None) is None:  # образец для предпросмотра (не сохранённое КП): записи проверки у него нет
        return code or ""
    if not code:
        code = _new_code()
        quote.verification_code = code
        type(quote).objects.filter(pk=quote.pk).update(verification_code=code)
    seller = _quote_seller_company(quote) or own_company()
    PortalDocumentVerification.objects.get_or_create(
        code=code,
        defaults={
            "kind": "quote",
            "object_id": quote.pk,
            "number": quote.number or f"{quote.deal_id}-{quote.version}",
            "date": _issue_date(quote),
            "company_name": seller.name if seller else "",
            "signatory_name": "",
            "status": "valid",
        },
    )
    return code


def _qr_data_uri(url: str) -> Optional[str]:
    try:
        import base64
        import io

        import qrcode
        import qrcode.image.svg as qrsvg

        image = qrcode.make(url, image_factory=qrsvg.SvgPathImage, box_size=11, border=2)
        buffer = io.BytesIO()
        image.save(buffer)
        return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except (ValueError, OSError, ImportError):
        return None


def quote_verify_context(quote) -> dict:
    """Контекст HTML-шаблонов КП: адрес проверки, его печатный вид и QR. Пусто у проекта (до отправки)."""
    if quote.frozen_at is None:
        return {
            "quote_verify_url": None,
            "quote_verify_label": None,
            "quote_verify_qr": None,
        }
    ensure_quote_verification(quote)
    url = quote_verify_url(quote)
    return {
        "quote_verify_url": url,
        "quote_verify_label": quote_verify_label(url),
        "quote_verify_qr": _qr_data_uri(url) if url else None,
    }
