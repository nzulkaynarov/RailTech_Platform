"""Проекции ERP по событиям CRM на шине rt_bus (B3, L13, ADR-0015 п. 5, CONTRACTS §9).

Подписки ERP (`packages/contracts/bus/subscriptions.yaml`): `uz.railtech.crm.client.updated.v1` и
`uz.railtech.crm.contact.{created,updated,deleted}.v1`. События — снимки (event-carried state transfer) с `updated_at`
(`deleted_at` у удаления); порядок доставки не гарантирован, поэтому **более старый снимок уже применённого не применяется**
(`CrmProjectionState`). Повтор того же снимка — без действий.

Что обновляется. Только поля, которыми владеет CRM (ORCHESTRATOR §3 п. 16). Название и ИНН компании с СУЩ-2.7
(ADR-0028 п. 6) принадлежат ERP: `client.updated` их больше не меняет — CRM получает их проекцией
`uz.railtech.erp.company.updated.v1` (`parties.company_events`); снимок клиента только отмечается применённым. У контакта — ФИО, должность, телефон, e-mail, Telegram,
язык, канал связи, признак основного. Прочие реквизиты (адрес, банк, МФО), финансы, права контакта в Cabinet (`can_act`),
приглашения и входы принадлежат ERP; в схеме `client.*.v1` остальных реквизитов нет (сегмент, `is_active` и ответственный
в проекцию компании не переносятся — полей в ERP нет). Контакт, созданный по событию, получает `can_act=False` (право действовать
не выдаётся молча — FIX-54).

Неизвестный клиент CRM (нет `CrmClientMapping`) — не ошибка: событие пропускается с записью в журнал (`skipped`), клиент
появится в ERP передачей (`POST /clients/handoff`). Контакт, удалённый в CRM, **архивируется, а не удаляется** (`Contact.archived_at`):
каскад стёр бы коды акцепта (`QuoteAcceptanceCode`) — след, по которому КП принято. Запись и связи (сделки, документы, коды,
сопоставление) остаются; `can_act=false`, Telegram отвязан, сессии портала и ссылки входа сняты, вход в Cabinet закрыт
(`active_contact_q`). Контакт, переехавший к другому клиенту CRM, переносится в компанию нового клиента, если она известна ERP.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from parties import persons
from parties.company_admin import ensure_company_admin
from parties.models import Company, Contact
from parties.person_keys import normalize_phone

from core import provenance

from ..models import CrmClientMapping, CrmContactMapping, CrmProjectionKind, CrmProjectionState
from .handoff import advisory_lock_contact

logger = logging.getLogger(__name__)

APPLIED = "applied"
SKIPPED_STALE = "skipped_stale"
SKIPPED_UNKNOWN_CLIENT = "skipped_unknown_client"
SKIPPED_NO_CHANGE = "skipped_duplicate"


@dataclass(frozen=True)
class Outcome:
    """Итог обработки одного события: что сделано и почему; пишется в журнал."""

    status: str
    detail: str = ""

    @property
    def applied(self) -> bool:
        return self.status == APPLIED


def _moment(value: Any) -> datetime:
    moment = parse_datetime(str(value))
    if moment is None or moment.tzinfo is None:
        raise ValueError(f"метка времени {value!r} не RFC 3339 с поясом")
    return moment


def _state(kind: str, crm_id: int) -> Optional[CrmProjectionState]:
    return CrmProjectionState.objects.select_for_update().filter(kind=kind, crm_id=crm_id).first()


def _remember(kind: str, crm_id: int, applied_at: datetime, *, deleted: bool = False) -> None:
    CrmProjectionState.objects.update_or_create(
        kind=kind, crm_id=crm_id, defaults={"applied_at": applied_at, "deleted": deleted}
    )


#: Отметка «поле стёрто сотрудником» — отдельной строкой состояния, а не сдвигом отметки контакта: та решает и судьбу
#: `contact.deleted`, а стирание удаление не отменяет. Значение вне `choices` — без миграции.
ERASED = "contact_erased"


def outdate_earlier_snapshots(crm_contact_id: int) -> None:
    """Сотрудник намеренно стёр поле контакта: снимки CRM, снятые раньше этой минуты, больше не применяются.

    Иначе поздно дошедший `contact.updated` «дополнил бы пустое» прежним адресом. Отметка на контакт, а не время правки
    каждого поля: снимок несёт контакт целиком, и следующий (после правки) всё равно доставит остальные поля. На удаление
    контакта отметка не действует.
    """
    _remember(ERASED, crm_contact_id, timezone.now())


def _log(outcome: Outcome, event_type: str, crm_id: int) -> Outcome:
    level = (
        logging.INFO
        if outcome.applied
        else logging.WARNING if outcome.status == SKIPPED_UNKNOWN_CLIENT else logging.INFO
    )
    logger.log(
        level,
        "rt_bus_projection %s #%s: %s %s",
        event_type,
        crm_id,
        outcome.status,
        outcome.detail,
        extra={"event_type": event_type, "crm_id": crm_id, "projection_status": outcome.status},
    )
    return outcome


# ── Клиент ────────────────────────────────────────────────────────────────────────────────────────────────────────────


@transaction.atomic
def apply_client_snapshot(data: Mapping[str, Any]) -> Outcome:
    """`client.updated`: клиент известен ERP — снимок отмечается; название и ИНН — у ERP (СУЩ-2.7), не меняются."""
    snapshot = data["client"]
    crm_client_id = int(snapshot["crm_client_id"])
    updated_at = _moment(snapshot["updated_at"])

    mapping = CrmClientMapping.objects.select_related("company").filter(crm_client_id=crm_client_id).first()
    if mapping is None:
        return _log(Outcome(SKIPPED_UNKNOWN_CLIENT, "клиент ещё не передан в ERP"), "client.updated", crm_client_id)

    state = _state(CrmProjectionKind.CLIENT, crm_client_id)
    if state is not None and state.applied_at > updated_at:
        return _log(
            Outcome(SKIPPED_STALE, f"применён снимок от {state.applied_at.isoformat()}"),
            "client.updated",
            crm_client_id,
        )

    # Снимок того же момента (переотправка CRM, `republish-clients`) не старее применённого: ответственного,
    # который ERP раньше не хранила (СЦ-9), он дописывает; остальное у снимка то же.
    company: Company = mapping.company
    owner_id = (snapshot.get("owner") or {}).get("crm_user_id")
    owner_changed = mapping.owner_crm_user_id != owner_id
    if owner_changed:
        mapping.owner_crm_user_id = owner_id
        mapping.save(update_fields=["owner_crm_user_id", "updated_at"])
    if state is not None and state.applied_at == updated_at and not owner_changed:
        return _log(
            Outcome(SKIPPED_NO_CHANGE, f"применён снимок от {state.applied_at.isoformat()}"),
            "client.updated",
            crm_client_id,
        )
    _remember(CrmProjectionKind.CLIENT, crm_client_id, updated_at)
    return _log(Outcome(APPLIED, f"компания #{company.pk}"), "client.updated", crm_client_id)


# ── Контакт ───────────────────────────────────────────────────────────────────────────────────────────────────────────

_CHANNELS = {"telegram", "email", "both"}
_LANGUAGES = {"ru", "uz", "en"}


def _contact_fields(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Поля ERP-контакта, которыми владеет CRM, из снимка."""
    fields: dict[str, Any] = {
        "name": str(snapshot["full_name"]).strip()[:255],
        "position": (snapshot.get("position") or "")[:255],
        "phone": (snapshot.get("phone_e164") or "")[:50],
        "email": (snapshot.get("email") or "")[:254],
        "is_primary": bool(snapshot.get("is_primary")),
    }
    if snapshot.get("language") in _LANGUAGES:
        fields["language"] = snapshot["language"]
    if snapshot.get("preferred_channel") in _CHANNELS:
        fields["preferred_channel"] = snapshot["preferred_channel"]
    return fields


def _telegram_fields(snapshot: Mapping[str, Any], contact: Optional[Contact]) -> dict[str, Any]:
    """Telegram контакта; чужой уже занятый `telegram_user_id` (уникален в ERP) не отбирается — запись в журнал."""
    telegram_id = snapshot.get("telegram_user_id")
    if telegram_id is None:
        return {"telegram_user_id": None, "telegram_username": "", "telegram_name": ""} if contact is not None else {}
    clash = Contact.objects.filter(telegram_user_id=telegram_id)
    if contact is not None:
        clash = clash.exclude(pk=contact.pk)
    if clash.exists():
        logger.warning(
            "rt_bus_projection contact: Telegram %s уже у другого контакта ERP, поле не применено (CRM контакт #%s)",
            telegram_id,
            snapshot.get("crm_contact_id"),
        )
        return {}
    # Какой аккаунт привязан (NOTIFY-1): имя пользователя и имя профиля, если CRM их прислала.
    return {
        "telegram_user_id": telegram_id,
        "telegram_username": (snapshot.get("telegram_username") or "").lstrip("@")[:255],
        "telegram_name": (snapshot.get("telegram_name") or "")[:255],
    }


def keep_filled(contact: Contact, fields: dict[str, Any]) -> list[str]:
    """Снимок CRM дополняет пустые поля контакта ERP и не трогает разные непустые (PTY-16, срез 3); вернуть оставленные."""
    kept = []
    for name in ("name", "position", "phone", "email"):
        current = (getattr(contact, name) or "").strip()
        if not current:
            continue
        incoming = fields.pop(name, None)
        if incoming is not None and not _same_value(name, current, incoming):
            kept.append(name)
    return kept


def _same_value(name: str, left: str, right: str) -> bool:
    if name == "phone":
        return (normalize_phone(left) or left) == (normalize_phone(right) or right.strip())
    return left.casefold() == right.strip().casefold()


def _primary_still_pending(state: CrmProjectionState, updated_at: datetime, snapshot: Mapping[str, Any]) -> bool:
    """Снимок с тем же `updated_at` и `is_primary=true`, а контакт в ERP не главный: прошлое применение подавило
    отметку (главным был контакт ERP), и теперь его нет или ему сняли отметку перед явной отметкой контакта CRM.
    Такой повтор применяем снова: иначе CRM считает контакт главным, ERP — нет, и главного нет совсем."""
    if state.deleted or state.applied_at != updated_at or not snapshot.get("is_primary"):
        return False
    mapping = (
        CrmContactMapping.objects.select_related("contact")
        .filter(crm_contact_id=int(snapshot["crm_contact_id"]), contact__archived_at__isnull=True)
        .first()
    )
    if mapping is None or mapping.contact.is_primary:
        return False
    # Применится, только если отметку больше не держит контакт ERP; пока держит — повтор снова был бы подавлен
    return not Contact.objects.filter(
        company_id=mapping.contact.company_id,
        is_primary=True,
        archived_at__isnull=True,
        crm_contact_mapping__isnull=True,
    ).exists()


@transaction.atomic
def apply_contact_snapshot(data: Mapping[str, Any], event_type: str = "contact.updated") -> Outcome:
    """`contact.created` / `contact.updated`: проекция контакта по `crm_contact_id` (нет проекции — создаётся)."""
    snapshot = data["contact"]
    crm_contact_id = int(snapshot["crm_contact_id"])
    crm_client_id = int(snapshot["crm_client_id"])
    updated_at = _moment(snapshot["updated_at"])

    advisory_lock_contact(crm_contact_id)  # общая с «Создать заявку»: контакт одного человека создаётся один раз
    erased = _state(ERASED, crm_contact_id)
    if erased is not None and erased.applied_at > updated_at:
        return _log(Outcome(SKIPPED_STALE, "поле стёрто сотрудником позже снимка"), event_type, crm_contact_id)
    state = _state(CrmProjectionKind.CONTACT, crm_contact_id)
    if state is not None and state.applied_at >= updated_at and not _primary_still_pending(state, updated_at, snapshot):
        # Удалён позже снимка (надгробие) или снимок уже применён/старее — не применяем.
        status = SKIPPED_NO_CHANGE if state.applied_at == updated_at and not state.deleted else SKIPPED_STALE
        return _log(Outcome(status, f"применено до {state.applied_at.isoformat()}"), event_type, crm_contact_id)

    mapping = CrmContactMapping.objects.select_related("contact").filter(crm_contact_id=crm_contact_id).first()
    if mapping is not None:
        contact = mapping.contact
        fields = {**_contact_fields(snapshot), **_telegram_fields(snapshot, contact)}
        kept = keep_filled(contact, fields)
        if kept:  # расхождение: ведёт первая правка человеком; значения в журнал не пишутся
            logger.warning(
                "contact_values_kept crm_contact_id=%s erp_contact_id=%s fields=%s",
                crm_contact_id,
                contact.pk,
                ",".join(kept),
            )
        moved = _move_to_new_client(contact, crm_client_id, fields)
        _apply_primary(contact.company_id, contact.pk, fields)
        for key, value in fields.items():
            setattr(contact, key, value)
        if contact.archived_at is not None:
            contact.archived_at = (
                None  # более новый снимок после удаления: контакт вернулся (права и приглашение — заново)
            )
            fields["archived_at"] = None
        with persons.edited_by(provenance.Author.system("crm_contact_snapshot")):
            contact.save(update_fields=[*fields, "updated_at"])
        _remember(CrmProjectionKind.CONTACT, crm_contact_id, updated_at)
        return _log(
            Outcome(APPLIED, f"контакт #{contact.pk}" + (" перенесён в компанию нового клиента" if moved else "")),
            event_type,
            crm_contact_id,
        )

    client_mapping = CrmClientMapping.objects.select_related("company").filter(crm_client_id=crm_client_id).first()
    if client_mapping is None:
        return _log(
            Outcome(SKIPPED_UNKNOWN_CLIENT, f"клиент CRM #{crm_client_id} не передан в ERP"), event_type, crm_contact_id
        )

    company = client_mapping.company
    fields = {**_contact_fields(snapshot), **_telegram_fields(snapshot, None)}
    _apply_primary(company.pk, None, fields)
    with persons.edited_by(provenance.Author.system("crm_contact_snapshot")):
        contact = Contact.objects.create(company=company, can_act=False, **fields)
    CrmContactMapping.objects.create(crm_contact_id=crm_contact_id, contact=contact)
    # Первый снимок человека ушёл до сопоставления: повторяем, чтобы связь несла `crm_contact_id` (PTY-16, срез 2)
    if contact.person_id:
        persons.republish(contact.person)
    _remember(CrmProjectionKind.CONTACT, crm_contact_id, updated_at)
    return _log(Outcome(APPLIED, f"контакт #{contact.pk} создан"), event_type, crm_contact_id)


def _move_to_new_client(contact: Contact, crm_client_id: int, fields: dict[str, Any]) -> bool:
    """Контакт теперь у другого клиента CRM: переносим в компанию этого клиента, если она известна ERP, иначе — запись в журнал.

    Старые сессии портала перестают действовать сами (сессия привязана к компании, `PortalAuthentication`); право действовать
    принадлежало прежней компании — в новой оно выдаётся заново. Основной контакт старой компании снимком не затрагивается.
    """
    target = CrmClientMapping.objects.filter(crm_client_id=crm_client_id).values_list("company_id", flat=True).first()
    if target is None:
        logger.warning(
            "rt_bus_projection contact: клиент CRM #%s контакта #%s не передан в ERP, контакт остался в прежней компании",
            crm_client_id,
            contact.pk,
        )
        return False
    if target == contact.company_id:
        return False
    contact.company_id = target
    contact.can_act = False
    fields["company"] = contact.company
    fields["can_act"] = False
    return True


def _apply_primary(company_id: int, contact_pk: Optional[int], fields: dict[str, Any]) -> None:
    """Основной контакт у компании один. Снимок CRM отметку контакта ERP не снимает.

    Строка компании блокируется, как при отметке «Сделать главным» (`contact_edit`). Если главным уже назначен контакт,
    которым владеет ERP, `is_primary` из снимка не применяется (новый контакт CRM, правка телефона контакта, которого
    CRM считает главным): получатель КП не меняется молча. Явную отметку контакта CRM сотрудником ведёт BFF: сначала
    снимает главного ERP (`contact_edit.release_erp_primaries`), потом ставит отметку в CRM — тогда снимок её применит.
    Между контактами CRM отметку ведёт CRM: снимок снимает её с остальных контактов CRM.
    """
    if not fields.get("is_primary"):
        return
    Company.objects.select_for_update(no_key=True).get(pk=company_id)
    # Старая строка «архив + главный» (удалён в CRM до правки) не держит место, но и не остаётся «главным»
    Contact.objects.filter(company_id=company_id, is_primary=True, archived_at__isnull=False).update(is_primary=False)
    held = Contact.objects.filter(company_id=company_id, is_primary=True, archived_at__isnull=True)
    if contact_pk is not None:
        held = held.exclude(pk=contact_pk)
    if held.filter(crm_contact_mapping__isnull=True).exists():
        fields["is_primary"] = False
        return
    held.update(is_primary=False)


def archive_contact(contact: Contact, at: datetime) -> None:
    """Контакт удалён в CRM: в архив, не физически (каскад стёр бы `QuoteAcceptanceCode` — след акцепта КП).

    Запись, сделки, документы, коды акцепта и сопоставление остаются. Закрываем доступ: `can_act=false`, Telegram отвязан
    (уникальный id освобождается, вход по нему невозможен), сессии портала и ссылки входа сняты; вход по e-mail и приглашение
    отказывают архивному контакту (`active_contact_q`).
    """
    from portal.models import MagicLinkToken, PortalSession

    contact.archived_at = at
    contact.is_primary = False  # архивный контакт не «главный»: иначе блокирует отметку другого (получатель КП)
    contact.can_act = False
    contact.is_admin = False
    contact.telegram_user_id = None
    contact.telegram_username = ""
    contact.telegram_name = ""
    contact.save(
        update_fields=[
            "archived_at",
            "is_primary",
            "can_act",
            "is_admin",
            "telegram_user_id",
            "telegram_username",
            "telegram_name",
            "updated_at",
        ]
    )
    ensure_company_admin(contact.company)
    PortalSession.objects.filter(contact=contact).delete()
    MagicLinkToken.objects.filter(contact=contact).delete()


@transaction.atomic
def apply_contact_deleted(data: Mapping[str, Any]) -> Outcome:
    """`contact.deleted`: контакт архивируется в ERP (доступ в Cabinet закрывается), отметка не пускает поздние снимки."""
    crm_contact_id = int(data["crm_contact_id"])
    deleted_at = _moment(data["deleted_at"])

    state = _state(CrmProjectionKind.CONTACT, crm_contact_id)
    if state is not None and (state.applied_at > deleted_at or (state.deleted and state.applied_at == deleted_at)):
        status = SKIPPED_NO_CHANGE if state.deleted else SKIPPED_STALE
        return _log(Outcome(status, f"применено до {state.applied_at.isoformat()}"), "contact.deleted", crm_contact_id)

    mapping = CrmContactMapping.objects.select_related("contact").filter(crm_contact_id=crm_contact_id).first()
    detail = "проекции не было"
    if mapping is not None:
        archive_contact(mapping.contact, deleted_at)
        detail = f"контакт #{mapping.contact_id} в архиве"
    _remember(CrmProjectionKind.CONTACT, crm_contact_id, deleted_at, deleted=True)
    return _log(Outcome(APPLIED, detail), "contact.deleted", crm_contact_id)
