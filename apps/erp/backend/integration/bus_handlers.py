"""Обработчики входящих событий шины rt_bus в ERP (B3, L13): проекции данных клиента CRM и решения директора в EDS.

Регистрируются в реестре по умолчанию при загрузке приложения (`IntegrationConfig.ready`); вызываются задачей Celery
`rt_bus.process_inbox` в одной транзакции со статусом записи inbox. Исключение — автоповтор шины (30 с, 2 мин, 10 мин), затем
`failed` с возможностью «повторить» (`manage.py bus_retry --inbox <id>`). Логика — `services/crm_projections.py` (CRM) и
`services/partner_client.py` (итог «клиент партнёра в CRM», PART-CRM), `services/eds_inbound.py` (EDS, волна 12: резолюция → задание расчёта, отказ → LOST, решение по КП — EDS-03), итог
доставки письма почтовым сервисом CRM — `notifications/mail_bus.py` (W18A-P1: журнал писем ERP, итог письма с КП), чат
кабинета — `portal/services/messages.py` (CHAT-1: ответ менеджера в ленту, стирание ленты по обезличиванию лида).
"""

from __future__ import annotations

from datetime import datetime
from datetime import timezone as dt_timezone
from typing import Optional
from uuid import UUID

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rt_bus import Event, subscribe

from .services import company_profile, crm_projections, eds_inbound, partner_client, telegram_bot


@subscribe("uz.railtech.crm.bot.changed.v1")
def on_bot_changed(event: Event) -> None:
    """Имя Telegram-бота из CRM — проекция для ссылки привязки и кабинета (один источник, без настройки ERP)."""
    telegram_bot.apply_bot_changed(event.data)


@subscribe("uz.railtech.crm.company_profile.changed.v1")
def on_company_profile_changed(event: Event) -> None:
    """Задача «Н3a2»: название компании из CRM — в письма, документы и кабинет."""
    company_profile.apply_company_profile(event.data)


@subscribe("uz.railtech.crm.client.updated.v1")
def on_client_updated(event: Event) -> None:
    crm_projections.apply_client_snapshot(event.data)


@subscribe("uz.railtech.crm.contact.created.v1")
def on_contact_created(event: Event) -> None:
    crm_projections.apply_contact_snapshot(event.data, "contact.created")


@subscribe("uz.railtech.crm.contact.updated.v1")
def on_contact_updated(event: Event) -> None:
    crm_projections.apply_contact_snapshot(event.data, "contact.updated")


@subscribe("uz.railtech.crm.contact.deleted.v1")
def on_contact_deleted(event: Event) -> None:
    crm_projections.apply_contact_deleted(event.data)


@subscribe("uz.railtech.crm.partner.client_resolved.v1")
def on_partner_client_resolved(event: Event) -> None:
    partner_client.apply_client_resolved(event.data)


@subscribe("uz.railtech.crm.mail.sent.v1")
def on_mail_sent(event: Event) -> None:
    from notifications.mail_bus import apply_mail_result

    apply_mail_result(event.type, event.data)


@subscribe("uz.railtech.crm.mail.failed.v1")
def on_mail_failed(event: Event) -> None:
    from notifications.mail_bus import apply_mail_result

    apply_mail_result(event.type, event.data)


@subscribe("uz.railtech.crm.document_link.delivery_failed.v1")
def on_document_link_delivery_failed(event: Event) -> None:
    from portal.services.doc_delivery import link_not_delivered

    link_not_delivered(event.data["link_id"], event.data["reason"])


@subscribe("uz.railtech.crm.cabinet.message_sent.v1")
def on_cabinet_message_sent(event: Event) -> None:
    from portal.services.messages import apply_manager_reply

    apply_manager_reply(event.data)


@subscribe("uz.railtech.crm.lead.erased.v1")
def on_lead_erased(event: Event) -> None:
    from portal.services.messages import apply_lead_erased

    apply_lead_erased(event.data)


@subscribe("uz.railtech.eds.letter.resolved.v1")
@subscribe("uz.railtech.eds.letter.resolved.v2")  # задача «Н»
def on_letter_resolved(event: Event) -> None:
    eds_inbound.apply_letter_resolved(event.data, event_id=_event_uuid(event))


@subscribe("uz.railtech.eds.letter.rejected.v1")
@subscribe("uz.railtech.eds.letter.rejected.v2")  # задача «Н»
def on_letter_rejected(event: Event) -> None:
    eds_inbound.apply_letter_rejected(event.data)


@subscribe("uz.railtech.eds.approval.decided.v1")
@subscribe("uz.railtech.eds.approval.decided.v2")  # задача «Н»: исходящий номер с обозначением из настроек
def on_approval_decided(event: Event) -> None:
    eds_inbound.apply_approval_decided(event.data)


@subscribe("uz.railtech.eds.document.signed.v1")
@subscribe("uz.railtech.eds.document.signed.v2")  # задача «Н»
def on_document_signed(event: Event) -> None:
    eds_inbound.apply_document_signed(event.data, event_id=_event_uuid(event))


@subscribe("uz.railtech.eds.letter.registered.v2")
def on_letter_registered(event: Event) -> None:
    """ЛИД-8 (ADR-0026): письмо компании зарегистрировано — квитанция в «Письмах» её кабинета."""
    from portal.services import letters

    letters.apply_letter_registered(event.data)


@subscribe("uz.railtech.eds.document.registered.v2")
def on_document_registered(event: Event) -> None:
    """ЛИД-8 (ADR-0026): наше исходящее письмо отправлено — в «Письма» кабинета компании-получателя."""
    from portal.services import letters

    letters.apply_document_registered(event.data)


@subscribe("uz.railtech.eds.signing.decided.v1")
def on_signing_decided(event: Event) -> None:
    eds_inbound.apply_signing_decided(event.data, event_id=_event_uuid(event))


@subscribe("uz.railtech.eds.import.registered.v1")
def on_import_registered(event: Event) -> None:
    """ИМП-1б (ADR-0034 §4 п. 2): импорт зарегистрирован в EDS — черновик разбора и фоновое чтение файла."""
    from ai.services import imports

    imports.apply_registered(event.data)


@subscribe("uz.railtech.eds.import.reread_requested.v1")
def on_import_reread_requested(event: Event) -> None:
    """Без тупика (ADR-0034 §1): человек выбрал тип файла или просит прочитать заново — итог чтения сбрасывается."""
    from ai.services import imports

    imports.apply_reread(event.data)


@subscribe("uz.railtech.crm.ai_policy.changed.v1")
def on_ai_policy_changed(event: Event) -> None:
    """ИМП-1б (ADR-0034 §8): политика защиты данных для ИИ из CRM — проекция службы распознавания."""
    from ai.services import ai_policy

    ai_policy.apply_policy_changed(event.data)


def _event_uuid(event: Event) -> Optional[UUID]:
    try:
        return UUID(str(event.id))
    except ValueError:
        return None


@subscribe("uz.railtech.eds.signing.visas_changed.v1")
def on_signing_visas_changed(event: Event) -> None:
    """Х-1: состояние виз договора — ERP не отправляет его клиенту, пока визы не собраны."""
    from crm.services.contract_visas import apply_visas_changed

    apply_visas_changed(event.data)


def _moment(value) -> datetime:
    """Время записи из тела или события; нет или нечитаемо — сейчас (запись применится как новейшая)."""
    if isinstance(value, datetime):
        found = value
    else:
        found = parse_datetime(str(value)) if value else None
    if found is None:
        return timezone.now()
    return found if found.tzinfo else found.replace(tzinfo=dt_timezone.utc)


@subscribe("uz.railtech.eds.numbering.snapshot.v1")
def on_numbering_snapshot(event: Event) -> None:
    """SET-01 (DM-NUMBERING-1). Режим `if_absent` (по умолчанию, разовый перенос): значение вида кладётся, только если у
    ERP его нет. Режим `apply`: запись настройки, сделанная в EDS до переезда записи в ERP, — значения принимаются как
    есть, если она новее уже принятой (`written_at`, иначе время события). Ничего не принято, а копия EDS расходится с
    настройкой ERP — ERP отправляет настройку ещё раз."""
    from crm.services import registry_numbering

    data = event.data or {}
    registry = data.get("registry") or {}
    if data.get("mode") != "apply":
        changed = registry_numbering.accept_transfer(registry)
    else:
        written_at = _moment(data.get("written_at") or getattr(event, "time", None))
        changed = registry_numbering.apply_snapshot(registry, written_at)
    if not changed:
        registry_numbering.resend_if_differs(registry)
