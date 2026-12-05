"""Бланк своей компании → EDS: событие `uz.railtech.erp.letterhead.updated.v1` (P4 волны 18a; ADR-0020 п. 5).

ERP — владелец реквизитов. Админ сохраняет «Компания и бланки» (реквизиты или логотип документов) — сервис профиля
публикует снимок бланка целиком в той же транзакции (outbox rt_bus): EDS держит проекцию для писем на бланке. Только своя
компания ERP (`core.tenant.own_company_id`): профили других компаний EDS не нужны.

Логотип — байтами (PNG, JPEG или WebP ≤ 512 КиБ, как `rt_docs.Logo`): большой растр уменьшается до размера шапки
бланка (Pillow), SVG и непрочитанный файл — `logo = null`, `logo_omitted = unsupported`; «Показывать логотип» выключено —
`hidden`. Схема — `packages/contracts/events/erp/letterhead.updated.v1.json`.
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import re
from typing import Any, Dict, Optional, Tuple

from django.db import transaction

logger = logging.getLogger(__name__)

LETTERHEAD_UPDATED = "uz.railtech.erp.letterhead.updated.v1"
LOGO_MAX_BYTES = 512 * 1024
LOGO_BOX = (1200, 400)  # шапка бланка — логотип не шире 1200 и не выше 400 px
_PIL_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


def _logo(profile) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Логотип для события: (`logo`, `logo_omitted`)."""
    if not profile.logo:
        return None, None
    if not profile.show_logo:
        return None, "hidden"
    try:
        profile.logo.open("rb")
        try:
            raw = profile.logo.read()
        finally:
            profile.logo.close()
        data, content_type = _fit(raw)
    except Exception:  # noqa: BLE001 — непрочитанный файл логотипа не должен ломать сохранение реквизитов
        logger.info("letterhead logo is not a raster image", exc_info=True)
        return None, "unsupported"
    if data is None:
        return None, "too_large"
    return (
        {
            "content_type": content_type,
            "data_base64": base64.b64encode(data).decode("ascii"),
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        },
        None,
    )


def _fit(raw: bytes) -> Tuple[Optional[bytes], str]:
    """Растр как есть, если подходит; иначе — уменьшенный PNG (с прозрачностью) или JPEG. SVG — исключение Pillow."""
    from PIL import Image

    with Image.open(io.BytesIO(raw)) as image:
        image.load()
        kind = _PIL_TYPES.get(image.format or "")
        if kind and len(raw) <= LOGO_MAX_BYTES and image.width <= LOGO_BOX[0] and image.height <= LOGO_BOX[1]:
            return raw, kind
        picture = image.convert("RGBA") if image.mode not in ("RGB", "RGBA") else image.copy()
    picture.thumbnail(LOGO_BOX)
    out = io.BytesIO()
    picture.save(out, format="PNG", optimize=True)
    if out.tell() <= LOGO_MAX_BYTES:
        return out.getvalue(), "image/png"
    out = io.BytesIO()
    picture.convert("RGB").save(out, format="JPEG", quality=85)
    return (out.getvalue() if out.tell() <= LOGO_MAX_BYTES else None), "image/jpeg"


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


_LEGAL_FORMS = (
    "ООО|ОДО|АО|ОАО|ЗАО|ПАО|ИП|ЧП|СП|МЧЖ|АЖ|ХК|ЯТТ|OOO|LLC|JSC|OJSC|CJSC|MChJ|MCHJ|AJ|XK|YaTT|IP|Ltd|Inc|GmbH|Co"
)
_QUOTES = "«»\"“”„'`"
_FORM_AT_START = re.compile(rf"^(?:{_LEGAL_FORMS})\.?\s+", re.IGNORECASE)
_FORM_AT_END = re.compile(rf"\s+(?:{_LEGAL_FORMS})\.?$", re.IGNORECASE)


def brand_of(name: Any) -> str:
    """Название продукта по полному наименованию: без организационной формы и кавычек («ООО «Ромашка»» → «Ромашка»).

    Название компании в карточке — одно (полное); бренд из него выводится, а не вводится второй раз. Нечего убирать или
    остаётся пусто — название как есть.
    """
    full = _text(name, 255)
    short = full
    for pattern in (_FORM_AT_START, _FORM_AT_END):
        short = pattern.sub("", short.strip(_QUOTES + " "))
    short = short.strip(_QUOTES + " ")
    return short or full


def letterhead_data(company, profile, user=None) -> Dict[str, Any]:
    """`data` события по профилю документов компании: реквизиты — уже подставленные из карточки компании, как в печати
    (без этого при флаге по умолчанию в EDS уходили пустые ИНН, адрес и банк)."""
    from integration.services.event_builders import build_actor

    from crm.services.documents.brand import resolved_profile

    profile = resolved_profile(company, profile)
    logo, omitted = _logo(profile)
    accent = _text(profile.accent_color, 7)
    head: Dict[str, Any] = {
        "company_name": _text(profile.legal_name or company.name, 255),
        # название продукта — короткое название из карточки компании; юридическое остаётся в `company_name`
        "brand_name": brand_of(company.name or profile.legal_name),
        "inn": _text(profile.inn, 20),
        "legal_address": _text(profile.legal_address, 2000),
        "bank_details": _text(profile.bank_details, 2000),
        "signatory_name": _text(profile.signatory_name, 255),
        "signatory_position": _text(profile.signatory_position, 255),
        "footer_text": _text(profile.footer_text, 2000),
        "accent_color": accent if len(accent) == 7 else "",
        "font_family": "sans",  # ДОК-13: выбор шрифта удалён, поле события осталось для совместимости
        "logo": logo,
    }
    if omitted:
        head["logo_omitted"] = omitted
    translations = _translations(profile)
    if translations:
        head["translations"] = translations
    head["contacts"] = _contacts(company)
    return {"erp_company_id": int(company.id), "actor": build_actor(user), "letterhead": head}


def _contacts(company) -> Dict[str, str]:
    """MAIL-SIG-1: контакты из карточки компании — единственный источник для подписи письма в CRM."""
    from parties.pictures import version

    country = getattr(company, "country", None)
    return {
        "phone": _text(company.phone, 50),
        "email": _text(company.email, 255),
        "website": _text(company.website, 255),
        "country": _text(getattr(country, "name", ""), 255),
        "country_uz": _text(getattr(country, "name_uz", ""), 255),
        "country_en": _text(getattr(country, "name_en", ""), 255),
        # шапка письма: публичный логотип карточки компании (`/operator/logo`), байты в CRM не уходят
        "logo_version": version(getattr(company, "logo", None)) or "",
    }


#: TPL-3: поле профиля → поле бланка в событии
_LANG_FIELDS = {
    "legal_name": ("company_name", 255),
    "legal_address": ("legal_address", 2000),
    "signatory_position": ("signatory_position", 255),
    "footer_text": ("footer_text", 2000),
}


def _translations(profile) -> Dict[str, Dict[str, str]]:
    """Бланк на узбекском и английском (TPL-3): только заполненные поля; пустой язык не уходит."""
    raw = getattr(profile, "translations", None) or {}
    out: Dict[str, Dict[str, str]] = {}
    for lang in ("uz", "en"):
        fields = raw.get(lang) if isinstance(raw, dict) else None
        if not isinstance(fields, dict):
            continue
        row = {
            name: _text(fields.get(key), limit)
            for key, (name, limit) in _LANG_FIELDS.items()
            if _text(fields.get(key), limit)
        }
        if row:
            out[lang] = row
    return out


def publish_company_letterhead(company, user=None):
    """Бланк после правки реквизитов своей компании: профиль документов, если он есть, иначе значения по умолчанию."""
    from accounts.models import CompanyDocumentProfile
    from core.tenant import own_company_id

    if own_company_id() != company.id:
        return None
    profile = CompanyDocumentProfile.objects.filter(company=company).first() or CompanyDocumentProfile(company=company)
    return publish_letterhead(company, profile, user)


def publish_letterhead(company, profile, user=None):
    """Снимок бланка в outbox текущей транзакции — только для своей компании ERP; иначе `None`."""
    from integration.bus import get_bus

    from core.tenant import own_company_id

    if own_company_id() != company.id:
        return None
    data = letterhead_data(company, profile, user)
    with transaction.atomic():
        published = get_bus().publish(LETTERHEAD_UPDATED, data, subject=f"company/{int(company.id)}")
        _sync_operator_name(data["letterhead"]["brand_name"])
    return published


def _sync_operator_name(name: str) -> None:
    """MAIL-SIG-1: название оператора для кабинета и писем (`SystemSetting.platform_name`) — короткое название компании (бренд), не юридическое.

    CRM больше не ведёт название (раздел «Компания» настроек CRM без него), событие `crm.company_profile.changed`
    не публикуется; `company_profile_changed_at` остаётся признаком «название уже задано» для портала.
    """
    from django.utils import timezone

    from core.models.settings import SystemSetting

    name = (name or "").strip()[:200]
    if not name:
        return
    setting = SystemSetting.load()
    setting = type(setting).objects.select_for_update().get(pk=setting.pk)
    setting.platform_name = name
    setting.company_profile_changed_at = timezone.now()
    setting.save(update_fields=["platform_name", "company_profile_changed_at", "updated_at"])
