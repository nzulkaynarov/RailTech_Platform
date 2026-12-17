"""Должность сотрудника для печати в документах и письмах (программа RESPONSIBLE, одно сведение — одно место).

Владелец сведения — CRM («Сотрудники»): код должности из справочника PTY-15 и русское название приходят провижинингом
(`integration.services.provision`) и лежат в `CrmUserMapping.provision_snapshot`; `CustomUser.position` — копия русского
названия, в ERP не правится. Здесь код переводится на язык документа по справочнику `StaffPosition` (названия ru/uz/en;
нет перевода — русское название, как в подписи ответа CRM). Кода нет (текст, не совпавший со справочником) — печатается
сам текст. Ничего нет — пустая строка: слов по умолчанию нет, роль должностью не становится."""

from __future__ import annotations

from typing import Any

_NAME_FIELD = {"uz": "name_uz", "en": "name_en"}


def position_of(person: Any, lang: str = "ru") -> str:
    """Должность сотрудника на языке документа (`ru`, `uz`, `en`); нет должности — пустая строка."""
    if person is None:
        return ""
    from core.models import StaffPosition

    mapping = getattr(person, "crm_user_mapping", None) if getattr(person, "pk", None) else None
    code = str(((getattr(mapping, "provision_snapshot", None) or {}).get("position_code")) or "").strip()
    if code:
        row = StaffPosition.objects.filter(code=code).first()
        if row is not None:
            field = _NAME_FIELD.get(lang or "ru")
            return ((getattr(row, field) if field else "") or "").strip() or (row.name or "").strip()
    return (getattr(person, "position", "") or "").strip()
