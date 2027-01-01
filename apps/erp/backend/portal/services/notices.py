"""Колокольчик кабинета и маршрутизатор внешнего канала (NOTIFY-2, ADR-0023 п. 2; ADR-0008 — канал по контакту).

Любое событие для контрагента → строка ленты на каждый действующий контакт компании (колокольчик — всегда). Внешний канал —
один на событие и контакт (`choose_channel`):

* событие не важное — только колокольчик;
* бот CRM сам шлёт клиенту это событие (`NoticeKind.bot_sends`), компания сопоставлена клиенту CRM и у контакта привязан
  Telegram — бот, ERP не дублирует (до переноса бота на маршрутизатор после пилота);
* письмо уже ушло процессом документа (КП по каналам ERP-11) — второго не шлём;
* иначе — письмо на адрес контакта (сразу или, у ответа менеджера в чате, через задержку — если не прочитано и контакт не
  заходил); адреса нет — только колокольчик.

Вид, который бот не шлёт (просрочка оплаты, ответ менеджера, возврат карточки партнёра), контакту с Telegram уходит письмом:
уведомление не теряется. Письмо — шаблон `portal_notice` на языке контакта, с подвалом «Настроить уведомления»; отправка —
задача `portal.send_notice_email` после коммита и сборщик `portal.send_due_notice_emails` (отложенные и недошедшие),
идемпотентно по строке. Таблица видов, групп и каналов — `docs/systems/erp/notifications.md`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, Optional

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from parties.models import Contact, active_contact_q

from core.currency import BASE_CURRENCY

from ..models import NoticeChannel, NoticeEmailState, PortalNotice
from . import doors, partner_letters
from .access import company_access, company_has_cabinet_access

logger = logging.getLogger(__name__)

#: Ответ менеджера в чате: письмо, только если за это время уведомление не прочитали (Intercom, Slack).
MANAGER_REPLY_EMAIL_DELAY = timedelta(minutes=10)
#: Паузы перед повтором письма после сбоя передачи; попыток — на одну больше, потом строка `failed` с причиной.
EMAIL_RETRY_DELAYS = (timedelta(minutes=5), timedelta(minutes=30))
MAX_EMAIL_ATTEMPTS = len(EMAIL_RETRY_DELAYS) + 1


@dataclass(frozen=True)
class NoticeKind:
    code: str
    group: str
    object_type: str
    action: str
    #: Модуль кабинета, которому открыт объект: без него уведомление не видно в ленте и не считается в бейдже.
    module: str
    #: Важное — внешний канал сразу; прочее — только колокольчик.
    important: bool
    #: Бот CRM сам шлёт клиенту это событие ERP (`erp_bot_messages.client_message`) — ERP не дублирует в Telegram.
    bot_sends: bool
    email_delay: Optional[timedelta] = None
    #: Группа `security`: письмо и Telegram одновременно, не один канал на событие (FX-4). Отключить контакт не может.
    all_channels: bool = False


#: Виды уведомлений; тот же перечень — `NotificationKind` контракта `erp-portal.yaml` (сверка — тест).
KINDS: dict[str, NoticeKind] = {
    kind.code: kind
    for kind in (
        NoticeKind("quote_sent", "documents", "quote", "awaiting_decision", "quotes", True, True),
        NoticeKind("invoice_issued", "money", "invoice", "issued", "invoices", True, True),
        NoticeKind("invoice_paid", "money", "invoice", "status_changed", "invoices", True, True),
        NoticeKind("payment_overdue", "money", "invoice", "overdue", "invoices", True, False),
        NoticeKind("act_issued", "documents", "act", "awaiting_acceptance", "acts", True, True),
        NoticeKind("delivery_status_changed", "deliveries", "delivery", "status_changed", "deliveries", False, True),
        NoticeKind("delivery_eta_changed", "deliveries", "delivery", "eta_changed", "deliveries", True, True),
        NoticeKind(
            "manager_replied", "messages", "chat", "replied", "messages", True, False, MANAGER_REPLY_EMAIL_DELAY
        ),
        NoticeKind(
            "partner_card_returned", "partner_products", "partner_product", "returned", "my_products", True, False
        ),
        NoticeKind(
            "partner_card_published", "partner_products", "partner_product", "published", "my_products", True, False
        ),
        NoticeKind(
            "partner_order_sent", "partner_products", "partner_order", "awaiting_acceptance", "my_products", True, False
        ),
        NoticeKind(
            "partner_rfq_sent", "partner_products", "partner_rfq", "awaiting_decision", "my_products", True, False
        ),
        NoticeKind(
            "partner_goods_received", "partner_products", "partner_order", "status_changed", "my_products", False, False
        ),
        NoticeKind(
            "bank_requisites_changed", "security", "bank_change", "status_changed", "profile", True, False, None, True
        ),
        NoticeKind(
            "bank_requisites_change_requested",
            "security",
            "bank_change",
            "awaiting_decision",
            "profile",
            True,
            False,
            None,
            True,
        ),
        NoticeKind(
            "bank_requisites_change_rejected", "security", "bank_change", "returned", "profile", True, False, None, True
        ),
        # ДС-1: срок договора — продлён сам или стороной отказались от продления (важное: письмо, бот не шлёт)
        NoticeKind("contract_renewed", "documents", "contract", "status_changed", "contracts", True, False),
        NoticeKind("contract_renewal_declined", "documents", "contract", "status_changed", "contracts", True, False),
        # ДП-1: ответ компании на замечания клиента и «редакция принята»
        NoticeKind("contract_remark_answered", "documents", "contract", "status_changed", "contracts", True, False),
        NoticeKind("contract_awaiting_signature", "documents", "contract", "status_changed", "contracts", True, False),
        # CONTRACT-SIGN-1: a contract waiting for the client's move is named in the bell only, never mailed or messaged
        NoticeKind("contract_sent", "documents", "contract", "awaiting_decision", "contracts", False, False),
        NoticeKind("contract_your_signature", "documents", "contract", "awaiting_decision", "contracts", False, False),
        NoticeKind("contract_signed", "documents", "contract", "status_changed", "contracts", False, False),
        # ДВ-6: вход контакта с нового устройства — администраторам и основному контакту, письмом и в Telegram
        NoticeKind(
            "new_device_login", "security", "security_event", "status_changed", "profile", True, False, None, True
        ),
    )
}

GROUPS = ("documents", "money", "deliveries", "messages", "partner_products", "security")


#: Вид документа по ссылке → группа настроек, переключатели которой правят сообщениями о нём (единственное соответствие:
#: бот по личной ссылке, «Клиент получит» и письма мимо настроек ниже читают его).
DOCUMENT_GROUPS = {"quote": "documents", "contract": "documents", "invoice": "money", "act": "documents"}

#: Письма контрагенту, которые могут уйти мимо настроек уведомлений (код реестра `auto_messages`, группа, модуль сессии):
#: документ, который сотрудник отправляет сам, напоминание об оплате по таймеру, решение по карточке партнёра. Заказ
#: поставщику и запрос цены (`letter.supplier_order`, `letter.price_request`) идут уведомлением и слушаются настройки;
#: мимо неё они уходят только получателю без права отвечать, без приглашения в кабинет или на общий адрес.
DIRECT_LETTERS = (
    ("letter.quote", DOCUMENT_GROUPS["quote"], "quotes"),
    ("letter.contract", DOCUMENT_GROUPS["contract"], "contracts"),
    ("letter.act", DOCUMENT_GROUPS["act"], "acts"),
    ("letter.generated_document", "documents", "documents"),
    ("letter.invoice", DOCUMENT_GROUPS["invoice"], "invoices"),
    ("letter.invoice_reminder", DOCUMENT_GROUPS["invoice"], "invoices"),
    ("partner_card_returned", "partner_products", "my_products"),
    ("partner_card_published", "partner_products", "my_products"),
    ("letter.supplier_order", "partner_products", "my_products"),
    ("letter.price_request", "partner_products", "my_products"),
)


def _group_kinds(group: str, modules: set[str]) -> list[NoticeKind]:
    return [kind for kind in KINDS.values() if kind.group == group and kind.module in modules]


def delivered_channels(group: str, modules: Iterable[str]) -> list[str]:
    """Каналы, которыми группа событий на самом деле доходит до сессии с этими модулями — единственный перечень для
    Кабинета (матрица настроек и тексты о Telegram рисуются по нему). Письмо — есть важный вид; Telegram — есть вид, который
    бот CRM шлёт сам, или вид «всеми каналами». Письмо мимо настроек (`DIRECT_LETTERS`) — тоже доставка. Пусто — у группы
    нет ни одного события для этой сессии."""
    enabled = set(modules)
    kinds = _group_kinds(group, enabled)
    direct = any(row_group == group and module in enabled for _code, row_group, module in DIRECT_LETTERS)
    if not kinds and not direct:
        return []
    channels = ["in_app"] if kinds else []
    if direct or any(kind.important for kind in kinds):
        channels.append("email")
    if any(kind.bot_sends or kind.all_channels for kind in kinds):
        channels.append("telegram")
    return channels


def switchable_channels(group: str, modules: Iterable[str]) -> list[str]:
    """Каналы группы, которые контакт может выключить: только то, что настройка на самом деле правит. Письма мимо настроек
    (`DIRECT_LETTERS`) сюда не входят; у обязательной группы переключать нечего."""
    if group == "security":
        return []
    kinds = _group_kinds(group, set(modules))
    channels = []
    if any(kind.important for kind in kinds):
        channels.append("email")
    if any(kind.bot_sends for kind in kinds):
        channels.append("telegram")
    return channels


def visible_kinds(modules: Iterable[str]) -> list[str]:
    """Виды, чей объект открыт модулям сессии."""
    enabled = set(modules)
    return [code for code, kind in KINDS.items() if kind.module in enabled]


def _normalized(email: str | None) -> str:
    return (email or "").strip().lower()


#: Почему контакту не пишем письмо (поле `PortalNotice.email_reason`).
REASON_NOT_INVITED = "not_invited"
REASON_INVALID_EMAIL = "invalid_email"
REASON_NO_EMAIL = "no_email"
REASON_SAME_ADDRESS = "same_address"
REASON_DISABLED_BY_CONTACT = "disabled_by_contact"


def email_allowed(contact: Contact, document_contact_ids: Iterable[int] = ()) -> Optional[str]:
    """Можно ли писать контакту письмо-уведомление; `None` — можно, иначе причина.

    Решение лида по ревью #402 (Odoo portal — письмо подписчикам документа, HubSpot — контактам с доступом к порталу):
    письмо получает контакт документа (контакт сделки, получатель КП) и контакт, которого пригласили в кабинет или который
    уже входил. Неприглашённому первым письмом должно прийти приглашение (ADR-0023 п. 3) — до него только колокольчик.
    Неверный адрес отсекается здесь, а не на передаче почте.
    """
    email = (contact.email or "").strip()
    if not email:
        return REASON_NO_EMAIL
    try:
        validate_email(email)
    except ValidationError:
        return REASON_INVALID_EMAIL
    if contact.pk in set(document_contact_ids) or contact.invited_at or contact.last_login_at:
        return None
    return REASON_NOT_INVITED


def choose_channel(
    kind: NoticeKind,
    contact: Contact,
    *,
    bot_reaches: bool,
    already_emailed: set[str],
    document_contact_ids: Iterable[int] = (),
) -> tuple[str, str]:
    """Внешний канал уведомления для контакта — один на событие (ADR-0023 п. 2) — и причина, если письма нет."""
    if not kind.important:
        return NoticeChannel.CABINET, ""

    pref = (contact.notification_settings or {}).get(kind.group, {}) if kind.group != "security" else {}
    email_enabled = pref.get("email", True)
    telegram_enabled = pref.get("telegram", True)

    if kind.bot_sends and bot_reaches and contact.telegram_user_id and telegram_enabled:
        return NoticeChannel.TELEGRAM, ""
    if _normalized(contact.email) in already_emailed:
        return NoticeChannel.SOURCE, ""
    if not email_enabled:
        return NoticeChannel.CABINET, REASON_DISABLED_BY_CONTACT
    reason = email_allowed(contact, document_contact_ids)
    if reason:
        return NoticeChannel.CABINET, reason
    return (NoticeChannel.EMAIL_DELAYED if kind.email_delay else NoticeChannel.EMAIL), ""


def crm_bot_reaches(company_id: int) -> bool:
    """События компании доходят до бота CRM, только если она сопоставлена клиенту CRM (иначе события нет)."""
    from integration.models import CrmClientMapping

    return CrmClientMapping.objects.filter(company_id=company_id).exists()


@dataclass(frozen=True)
class NoticePlan:
    """Решение по одному контакту: канал, причина (почему письма нет) и цель Telegram для вида безопасности."""

    contact: Contact
    channel: str
    reason: str
    wants_email: bool
    telegram_target: Optional[int]


def plan_notices(
    kind_code: str,
    *,
    company,
    bot_reaches: Optional[bool] = None,
    already_emailed: Iterable[str] = (),
    document_contact_ids: Iterable[int] = (),
    email_skip: Optional[dict[int, str]] = None,
    contact_ids: Optional[Iterable[int]] = None,
    cabinet_only: bool = False,
    important: Optional[bool] = None,
) -> list[NoticePlan]:
    """Кому и каким каналом уйдёт событие — без записи в базу. Тот же выбор делает `notify`, а окно «Клиент получит» (реестр
    автосообщений, OUT-A2) показывает его до нажатия: правила экрана нет, он читает решение сервера."""
    kind = KINDS[kind_code]
    if important is not None:  # один вид, разная важность события (отгрузка и доставка — письмом, OUT-C2)
        kind = replace(kind, important=important)
    if company is None or not company_has_cabinet_access(company.pk):
        return []
    if bot_reaches is None:
        bot_reaches = crm_bot_reaches(company.pk)
    emailed = {_normalized(email) for email in already_emailed if email}
    emailed.discard("")
    document_contacts = {pk for pk in document_contact_ids if pk}
    sent_now: set[str] = set()  # адреса, которым это событие уже выбрало письмо
    contacts = Contact.objects.filter(active_contact_q(), company_id=company.pk).order_by("pk")
    if contact_ids is not None:
        contacts = contacts.filter(pk__in=list(contact_ids))
    plans: list[NoticePlan] = []
    for contact in contacts:
        channel, reason = choose_channel(
            kind, contact, bot_reaches=bot_reaches, already_emailed=emailed, document_contact_ids=document_contacts
        )
        if cabinet_only:
            channel, reason = NoticeChannel.CABINET, "handed_over"
        elif channel in (NoticeChannel.EMAIL, NoticeChannel.EMAIL_DELAYED) and (email_skip or {}).get(contact.pk):
            channel, reason = NoticeChannel.CABINET, email_skip[contact.pk]
        if channel == NoticeChannel.EMAIL_DELAYED and _pending_delayed(contact, kind):
            # Уже ждёт письмо этого вида (несколько ответов менеджера подряд) — одно письмо на серию (Slack, Intercom)
            channel, reason = NoticeChannel.CABINET, "batched"
        address = _normalized(contact.email)
        if channel in (NoticeChannel.EMAIL, NoticeChannel.EMAIL_DELAYED):
            # Два контакта компании с одним адресом (регистр не важен) — одно письмо на адрес: следующему choose_channel
            # вернёт SOURCE, а причина — «тот же адрес»
            sent_now.add(address)
            emailed.add(address)
        elif channel == NoticeChannel.SOURCE and not reason and address in sent_now:
            reason = REASON_SAME_ADDRESS
        wants_email = channel in (NoticeChannel.EMAIL, NoticeChannel.EMAIL_DELAYED)
        telegram_target = None if cabinet_only else _security_telegram_target(kind, contact)
        if telegram_target is not None and not wants_email:
            channel = NoticeChannel.TELEGRAM
        plans.append(NoticePlan(contact, channel, reason, wants_email, telegram_target))
    return plans


def notify(
    kind_code: str,
    *,
    company,
    object_id: int,
    object_number: str = "",
    params: Optional[dict] = None,
    link: str,
    dedup: str,
    bot_reaches: Optional[bool] = None,
    already_emailed: Iterable[str] = (),
    document_contact_ids: Iterable[int] = (),
    email_skip: Optional[dict[int, str]] = None,
    contact_ids: Optional[Iterable[int]] = None,
    cabinet_only: bool = False,
    important: Optional[bool] = None,
) -> list[PortalNotice]:
    """Записать событие в ленту каждого действующего контакта компании и выбрать каждому внешний канал.

    Идемпотентно: повтор того же события (`dedup`) строк и писем не добавляет. Вызывать в транзакции изменения: откат —
    ни строк, ни писем (письма уходят после коммита). Компании, закрытой для кабинета, уведомлять некуда — пусто.
    `cabinet_only` — только колокольчик кабинета, без письма и Telegram (передача КП вне системы).
    `contact_ids` сужает получателей; вид с `all_channels` идёт и письмом, и в Telegram (`_request_security_telegram`).
    Выбор получателей и каналов — `plan_notices`, общий с окном «Клиент получит».
    """
    kind = KINDS[kind_code]
    text_params = {key: "" if value is None else str(value) for key, value in (params or {}).items()}
    now = timezone.now()
    created: list[PortalNotice] = []
    modules = company_access(company.pk)[1] if company is not None else []
    link = doors.door(kind_code, link, modules)
    plans = plan_notices(
        kind_code,
        company=company,
        bot_reaches=bot_reaches,
        already_emailed=already_emailed,
        document_contact_ids=document_contact_ids,
        email_skip=email_skip,
        contact_ids=contact_ids,
        cabinet_only=cabinet_only,
        important=important,
    )
    for plan in plans:
        contact, channel, reason, wants_email = plan.contact, plan.channel, plan.reason, plan.wants_email
        notice, was_created = PortalNotice.objects.get_or_create(
            contact=contact,
            dedup_key=f"{kind.code}:{dedup}"[:200],
            defaults={
                "company_id": company.pk,
                "kind": kind.code,
                "group": kind.group,
                "object_type": kind.object_type,
                "object_id": int(object_id),
                "object_number": (object_number or "")[:100],
                "action": kind.action,
                "text_key": kind.code,
                "params": text_params,
                "link": link,
                "channel": channel,
                "email_state": NoticeEmailState.PENDING if wants_email else NoticeEmailState.NONE,
                "email_due_at": (now + (kind.email_delay or timedelta(0))) if wants_email else None,
                "email_reason": reason,
            },
        )
        if was_created:
            created.append(notice)
            if plan.telegram_target is not None:
                _request_security_telegram(contact, plan.telegram_target, kind.code, modules)
    immediate = [n.pk for n in created if n.channel == NoticeChannel.EMAIL]
    if immediate:
        transaction.on_commit(lambda: _enqueue_emails(immediate))
    return created


def _security_telegram_target(kind: NoticeKind, contact: Contact) -> Optional[int]:
    """Контакт в CRM для сообщения бота: вид безопасности, привязанный Telegram и сопоставление; иначе `None`."""
    if not kind.all_channels or not contact.telegram_user_id:
        return None
    from integration.models import CrmContactMapping

    return CrmContactMapping.objects.filter(contact=contact).values_list("crm_contact_id", flat=True).first()


@transaction.atomic
def _request_security_telegram(contact: Contact, crm_contact_id: int, kind_code: str, modules: Iterable[str]) -> None:
    """ERP в Telegram не пишет: запрос боту CRM в outbox транзакции уведомления (откат — без сообщения)."""
    from integration.services import events

    if kind_code == doors.NEW_DEVICE_KIND:
        events.publish_contact_new_device_notice_requested(
            contact, crm_contact_id, doors.security_place(modules, contact.is_admin)
        )
    else:
        events.publish_contact_security_notice_requested(contact, crm_contact_id, kind_code)


def _pending_delayed(contact, kind: NoticeKind) -> bool:
    return PortalNotice.objects.filter(contact=contact, kind=kind.code, email_state=NoticeEmailState.PENDING).exists()


def _enqueue_emails(notice_ids: list[int]) -> None:
    from portal.tasks import send_notice_email

    for notice_id in notice_ids:
        try:
            send_notice_email.delay(notice_id)
        except (
            Exception
        ):  # noqa: BLE001 — брокер лёг: письмо дошлёт сборщик `send_due_notice_emails`, операция не падает
            logger.exception("portal notice #%s: письмо не поставлено в очередь, дошлёт сборщик", notice_id)


# ── Лента контакта ──────────────────────────────────────────────────────────────────────────────────────────────────


def contact_notices(contact, company, modules: Iterable[str]):
    """Уведомления контакта сессии в её компании, видимые её модулям."""
    return PortalNotice.objects.filter(contact=contact, company=company, kind__in=visible_kinds(modules))


def unread_count(contact, company, modules: Iterable[str]) -> int:
    return contact_notices(contact, company, modules).filter(read_at__isnull=True).count()


def page(contact, company, modules: Iterable[str], *, before_id: Optional[int], limit: int) -> tuple[list, bool]:
    """Страница ленты по убыванию `id`; второе — есть ли более ранние."""
    rows = contact_notices(contact, company, modules)
    if before_id:
        rows = rows.filter(pk__lt=before_id)
    items = list(rows.order_by("-pk")[: limit + 1])
    return items[:limit], len(items) > limit


def mark_read(contact, company, modules: Iterable[str], *, ids: Optional[list[int]] = None, all: bool = False) -> int:
    """Прочитать свои уведомления (по `ids` или все видимые); чужие `id` не трогаются. Прочтение гасит отложенное письмо.

    Возвращает число непрочитанных после отметки.
    """
    rows = contact_notices(contact, company, modules).filter(read_at__isnull=True)
    if not all:
        rows = rows.filter(pk__in=list(ids or []))
    now = timezone.now()
    with transaction.atomic():
        rows.filter(email_state=NoticeEmailState.PENDING).update(
            email_state=NoticeEmailState.CANCELLED, email_reason="read"
        )
        rows.update(read_at=now)
    return unread_count(contact, company, modules)


def mark_backlog_read(contact, before) -> int:
    """Первый вход контакта: уведомления, созданные до приглашения (`before`), помечаются прочитанными.

    Строки остаются в ленте — исчезает только «19 непрочитанных» у человека, который только что пришёл; новее приглашения
    (то, что случилось, пока он шёл по ссылке) остаётся непрочитанным. Отложенное письмо по прочитанному гасится."""
    rows = PortalNotice.objects.filter(contact=contact, read_at__isnull=True, created_at__lte=before)
    with transaction.atomic():
        rows.filter(email_state=NoticeEmailState.PENDING).update(
            email_state=NoticeEmailState.CANCELLED, email_reason="read"
        )
        return rows.update(read_at=timezone.now())


# ── Письмо по уведомлению ───────────────────────────────────────────────────────────────────────────────────────────


def cabinet_url() -> str:
    return getattr(settings, "CABINET_URL", "http://cabinet.localhost").rstrip("/")


#: Якорь раздела «Уведомления» профиля (NOTIFY-1) — подвал писем контрагенту.
NOTIFICATION_SETTINGS_PATH = "/profile#notifications"


def contact_was_present(notice: PortalNotice) -> bool:
    """Контакт был в кабинете после уведомления — письмо об ответе менеджера не нужно (ADR-0023 п. 2).

    Присутствие — вход в кабинет (`Contact.last_login_at`) или опрос ленты чата (`PortalChatReader.last_seen_at`, CHAT-1)
    позже уведомления.
    """
    from ..models import PortalChatReader

    last_login = notice.contact.last_login_at
    if last_login and last_login >= notice.created_at:
        return True
    return PortalChatReader.objects.filter(
        company_id=notice.company_id, contact_id=notice.contact_id, last_seen_at__gte=notice.created_at
    ).exists()


def _read_in_chat(notice: PortalNotice) -> bool:
    """Контакт прочитал ленту чата до этого ответа (отметка CHAT-1 `last_read_id`) — письмо не нужно."""
    from ..models import PortalChatReader

    return PortalChatReader.objects.filter(
        company_id=notice.company_id, contact_id=notice.contact_id, last_read_id__gte=notice.object_id
    ).exists()


#: «Контакт сейчас в кабинете»: смотрел ленту чата не раньше этого (опрос — раз в 10 с, отметка — не чаще 30 с).
PRESENT_WINDOW = timedelta(seconds=90)


def present_contacts(company_id: int, now=None) -> set[int]:
    """Контакты компании, которые сейчас в чате кабинета: им об ответе менеджера — только колокольчик и лента."""
    from ..models import PortalChatReader

    since = (now or timezone.now()) - PRESENT_WINDOW
    return set(
        PortalChatReader.objects.filter(company_id=company_id, last_seen_at__gte=since).values_list(
            "contact_id", flat=True
        )
    )


def mark_chat_read(company, contact, last_message_id: int) -> None:
    """Прочтение в чате (CHAT-1, `POST /messages/read`): уведомления «ответ менеджера» до этого сообщения прочитаны,
    отложенные письма по ним отменены — так же, как прочтение в колокольчике."""
    rows = PortalNotice.objects.filter(
        contact=contact,
        company=company,
        kind="manager_replied",
        object_id__lte=last_message_id,
        read_at__isnull=True,
    )
    with transaction.atomic():
        rows.filter(email_state=NoticeEmailState.PENDING).update(
            email_state=NoticeEmailState.CANCELLED, email_reason="read_in_chat"
        )
        rows.update(read_at=timezone.now())


def deliver_email(notice_id: int) -> str:
    """Отправить письмо по уведомлению, если оно ещё нужно. Идемпотентно: строка блокируется, отправленное не повторяется.

    Итог: `sent`; `cancelled` (прочитано, контакт заходил, адреса нет, кабинет закрыт); `retry` (почта не приняла письмо —
    повтор после паузы `EMAIL_RETRY_DELAYS`); `failed` (попытки исчерпаны — строка больше не берётся, причина в
    `email_reason`); `not_due` (рано); `skipped` (нечего отправлять — уже отправлено, отменено или не отправлено).
    """
    from notifications.emails import send_templated_email
    from notifications.models import EmailLog

    now = timezone.now()
    with transaction.atomic():
        notice = (
            PortalNotice.objects.select_for_update(of=("self",))
            .select_related("contact", "company")
            .filter(pk=notice_id, email_state=NoticeEmailState.PENDING)
            .first()
        )
        if notice is None:
            return "skipped"
        if notice.email_due_at and notice.email_due_at > now:
            return "not_due"
        contact = notice.contact
        reason = None
        if notice.read_at is not None:
            reason = "read"
        elif notice.kind == "manager_replied" and _read_in_chat(notice):
            reason = "read_in_chat"
        elif KINDS[notice.kind].email_delay and contact_was_present(notice):
            reason = "present"
        elif contact.archived_at is not None or contact.company_id != notice.company_id:
            reason = "no_recipient"
        elif not company_has_cabinet_access(notice.company_id):
            reason = "no_cabinet"
        else:
            reason = email_allowed(contact, (contact.pk,))  # адрес мог смениться после уведомления
        if reason:
            notice.email_state = NoticeEmailState.CANCELLED
            notice.email_reason = reason
            notice.save(update_fields=["email_state", "email_reason"])
            logger.info("portal notice #%s: письмо отменено (%s)", notice.pk, reason)
            return "cancelled"
        if notice.kind in partner_letters.KIND_BY_NOTICE:
            # ДК-5: запрос цены и заказ поставщику — письмо с PDF и личной ссылкой контакта, а не общее «откройте кабинет»
            log = partner_letters.send_letter(notice)
            if log is None:
                notice.email_state = NoticeEmailState.CANCELLED
                notice.email_reason = "no_document"
                notice.save(update_fields=["email_state", "email_reason"])
                return "cancelled"
        else:
            log = send_templated_email(
                "portal_notice",
                email_context(notice),
                to=[contact.email],
                language=contact.language,
                purpose=f"portal_notice.{notice.kind}",
                fail_silently=True,  # сбой передачи — попытка строки, а не исключение: сборщик идёт дальше
                **_document_reply(notice),
            )
        if log is not None and log.status == EmailLog.STATUS_FAILED:
            result = _attempt_failed(notice, log.error or "send_failed", now)
            if result == "failed":
                _report_delivery_failure(notice)
            return result
        notice.email_state = NoticeEmailState.SENT
        notice.email_sent_at = now
        notice.email_attempts += 1
        notice.email_reason = ""
        notice.save(update_fields=["email_state", "email_sent_at", "email_attempts", "email_reason"])
    from . import auto_messages

    auto_messages.record_notice_email(notice)  # OUT-A2: исполнитель сделки видит ушедшее письмо в журнале проекта
    return "sent"


#: Виды уведомлений о документе (КП, счёт, акт, договор): письмо контрагенту — ответ исполнителю заявки и в общий ящик.
_DOCUMENT_OBJECTS = {"quote": "Quote", "invoice": "Invoice", "act": "Act", "contract": "Contract"}


#: the shipment / delivery message (OUT-C2); its object is the deal, not a CRM document
_DELIVERY_STATUS_KIND = "delivery_status_changed"


def _report_delivery_failure(notice: PortalNotice) -> None:
    """Письмо об отгрузке или доставке не ушло после всех попыток — исполнителю «Не дошло», как о документе (OUT-D)."""
    if notice.kind != _DELIVERY_STATUS_KIND:
        return
    from notifications import mail_failure

    mail_failure.notify_sender("delivery", str(notice.object_id), [notice.contact.email], "mail_not_accepted")


def _document_reply(notice: PortalNotice) -> dict:
    """`reply_to` и пометка объекта (`ref`) для письма о документе и о поставке; остальные уведомления — без них."""
    if notice.kind == _DELIVERY_STATUS_KIND:
        from sales.models import Deal

        from crm.services.request_executor import reply_to_for

        deal = Deal.objects.filter(pk=notice.object_id).first()
        # по `ref` отказ почты доходит до исполнителя сделки (`notifications.mail_failure`, вид `delivery`)
        return {"reply_to": reply_to_for(deal), "ref": ("delivery", notice.object_id)}
    model = _DOCUMENT_OBJECTS.get(KINDS[notice.kind].object_type)
    if model is None:
        return {}
    from crm import models as crm_models
    from crm.services.request_executor import reply_to_for

    document = getattr(crm_models, model).objects.select_related("deal").filter(pk=notice.object_id).first()
    return {
        "reply_to": reply_to_for(getattr(document, "deal", None)),
        # почтовый сервис CRM по `ref` узнаёт письмо документа; вида `portal_notice` в отказах почты нет — сбой не адресуется
        "ref": ("portal_notice", notice.pk),
    }


def _attempt_failed(notice: PortalNotice, error: str, now) -> str:
    """Неудачная попытка: пауза перед повтором или, когда попытки исчерпаны, конечное `failed` с причиной."""
    notice.email_attempts += 1
    notice.email_reason = str(error)[:255]
    if notice.email_attempts >= MAX_EMAIL_ATTEMPTS:
        notice.email_state = NoticeEmailState.FAILED
        logger.warning(
            "portal notice #%s: письмо не отправлено, попытки исчерпаны (%s)", notice.pk, notice.email_reason
        )
        result = "failed"
    else:
        notice.email_due_at = now + EMAIL_RETRY_DELAYS[notice.email_attempts - 1]
        logger.warning("portal notice #%s: письмо не принято, повтор в %s", notice.pk, notice.email_due_at)
        result = "retry"
    notice.save(update_fields=["email_attempts", "email_reason", "email_state", "email_due_at"])
    return result


def _record_crash(notice_id: int, error: Exception) -> str:
    """Непредвиденный сбой строки (база, шаблон): попытка засчитывается отдельной транзакцией, сборщик не встаёт."""
    with transaction.atomic():
        notice = (
            PortalNotice.objects.select_for_update(of=("self",))
            .filter(pk=notice_id, email_state=NoticeEmailState.PENDING)
            .first()
        )
        if notice is None:
            return "skipped"
        # Только имя класса: текст исключения может нести адрес, данные письма или секрет — в базу и журнал он не идёт.
        return _attempt_failed(notice, error.__class__.__name__, timezone.now())


def _email_money(amount: Optional[str], currency: Optional[str]) -> str:
    """Сумма письма — тем же форматом, что в PDF и письме КП (разряды неразрывным пробелом, код валюты)."""
    if not amount:
        return ""
    from crm.templatetags.document_format import money

    return money(Decimal(amount), currency or BASE_CURRENCY)


def _email_date(value: Optional[str]) -> str:
    """ISO-дата параметра → ДД.ММ.ГГГГ, как в письмах ERP; пусто — пусто."""
    if not value:
        return ""
    try:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    except ValueError:
        return value


def email_context(notice: PortalNotice) -> dict:
    """Контекст шаблона `portal_notice`: вид, параметры текста, ссылка на объект и на настройки уведомлений."""
    from parties.models import Company

    from notifications.emails import email_brand

    from .access import _own_company_id

    base = cabinet_url()
    own_id = _own_company_id()
    # Бренд письма — своя компания (продавец), как в письмах КП; не настроена — заголовок платформы.
    seller = Company.objects.filter(pk=own_id).first() if own_id else None
    params = notice.params or {}
    modules = company_access(notice.company_id)[1]
    return {
        "kind": notice.kind,
        "place": doors.security_place(modules, notice.contact.is_admin),
        "contact_name": notice.contact.name,
        "company_name": notice.company.name,
        "number": params.get("number") or notice.object_number,
        "amount": _email_money(params.get("amount"), params.get("currency")),
        "due_date": _email_date(params.get("due_date")),
        "deal": params.get("deal", ""),
        "stage": params.get("stage", ""),
        "eta": _email_date(params.get("eta")),
        "previous_eta": _email_date(params.get("previous_eta")),
        "reason": params.get("reason", ""),
        "reminder": bool(params.get("reminder")),
        "name": params.get("name", ""),
        "device": params.get("device", ""),
        "until": _email_date(params.get("until")),
        "count": params.get("count", ""),
        "open_url": f"{base}{doors.door(notice.kind, notice.link, modules)}",
        "settings_url": f"{base}{NOTIFICATION_SETTINGS_PATH}",
        **email_brand(seller),
    }


def send_due_emails(limit: int = 200) -> dict:
    """Сборщик: письма, чей срок наступил (отложенные, повторы после сбоя и не поставленные в очередь после коммита).

    Сбой одной строки не останавливает остальные: попытка засчитывается строке (пауза, затем `failed`), цикл идёт дальше.
    """
    due = list(
        PortalNotice.objects.filter(email_state=NoticeEmailState.PENDING, email_due_at__lte=timezone.now())
        .order_by("email_due_at", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    result = {"sent": 0, "cancelled": 0, "skipped": 0, "not_due": 0, "retry": 0, "failed": 0}
    for notice_id in due:
        try:
            outcome = deliver_email(notice_id)
        except SoftTimeLimitExceeded:
            raise  # время задачи вышло — не сбой строки: попытку не засчитываем, остальное доберёт следующий запуск
        except Exception as error:  # noqa: BLE001 — сбой строки не должен вечно держать очередь писем всех компаний
            logger.error("portal notice #%s: сбой отправки письма (%s)", notice_id, error.__class__.__name__)
            outcome = _record_crash(notice_id, error)
        result[outcome] += 1
    return result
