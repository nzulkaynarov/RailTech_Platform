"""Передача клиента и заявки из CRM в ERP (CONTRACTS §2, M3-ERP-01; FIX-31, I-4, I-5, I-20).

Идемпотентно по `crm_client_id`:

- Повторный вызов (с любым `Idempotency-Key`) — 200 с теми же `erp_company_id`, `erp_request_id`; второй сделки,
  второго приглашения и вторых событий нет.
- Первый вызов — 201: компания ищется по `crm_client_id`, затем по ИНН. ИНН компании, уже связанной с другим
  `crm_client_id`, — `INN_CONFLICT` (409), ничего не создаётся и не переписывается. Компания без связи с CRM
  (заведена сотрудником) находится по ИНН и связывается, а не дублируется.
- Сопоставление `CrmClientMapping` создаётся ДО сделки и приглашения: события `request.created` и `invite.sent`
  строятся по нему и без него молча отбрасываются (`events.build_event_data`).
- Заявка начинается со стадии FSM `DRAFT` (`stages.initial_fsm_stage`); `request.created` уходит с `source=crm` — его
  `request.created(source=crm)` публикует `_create_request` на шину rt_bus в транзакции передачи.
- Согласие (`consent.given_at`, `consent.version`) сохраняется на компании как пришло.
- В `invite.sent_via` — только то, что реально ушло (`invite_contact`): письмо и/или передача боту CRM (`telegram`, событие
  `invite.requested`, D1-9: ERP в Telegram не пишет, доставляет бот); `invite.error` — код причины, если не ушло ничего
  (CRM показывает её менеджеру словами).

Параллельные вызовы одного клиента (двойной клик, повтор по таймауту) и двух клиентов с одним ИНН сериализует
транзакционная рекомендательная блокировка PostgreSQL: сначала по `crm_client_id`, затем по ИНН. Уникальные
индексы (`CrmClientMapping.crm_client_id`, `Company.inn`) остаются последним рубежом.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from parties.company_admin import ensure_company_admin
from parties.models import Company, CompanyType, Contact
from parties.models.contacts import active_primary_or_first
from portal.desk.company_roles import ensure_client_role
from portal.models import PortalRequestLine
from portal.services.invitation import invite_contact

from crm.models import ActivityLog, Deal

from ..exceptions import IntegrationConflict
from ..models import CrmClientMapping, CrmContactMapping, PartnerCrmLink
from . import events, stages
from .request_deal import create_request_deal

logger = logging.getLogger(__name__)

INN_CONFLICT = "INN_CONFLICT"
#: Компания, найденная по ИНН, — партнёр кабинета без подтверждённой связи с этим клиентом: сопоставление не создаётся,
#: передача отвечает 409 (PART-CRM). CRM показывает менеджеру причину и не повторяет передачу сама.
PARTNER_VERIFICATION_REQUIRED = "PARTNER_VERIFICATION_REQUIRED"
_HELD = object()
_LOCK_NAMESPACE = "integration.handoff"


def _advisory_lock(kind: str, value: Any) -> None:
    """Блокировка до конца транзакции: вторая передача того же клиента (или ИНН) ждёт первую и видит её результат."""
    digest = hashlib.sha256(f"{_LOCK_NAMESPACE}:{kind}:{value}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def _normalized_inn(company_data: Dict[str, Any]) -> Optional[str]:
    return (company_data.get("inn") or "").strip() or None


def _cabinet_url() -> str:
    return getattr(settings, "CABINET_URL", "http://cabinet.localhost")


def _requested_channels(data: Dict[str, Any]) -> List[str]:
    return list((data.get("invite") or {}).get("channels") or ["email"])


def _repeat_response(mapping: CrmClientMapping, channels: Optional[List[str]] = None) -> Dict[str, Any]:
    """Ответ на повторную передачу: те же id; в `sent_via` — то, что передача реально отправила контакту.

    Заявка — та, что создала сама передача (`handoff_deal`), а не самая старая сделка компании: у компании, найденной
    по ИНН, есть и сделки сотрудников. Приглашение считается отправленным передачей, только если оно ушло после
    создания сопоставления (раньше контакта мог пригласить сотрудник).
    """
    company = mapping.company
    primary = active_primary_or_first(company)
    invited = bool(primary and primary.invited_at and primary.invited_at >= mapping.created_at)
    sent_via: List[str] = []
    if invited and primary is not None:
        # Каналы первого вызова повтор не хранит: восстанавливаем по контакту и каналам повторного запроса — письмо, если
        # есть адрес, и Telegram, если он привязан и сопоставлен с контактом CRM (`invite.requested` уходит только так).
        wanted = channels or ["email"]
        if "email" in wanted and (primary.email or "").strip():
            sent_via.append("email")
        if (
            "telegram" in wanted
            and primary.telegram_user_id
            and CrmContactMapping.objects.filter(contact=primary).exists()
        ):
            sent_via.append("telegram")
    return {
        "erp_company_id": company.id,
        "erp_request_id": mapping.handoff_deal_id,
        "invite": {"sent_via": sent_via, "cabinet_url": _cabinet_url(), "error": None},
    }


def _consent(company: Company, consent: Dict[str, Any]) -> None:
    """Согласие кладётся на компанию как пришло; уже сохранённое не перезаписывается (повтор его не меняет)."""
    if company.consent_given_at is not None:
        return
    given_at = consent["given_at"]
    if isinstance(given_at, str):
        given_at = parse_datetime(given_at)
    company.consent_given_at = given_at
    company.consent_version = str(consent["version"]).strip()
    company.save(update_fields=["consent_given_at", "consent_version"])


#: Код `invite.error`: приглашение выключено в запросе (`invite.send: false`), это не сбой
INVITE_NOT_REQUESTED = "INVITE_NOT_REQUESTED"

# Окно «завели только что в мастере заявки»: компания старше — это чужая запись, а не оболочка (Q-FIX31-5).
BLANK_SHELL_WINDOW = timedelta(hours=1)


def _is_blank_shell(company: Company) -> bool:
    """Оболочка: компанию завели только что (в пределах окна) и у неё нет НИЧЕГО.

    Проверяется по классу, а не по списку: любая обратная связь Компании (контакты, сделки, сопоставление CRM, отношения,
    заявки партнёра, банковские счета, письма и сообщения Кабинета, документы, заказы и запросы цен поставщику, участники
    и всё, что добавится потом) делает её «найденной по ИНН». Служебные записи истории изменений (pghistory) не в счёт.
    """
    if timezone.now() - company.created_at > BLANK_SHELL_WINDOW:
        return False
    for rel in company._meta.get_fields(include_hidden=True):
        if not (rel.auto_created and not rel.concrete and (rel.one_to_many or rel.one_to_one or rel.many_to_many)):
            continue
        model = rel.related_model
        if model._meta.app_label == "pghistory" or model.__name__.endswith("Event"):
            continue
        if model._meta.auto_created is Company:  # собственные M2M компании (типы): роль не «данные»
            continue
        if model._base_manager.filter(**{rel.field.name: company}).exists():
            return False
    return True


def _get_or_create_company(data: Dict[str, Any], crm_client_id: int) -> Tuple[Company, bool]:
    """Компания по ИНН либо новая; второй элемент — «найдена по ИНН, а не создана».

    ИНН чужого клиента CRM — 409 `INN_CONFLICT` до любых записей.
    """
    c_data = data["company"]
    inn = _normalized_inn(c_data)
    if inn:
        _advisory_lock("inn", inn)
        existing = Company.objects.filter(inn=inn).first()
        if existing is not None:
            mapping = CrmClientMapping.objects.filter(company=existing).first()
            if mapping is not None and mapping.crm_client_id != crm_client_id:
                logger.warning(
                    "Handoff of CRM client #%s: INN is bound to CRM client #%s", crm_client_id, mapping.crm_client_id
                )
                raise IntegrationConflict(INN_CONFLICT)
            if _is_blank_shell(existing):
                # Компанию секунду назад завёл сам сотрудник (мастер заявки, «Завести»): ни контактов, ни сделок, ни связей —
                # проверять нечего и утекать нечему. Это не «найдена по ИНН»: роль клиента выдаётся, контакт получает
                # право подтверждать, приглашение уходит как у созданной (КЛИЕНТ-1).
                ensure_client_role(existing, source="handoff")
                return existing, False
            return existing, True

    language = c_data.get("language") or "ru"
    company = Company.objects.create(
        name=c_data["name"].strip(),
        inn=inn,
        stated_inn=inn or "",
        language=language,
        is_registered=True,
    )
    # Handoff creates the company AS a client: the role is set explicitly, nothing adds it behind the scenes (СЦ-8).
    client_type, _ = CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})
    company.types.add(client_type)
    return company, False


def advisory_lock_contact(crm_contact_id: int) -> None:
    """Блокировка «контакт CRM» до конца транзакции — общая для передачи, заявки и проекции контакта."""
    _advisory_lock("contact", crm_contact_id)


def _mapped_company_contact(company: Company, crm_contact_id: int) -> Optional[Contact]:
    """Активный контакт компании, уже сопоставленный с контактом CRM (создан проекцией или прошлой заявкой)."""
    mapping = CrmContactMapping.objects.select_related("contact").filter(crm_contact_id=crm_contact_id).first()
    if mapping is not None and mapping.contact.company_id == company.pk and mapping.contact.archived_at is None:
        return mapping.contact
    return None


def _map_contact(contact: Contact, crm_contact_id: int) -> None:
    """Сопоставление контакта CRM: уже сопоставленный контакт или номер пропускаем (OneToOne и уникальность)."""
    if CrmContactMapping.objects.filter(contact=contact, crm_contact_id=crm_contact_id).exists():
        return
    if CrmContactMapping.objects.filter(contact=contact).exists():
        logger.warning("Handoff: contact #%s is already mapped, CRM contact #%s is skipped", contact.id, crm_contact_id)
        return
    CrmContactMapping.objects.get_or_create(crm_contact_id=crm_contact_id, defaults={"contact": contact})


def _create_contacts(
    company: Company, data: Dict[str, Any], *, can_act: bool = True, match_email: bool = True
) -> Tuple[List[Contact], Optional[Contact]]:
    """Контакты с сопоставлениями; контакт компании с тем же e-mail не задваивается, а получает сопоставление.

    `can_act=False` — компания найдена по ИНН (не создана передачей): новые контакты не получают права действовать
    от её имени, пока сотрудник не проверит, что это те же люди. `match_email=False` — менеджер явно сказал «другой
    человек» (или названный им контакт не подошёл): контакт создаётся без поиска по e-mail, слияния нет.
    """
    language = data["company"].get("language") or "ru"
    contacts: List[Contact] = []
    primary: Optional[Contact] = None
    for item in data["contacts"]:
        email = (item.get("email") or "").strip().lower()
        is_primary = item.get("is_primary", False)
        # Один человек CRM — один контакт ERP: проекция `contact.created` и «Создать заявку» берут одну блокировку и
        # не создают двойника; сопоставление `crm_contact_id` (уникально) — защита БД.
        advisory_lock_contact(item["crm_contact_id"])
        contact = _mapped_company_contact(company, item["crm_contact_id"])
        if contact is None and email and match_email:
            contact = Contact.objects.filter(company=company, email__iexact=email).first()
        if contact is None:
            if (
                email
                and not match_email
                and Contact.objects.filter(company=company, email__iexact=email, archived_at__isnull=True).exists()
            ):
                # Адрес уже у активного контакта компании: второго контакта с ним не заводим, иначе вход по e-mail
                # (`find_login_contact`) мог бы уйти к двойнику вместо администратора. Слияния и перезаписи нет.
                logger.warning(
                    "Handoff: e-mail of CRM contact #%s belongs to an active contact of company #%s, "
                    "the new contact is created without it",
                    item["crm_contact_id"],
                    company.id,
                )
                email = ""
            telegram_user_id = item.get("telegram_user_id")
            if telegram_user_id and Contact.objects.filter(telegram_user_id=telegram_user_id).exists():
                # Один Telegram-аккаунт — один контакт (уникальный индекс): чужую привязку не перехватываем и не падаем.
                logger.warning(
                    "Handoff: telegram_user_id of CRM contact #%s is bound to another contact", item["crm_contact_id"]
                )
                telegram_user_id = None
            mark_primary = is_primary
            if mark_primary:
                # Как у снимка CRM (`crm_projections._apply_primary`): блокировка компании; у компании уже есть
                # главный (контакт ERP, найденная по ИНН компания) — новый контакт CRM приходит неглавным.
                Company.objects.select_for_update(no_key=True).get(pk=company.pk)
                Contact.objects.filter(company=company, is_primary=True, archived_at__isnull=False).update(
                    is_primary=False
                )
                mark_primary = not Contact.objects.filter(
                    company=company, is_primary=True, archived_at__isnull=True
                ).exists()
            contact = Contact.objects.create(
                company=company,
                name=item["name"].strip(),
                phone=(item.get("phone") or "").strip(),
                email=email,
                telegram_user_id=telegram_user_id,
                language=item.get("language") or language,
                is_primary=mark_primary,
                preferred_channel=item.get("preferred_channel", "both"),
                can_act=can_act,
            )
        _map_contact(contact, item["crm_contact_id"])
        contacts.append(contact)
        if is_primary or primary is None:
            primary = contact
    if can_act:  # компания создана передачей; найденной по ИНН администратора не назначаем — контакты не проверены
        ensure_company_admin(company)
    return contacts, primary


def _create_request(company: Company, contact: Optional[Contact], data: Dict[str, Any], crm_client_id: int) -> Deal:
    """Заявка из передачи: стадия FSM `DRAFT`, `request.created(source=crm)` — на шину в транзакции передачи."""
    summary = data["need"]["summary"]
    from .client_requests import manager_for

    # Who pressed the hand-over in CRM (RESP-3): never told about their own action; the bot and retries carry nobody.
    actor = manager_for(data.get("actor_crm_user_id"))
    actor_id = actor.pk if actor else None
    deal = create_request_deal(
        company=company,
        summary=summary,
        contact=contact,
        # Менеджер заявки CRM — владелец сделки ERP: отправляет одобренное КП (`quote.send`, B-008).
        actor_id=actor_id,
        manager=manager_for((data.get("owner") or {}).get("crm_user_id")),
        stage=stages.initial_fsm_stage(),
        notes=summary,
    )
    for idx, item_text in enumerate(data["need"].get("product_interest") or []):
        PortalRequestLine.objects.create(deal=deal, text=str(item_text).strip(), sort_order=idx + 1)
    events.publish_request_created(
        deal,
        source="crm",
        erp_request_id=deal.id,
        summary=summary,
        actor=events.build_actor(actor_type="staff", name=(data.get("owner") or {}).get("name")),
        crm_client_id=crm_client_id,
        manager_crm_user_id=(data.get("owner") or {}).get("crm_user_id"),
        actor_user_id=actor_id,
    )
    return deal


def _create_missing_request(mapping: CrmClientMapping, data: Dict[str, Any], crm_client_id: int) -> Optional[Deal]:
    """Заявка лида для сопоставления, у которого её ещё нет: один раз, под блокировкой по строке сопоставления."""
    locked = CrmClientMapping.objects.select_for_update().select_related("company").get(pk=mapping.pk)
    if locked.handoff_deal_id is not None:
        return locked.handoff_deal
    company = locked.company
    primary = active_primary_or_first(company)
    deal = _create_request(company, primary, data, crm_client_id)
    locked.handoff_deal = deal
    locked.save(update_fields=["handoff_deal", "updated_at"])
    return deal


def _invite(contact: Optional[Contact], channels: List[str]) -> dict:
    """Приглашение в Cabinet — блок `invite` ответа без `cabinet_url`: каналы, по которым оно РЕАЛЬНО ушло, код причины,
    если не ушло ничего, и ключ письма в почте CRM (B-MAIL-1). Сбой передачу не роняет."""
    if contact is None:
        return {"sent_via": [], "error": "CONTACT_CHANNEL_REQUIRED", "email_request_key": None}
    effective = "both" if len(channels) > 1 else (channels[0] if channels else "email")
    outcome = invite_contact(contact=contact, channel=effective, language=contact.language)
    if outcome.error:
        logger.info("Handoff invite for contact #%s was not sent: %s", contact.id, outcome.error)
    return {"sent_via": list(outcome.sent_via), "error": outcome.error, "email_request_key": outcome.email_request_key}


def _log_linked_by_inn(company: Company, deal: Optional[Deal], crm_client_id: int) -> None:
    """Запись для сотрудника: компания связана с клиентом CRM по ИНН — проверьте контакты."""
    ActivityLog.objects.create(
        action="Компания связана с клиентом CRM по ИНН — проверьте контакты",
        detail=(
            f"Клиент CRM #{crm_client_id} передан в уже существующую компанию «{company.name}» по ИНН. Контакты из CRM "
            "добавлены без права действовать, приглашение в Cabinet не отправлено: проверьте, что это те же люди, "
            "затем выдайте право и пригласите их."
        ),
        event_code="company.linked_by_inn",
        event_params={"crm_client_id": crm_client_id, "company_id": company.id},
        level="WARNING",
        entity_type="company",
        entity_id=company.id,
        deal=deal,
        company_id=company.id,
    )


def process_client_handoff(data: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Обработка handoff клиента из CRM в ERP. Возвращает (response_data, created)."""
    crm_client_id = data["crm_client_id"]
    try:
        with transaction.atomic():
            outcome = _handoff(data, crm_client_id)
    except IntegrityError:
        # Последний рубеж гонки, которую не поймала блокировка: победитель уже зафиксирован — отвечаем по нему.
        mapping = CrmClientMapping.objects.filter(crm_client_id=crm_client_id).select_related("company").first()
        if mapping is None:
            raise
        return _repeat_response(mapping, _requested_channels(data)), False
    if outcome[0] is _HELD:
        # Удержание (состояние, уведомление) уже зафиксировано; ответ — не молчаливый успех, а 409 с понятным кодом.
        raise IntegrationConflict(PARTNER_VERIFICATION_REQUIRED)
    return outcome


def _handoff(data: Dict[str, Any], crm_client_id: int) -> Tuple[Dict[str, Any], bool]:
    _advisory_lock("client", crm_client_id)

    from . import partner_client  # здесь, а не наверху: partner_client берёт `_advisory_lock` отсюда

    mapping = CrmClientMapping.objects.filter(crm_client_id=crm_client_id).select_related("company").first()
    if mapping is not None:
        response = _repeat_response(mapping, _requested_channels(data))
        if data.get("create_request") and mapping.handoff_deal_id is None:
            # Выход из удержания (PART-CRM): сопоставление появилось ответом CRM, а заявка лида при первой передаче не
            # заводилась — повтор с `create_request` заводит её один раз (дальше `handoff_deal` отвечает за идемпотентность).
            deal = _create_missing_request(mapping, data, crm_client_id)
            response["erp_request_id"] = deal.pk if deal is not None else None
        return response, False

    company, linked_by_inn = _get_or_create_company(data, crm_client_id)
    # Общая блокировка по компании берётся ДО проверки «партнёр ли она»: иначе первое приглашение, отдельная транзакция,
    # успеет между проверкой и созданием сопоставления (PART-CRM).
    partner_client.lock_company(company.pk)
    if partner_client.is_partner(company):
        # Инвариант PART-CRM: у компании с отношением partner сопоставление появляется только после подтверждённой связи
        # (ответ CRM на запрос после «Пригласить» либо подтверждение менеджера в CRM). Передача по ИНН его не создаёт и
        # заявок не выпускает: иначе ИНН чужого клиента отдал бы ему заявки и документы партнёра.
        partner_client.hold_for_verification(company, crm_client_id)
        return _HELD, False
    # Сопоставление — ДО сделки и приглашения: события строятся по нему. Найденная по ИНН компания — НЕПРОВЕРЕННОЕ
    # сопоставление (`verified_at` пусто): если её потом пригласят партнёром, сотрудник сначала подтвердит, та ли это компания.
    mapping = CrmClientMapping.objects.create(
        crm_client_id=crm_client_id,
        company=company,
        verified_at=None if linked_by_inn else timezone.now(),
        crm_name=str(data["company"].get("name") or "").strip()[:255],
        owner_crm_user_id=(data.get("owner") or {}).get("crm_user_id"),
    )
    _consent(company, data["consent"])
    # Заявки из импорта, ждавшие клиента в CRM (`no_contact`, `conflict`, запрос без ответа), выходят вместе с появлением
    # сопоставления: иначе карточка перестала бы показывать ожидание, а `request.created` так и не ушёл бы.
    partner_client.release_deferred_requests(company, crm_client_id)
    PartnerCrmLink.objects.filter(company=company).delete()

    _contacts, primary = _create_contacts(company, data, can_act=not linked_by_inn)

    deal = _create_request(company, primary, data, crm_client_id) if data.get("create_request") else None
    if deal is not None:
        mapping.handoff_deal = deal
        mapping.save(update_fields=["handoff_deal", "updated_at"])
    if linked_by_inn:
        # Опечатка в ИНН отдала бы постороннему чужие КП, договоры и счета: без приглашения и без права действовать,
        # пока сотрудник не проверит контакты (Q-FIX31-5).
        _log_linked_by_inn(company, deal, crm_client_id)
        invite: dict = {"sent_via": [], "error": "COMPANY_LINKED_BY_INN", "email_request_key": None}
    elif data.get("invite", {}).get("send") is False:
        # PARTNER-GUARD: сотрудник выключил приглашение (компания уже подаёт заявку партнёра) — контакты и заявка заведены
        invite = {"sent_via": [], "error": INVITE_NOT_REQUESTED, "email_request_key": None}
    else:
        invite = _invite(primary, list(data.get("invite", {}).get("channels") or ["email"]))

    return {
        "erp_company_id": company.id,
        "erp_request_id": deal.pk if deal else None,
        "invite": {**invite, "cabinet_url": _cabinet_url()},
    }, True
