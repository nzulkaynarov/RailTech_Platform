"""Реестр автоматических сообщений контрагенту и «Клиент получит» (OUT-A2, программа OUTBOX; DECISIONS 2026-12-16).

Правило владельца: контрагенту ничего не приходит «сюрпризом».

* **Реестр** (`REGISTRY`) — одно место, где перечислено всё, что система шлёт контрагенту сама, без отдельного окна
  «Отправка»: что запускает, кому, каким каналом, где лежит текст, включено ли по умолчанию. Внутренние решения —
  передача обращения, взятие коллегой, визы, возврат боту — контрагенту не сообщаются и в реестре быть не могут
  (`test_auto_messages.test_registry_has_no_internal_decisions`). Каждый вид уведомлений кабинета (`notices.KINDS`) обязан
  иметь строку (тест сверяет оба перечня).
* **Описание действия** (`describe_*`) — то, что экран показывает ДО нажатия: «Клиент получит: …». Правила у экрана нет:
  получателей и каналы выбирает тот же код, которым событие уходит на самом деле — `notices.plan_notices` (через
  `notice_sources.previewing`) и `doc_links.deal_recipients` для писем с PDF; заголовок — те же шаблоны писем.
* **Журнал** (`record_sent`) — каждое отправленное автоматически письмо записывается в журнал проекта: исполнитель
  сделки видит, что и кому ушло (`project.client_message_sent`).

Сообщения по таймеру (напоминания контрагенту) — настройка компании и по умолчанию выключены (`AutoMessage.setting`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Optional

from django.template.loader import render_to_string
from django.utils import translation
from portal import projections
from portal.models import NoticeChannel

from crm.constants import FulfillmentStatusCode
from crm.models import Fulfillment

from . import notice_sources, notices

logger = logging.getLogger(__name__)

TRIGGER_ACTION = "action"  # сотрудник нажал кнопку действия над документом
TRIGGER_EVENT = "event"  # событие процесса (поставка, ответ партнёра, решение по карточке)
TRIGGER_TIMER = "timer"  # расписание: напоминание или автопродление
TRIGGER_REQUEST = "request"  # сам получатель попросил: код входа, ссылка для входа

CHANNEL_EMAIL = "email"
CHANNEL_TELEGRAM = "telegram"
CHANNEL_CABINET = "cabinet"
#: Бот CRM пишет по событию шины, но есть ли у получателя связь с мессенджером, ERP не знает: «если клиент подключён».
CHANNEL_TELEGRAM_IF_CONNECTED = "telegram_if_connected"

#: Событие журнала проекта: автоматическое письмо ушло контрагенту.
JOURNAL_EVENT = "project.client_message_sent"
FAILED_EVENT = "project.client_message_failed"


@dataclass(frozen=True)
class AutoMessage:
    code: str
    #: Что запускает сообщение (словами для сотрудника).
    trigger: str
    trigger_kind: str
    #: Кому: роль получателя.
    recipient: str
    channels: tuple[str, ...]
    #: Где лежит текст: шаблон письма и вид (заголовок и тело — `emails/_portal_notice_*.txt` по `kind`, письмо с PDF —
    #: `emails/document_link_sent*.txt`).
    template: str
    default_on: bool = True
    #: Настройка компании (`CompanySettings.<имя>`), которая включает или выключает сообщение; `None` — переключателя нет.
    setting: Optional[str] = None
    #: Событие шины, по которому бот CRM сам пишет контрагенту (`events.BOT_EVENT_GROUPS`); пусто — бот не пишет.
    bot_event: str = ""
    #: Шаблоны писем, которыми сообщение уходит напрямую (`send_templated_email`), — для проверки полноты реестра.
    templates: tuple[str, ...] = ()
    #: Дополнительные запуски того же сообщения (например, кнопка и таймер).
    extra_triggers: tuple[str, ...] = ()

    @property
    def triggers(self) -> tuple[str, ...]:
        return (self.trigger_kind, *self.extra_triggers)


_NOTICE = "emails/_portal_notice_{part}.txt#"
_LETTER = "emails/document_link_sent.txt#"
_EMAIL_CABINET = (CHANNEL_EMAIL, CHANNEL_CABINET)
_ALL = (CHANNEL_EMAIL, CHANNEL_TELEGRAM, CHANNEL_CABINET)
_DOC_LETTER = (CHANNEL_EMAIL, CHANNEL_TELEGRAM)
_BUYER = "контакты клиента по сделке"
_PARTNER = "контакт партнёра, выбранный сотрудником"
_PARTNER_ACT = "контакты партнёра с правом действовать, если ему открыт «Мои товары» (только письмо, колокольчика нет)"

#: Единый реестр: код — вид уведомления кабинета (`notices.KINDS`) либо письмо с документом (`letter.*`).
REGISTRY: dict[str, AutoMessage] = {
    m.code: m
    for m in (
        AutoMessage(
            "quote_sent",
            "«Отправить КП» в окне «Отправка»",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "quote_sent",
            bot_event="quote.sent",
        ),
        AutoMessage(
            "invoice_issued",
            "«Отправить счёт» в окне «Отправка»",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "invoice_issued",
            bot_event="invoice.issued",
        ),
        AutoMessage(
            "invoice_paid",
            "Платёж, закрывший счёт, записан",
            TRIGGER_EVENT,
            _BUYER,
            _ALL,
            _NOTICE + "invoice_paid",
            bot_event="invoice.paid",
        ),
        AutoMessage(
            "payment_overdue",
            "Срок оплаты счёта прошёл (ежедневно 10:00)",
            TRIGGER_TIMER,
            _BUYER,
            _EMAIL_CABINET,
            _NOTICE + "payment_overdue",
            default_on=False,
            setting="remind_overdue_invoices",
        ),
        AutoMessage(
            "act_issued",
            "Акт в окне «Отправка»: отправка и «Напомнить»",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "act_issued",
            bot_event="act.issued",
        ),
        AutoMessage(
            "delivery_status_changed",
            "Отгрузка со склада, отметка «В пути» или «Доставлено»",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "delivery_status_changed",
            bot_event="delivery.status_changed",
        ),
        AutoMessage(
            "delivery_eta_changed",
            "Изменён ожидаемый срок поставки",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "delivery_eta_changed",
            bot_event="delivery.eta_changed",
        ),
        AutoMessage(
            "manager_replied",
            "Сотрудник ответил клиенту в чате Кабинета (письмо — через 10 минут, если не прочитано)",
            TRIGGER_ACTION,
            "контакты клиента",
            _EMAIL_CABINET,
            _NOTICE + "manager_replied",
        ),
        AutoMessage(
            "partner_card_returned",
            "Карточка партнёра возвращена на доработку",
            TRIGGER_ACTION,
            _PARTNER_ACT,
            (CHANNEL_EMAIL,),
            "emails/partner_card_returned.txt",
            templates=("partner_card_returned",),
        ),
        AutoMessage(
            "partner_card_published",
            "Карточка партнёра опубликована",
            TRIGGER_ACTION,
            _PARTNER_ACT,
            (CHANNEL_EMAIL,),
            "emails/partner_card_published.txt",
            templates=("partner_card_published",),
        ),
        AutoMessage(
            "partner_order_sent",
            "«Отправить заказ» поставщику",
            TRIGGER_ACTION,
            _PARTNER,
            _EMAIL_CABINET,
            _NOTICE + "partner_order_sent",
        ),
        AutoMessage(
            "partner_rfq_sent",
            "«Запросить цену» у поставщика",
            TRIGGER_ACTION,
            _PARTNER,
            _EMAIL_CABINET,
            _NOTICE + "partner_rfq_sent",
        ),
        AutoMessage(
            "partner_goods_received",
            "Склад принял поставку по заказу",
            TRIGGER_EVENT,
            "контакты поставщика",
            (CHANNEL_CABINET,),
            _NOTICE + "partner_goods_received",
            # «Клиенту уйдёт» стоит у кнопки, после которой событие наступает
            extra_triggers=(TRIGGER_ACTION,),
        ),
        AutoMessage(
            "bank_requisites_changed",
            "Сотрудник подтвердил смену банковских реквизитов",
            TRIGGER_ACTION,
            "администраторы и основной контакт компании",
            _ALL,
            _NOTICE + "bank_requisites_changed",
        ),
        AutoMessage(
            "bank_requisites_change_requested",
            "Контакт подал запрос на смену банковских реквизитов",
            TRIGGER_EVENT,
            "администраторы и основной контакт компании",
            _ALL,
            _NOTICE + "bank_requisites_change_requested",
        ),
        AutoMessage(
            "bank_requisites_change_rejected",
            "Сотрудник отклонил смену банковских реквизитов",
            TRIGGER_ACTION,
            "администраторы и основной контакт компании",
            _ALL,
            _NOTICE + "bank_requisites_change_rejected",
        ),
        AutoMessage(
            "contract_renewed",
            "Договор продлён сам по сроку (ежедневно 06:00, по настройке) или кнопкой «Продлить по соглашению»",
            TRIGGER_TIMER,
            _BUYER,
            _EMAIL_CABINET,
            _NOTICE + "contract_renewed",
            default_on=False,
            setting="notify_contract_renewal",
            extra_triggers=(TRIGGER_ACTION,),
        ),
        AutoMessage(
            "contract_renewal_declined",
            "«Отказаться от продления»",
            TRIGGER_ACTION,
            _BUYER,
            _EMAIL_CABINET,
            _NOTICE + "contract_renewal_declined",
        ),
        AutoMessage(
            "contract_remark_answered",
            "Директор отвечает на замечания клиента своей редакцией",
            TRIGGER_ACTION,
            _BUYER,
            _EMAIL_CABINET,
            _NOTICE + "contract_remark_answered",
        ),
        AutoMessage(
            "contract_awaiting_signature",
            "Директор принимает редакцию клиента",
            TRIGGER_ACTION,
            _BUYER,
            _EMAIL_CABINET,
            _NOTICE + "contract_awaiting_signature",
        ),
        AutoMessage(
            "contract_sent",
            "Договор отправлен клиенту на согласование",
            TRIGGER_ACTION,
            _BUYER,
            (CHANNEL_CABINET,),
            _NOTICE + "contract_sent",
        ),
        AutoMessage(
            "contract_your_signature",
            "Наша подпись стоит под согласованной редакцией: договор ждёт подписи клиента",
            TRIGGER_EVENT,
            _BUYER,
            (CHANNEL_CABINET,),
            _NOTICE + "contract_your_signature",
            # «Клиенту уйдёт» стоит у кнопки, после которой событие наступает
            extra_triggers=(TRIGGER_ACTION,),
        ),
        AutoMessage(
            "contract_signed",
            "Договор отмечен подписанным обеими сторонами",
            TRIGGER_ACTION,
            _BUYER,
            (CHANNEL_CABINET,),
            _NOTICE + "contract_signed",
        ),
        AutoMessage(
            "new_device_login",
            "Вход в Кабинет с нового устройства",
            TRIGGER_EVENT,
            "администраторы и основной контакт компании",
            _ALL,
            _NOTICE + "new_device_login",
        ),
        # Письма с PDF и личной ссылкой в Кабинет (ДК-3): уходят вместе с уведомлением, второго письма нет.
        AutoMessage(
            "letter.invoice",
            "«Отправить счёт» в окне «Отправка»",
            TRIGGER_ACTION,
            _BUYER,
            _DOC_LETTER,
            _LETTER + "invoice",
            templates=("document_link_sent",),
        ),
        AutoMessage(
            "letter.invoice_reminder",
            "Срок оплаты счёта прошёл (ежедневно 10:00)",
            TRIGGER_TIMER,
            _BUYER,
            _DOC_LETTER,
            _LETTER + "invoice_reminder",
            default_on=False,
            setting="remind_overdue_invoices",
        ),
        AutoMessage(
            "letter.act",
            "Акт в окне «Отправка»: отправка и «Напомнить»",
            TRIGGER_ACTION,
            _BUYER,
            _DOC_LETTER,
            _LETTER + "act",
            templates=("document_link_sent",),
        ),
        AutoMessage(
            "letter.contract",
            "«Отправить клиенту», наша подпись при автоотправке, новая редакция",
            TRIGGER_ACTION,
            _BUYER,
            _DOC_LETTER,
            _LETTER + "contract",
            templates=("document_link_sent",),
        ),
        AutoMessage(
            "letter.supplier_order",
            "«Отправить заказ» поставщику",
            TRIGGER_ACTION,
            _PARTNER,
            (CHANNEL_EMAIL,),
            "emails/supplier_order.txt",
            templates=("supplier_order",),
        ),
        AutoMessage(
            "letter.price_request",
            "«Запросить цену» у поставщика",
            TRIGGER_ACTION,
            _PARTNER,
            (CHANNEL_EMAIL,),
            "emails/price_request.txt",
            templates=("price_request",),
        ),
        # Письма, которые уходят из окна «Отправка» или по запросу самого получателя: окно показывает письмо заранее,
        # запрошенный код не сюрприз. Строки нужны, чтобы каждая прямая отправка контрагенту была в реестре.
        AutoMessage(
            "letter.quote",
            "«Отправить КП» в окне «Отправка» (письмо видно в окне заранее)",
            TRIGGER_ACTION,
            _BUYER,
            _DOC_LETTER,
            "emails/quote_sent.txt",
            templates=("quote_sent",),
        ),
        AutoMessage(
            "letter.generated_document",
            "«Отправить» документ из окна «Отправка» (письмо видно в окне заранее)",
            TRIGGER_ACTION,
            _BUYER,
            (CHANNEL_EMAIL,),
            "emails/generated_document.txt",
            templates=("generated_document",),
        ),
        AutoMessage(
            "letter.partner_document",
            "«Отправить» документ партнёру (заказ, запрос цены) со страницы документа",
            TRIGGER_ACTION,
            _PARTNER,
            (CHANNEL_EMAIL,),
            "emails/partner_document_sent.txt",
            templates=("partner_document_sent",),
        ),
        AutoMessage(
            "portal_invitation",
            "«Пригласить в Кабинет» у контакта",
            TRIGGER_ACTION,
            "приглашаемый контакт",
            (CHANNEL_EMAIL, CHANNEL_TELEGRAM),
            "emails/portal_invitation.txt",
            templates=("portal_invitation",),
        ),
        AutoMessage(
            "quote_accepted_contact",
            "Контакт клиента принял КП на странице предложения: письмо «что дальше»",
            TRIGGER_EVENT,
            "контакт клиента, принявший КП",
            (CHANNEL_EMAIL,),
            "emails/quote_accepted_contact.txt",
            templates=("quote_accepted_contact",),
        ),
        AutoMessage(
            "request.quote_acceptance_code",
            "Контакт запросил код подтверждения КП",
            TRIGGER_REQUEST,
            "контакт, запросивший код",
            (CHANNEL_EMAIL, CHANNEL_TELEGRAM),
            "emails/quote_acceptance_code.txt",
            templates=("quote_acceptance_code",),
        ),
        AutoMessage(
            "request.document_link_code",
            "Контакт запросил код входа по ссылке документа",
            TRIGGER_REQUEST,
            "контакт, запросивший код",
            (CHANNEL_EMAIL, CHANNEL_TELEGRAM),
            "emails/document_link_code.txt",
            templates=("document_link_code",),
        ),
        AutoMessage(
            "request.magic_link",
            "Контакт запросил ссылку для входа в Кабинет",
            TRIGGER_REQUEST,
            "контакт, запросивший ссылку",
            (CHANNEL_EMAIL,),
            "emails/portal_magic_link.txt",
            templates=("portal_magic_link",),
        ),
    )
}

#: Действие экрана → вид сообщения, которое после него уходит. Экран показывает строку по ключу действия.
ACTION_MESSAGES: dict[str, str] = {
    "send_invoice": "invoice_issued",
    "issue_act": "act_issued",
    "mark_in_transit": "delivery_status_changed",
    "mark_delivery": "delivery_status_changed",
    "ship_from_stock": "delivery_status_changed",
    "change_delivery_term": "delivery_eta_changed",
    "send_contract": "letter.contract",
    "sign_contract": "letter.contract",
    "decline_renewal": "contract_renewal_declined",
    "renew_by_agreement": "contract_renewed",
    "remark_accept": "contract_awaiting_signature",
    "remark_vote": "contract_awaiting_signature",
    "remark_answer": "contract_remark_answered",
    "client_agreed": "contract_your_signature",
    "remark_sign": "contract_your_signature",
    "request_signing": "contract_your_signature",
    "record_original": "contract_signed",
    "publish_card": "partner_card_published",
    "receive_goods": "partner_goods_received",
}


def timer_messages() -> list[AutoMessage]:
    return [m for m in REGISTRY.values() if TRIGGER_TIMER in m.triggers]


# ── Описание «Клиент получит» ─────────────────────────────────────────────────────────────────────────────────────────


def _channel_word(channel: str) -> Optional[str]:
    if channel in (NoticeChannel.EMAIL, NoticeChannel.EMAIL_DELAYED):
        return CHANNEL_EMAIL
    if channel == NoticeChannel.TELEGRAM:
        return CHANNEL_TELEGRAM
    if channel in (NoticeChannel.CABINET,):
        return CHANNEL_CABINET
    return None  # SOURCE: письмо уже ушло процессом документа — второго нет


def _render(template: str, context: dict) -> str:
    with translation.override("ru"):
        return " ".join(render_to_string(template, context).split())


def _notice_title(kind: str, params: dict, number: str) -> str:
    return _render(
        "emails/_portal_notice_title.txt",
        {
            "kind": kind,
            "number": params.get("number") or number,
            "deal": params.get("deal", ""),
            "stage": params.get("stage", ""),
            "reminder": bool(params.get("reminder")),
        },
    )


def _letter_title(kind: str, doc, *, reminder: bool = False) -> str:
    from portal.services.doc_link_kinds import spec_of

    spec = spec_of(kind)
    number = spec.number(doc) or ""
    title = _render(
        "emails/document_link_sent_subject.txt",
        {"kind": kind, "number": number, "reminder": reminder, "seller_name": spec.seller_name(doc)},
    )
    # Акта ещё нет (описание перед «Выставить акт»): номер появится при выпуске, «№» без номера не пишем.
    return title if number else title.replace("№ ", "", 1)


class _Rows:
    """Получатели по адресу (письмо) или контакту (колокольчик, Telegram): один человек — одна строка с каналами."""

    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}

    def add(self, key: str, name: str, address: str, channel: Optional[str]) -> None:
        if channel is None:
            return
        row = self._rows.setdefault(key, {"name": name or address, "address": address or "", "channels": []})
        if not row["name"]:
            row["name"] = name or address
        if channel not in row["channels"]:
            row["channels"].append(channel)

    def rows(self) -> list[dict]:
        return list(self._rows.values())


def _key(address: str, contact_id: Optional[int] = None) -> str:
    return (address or "").strip().lower() or f"contact:{contact_id}"


def _bot_channel(contact, bot_event: str) -> Optional[str]:
    """Что бот CRM сделает по событию шины для этого контакта: пишет (`telegram`), не пишет — контакт отключил группу
    событий или события нет, либо ERP не знает, подключён ли клиент (`telegram_if_connected`). Отбор — как у
    `events.publish_event` (`telegram_muted_user_ids`)."""
    from integration.services import events

    group = events.BOT_EVENT_GROUPS.get(bot_event)
    if group is None:
        return None
    if ((contact.notification_settings or {}).get(group) or {}).get("telegram") is False:
        return None
    return CHANNEL_TELEGRAM if contact.telegram_user_id else CHANNEL_TELEGRAM_IF_CONNECTED


def _build(
    code: str,
    title: str,
    *,
    letters: Iterable[tuple[str, str]] = (),
    messenger_letters: Iterable[str] = (),
    planned: Iterable[notice_sources.PlannedNotice] = (),
    attachment: bool = False,
    bot_event_muted: bool = False,
    reach: Optional[Callable[[dict[str, dict]], tuple[list[dict], list[dict]]]] = None,
) -> dict:
    """Строки получателей по тем каналам, которыми сообщение уходит на самом деле: письмо, ссылка в мессенджер
    (`send_link_telegram`), уведомление Кабинета, сообщение бота CRM по событию шины."""
    rows = _Rows()
    messenger = {address.strip().lower() for address in messenger_letters}
    for email, name in letters:
        rows.add(_key(email), name, email, CHANNEL_EMAIL)
        if email.strip().lower() in messenger:
            rows.add(_key(email), name, email, CHANNEL_TELEGRAM)
    for item in planned:
        bot_event = REGISTRY[item.kind].bot_event if item.kind in REGISTRY else ""
        mapped = bool(item.plans) and notices.crm_bot_reaches(item.plans[0].contact.company_id)
        for plan in item.plans:
            contact = plan.contact
            key = _key(contact.email, contact.pk)
            # `notices.notify` пишет строку колокольчика каждому контакту плана — «Кабинет» виден у каждого; письмо и бот
            # добавляет канал плана (SOURCE: письмо уже ушло процессом документа и показано строкой письма).
            rows.add(key, contact.name, contact.email or "", CHANNEL_CABINET)
            if plan.channel not in (NoticeChannel.SOURCE, NoticeChannel.CABINET):
                rows.add(key, contact.name, contact.email or "", _channel_word(plan.channel))
            if bot_event and mapped and not bot_event_muted:
                bot = _bot_channel(contact, bot_event)
                if bot is not None and not _has(rows, _key(contact.email, contact.pk), CHANNEL_TELEGRAM):
                    rows.add(_key(contact.email, contact.pk), contact.name, contact.email or "", bot)
    for row in rows.rows():  # «подключён» не показываем рядом с определённым «пишет»
        if CHANNEL_TELEGRAM in row["channels"] and CHANNEL_TELEGRAM_IF_CONNECTED in row["channels"]:
            row["channels"].remove(CHANNEL_TELEGRAM_IF_CONNECTED)
    people, unreachable = reach(rows._rows) if reach else (rows.rows(), [])
    return {
        "code": code,
        "title": title,
        "attachment_pdf": attachment,
        "recipients": people,
        "reaches_nobody": not people,
        "unreachable": unreachable,
    }


def _has(rows: _Rows, key: str, channel: str) -> bool:
    return any(channel in row["channels"] for k, row in rows._rows.items() if k == key)


def _letter_people(deal, kind: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Письмо с документом: адреса сделки и те из них, кому та же ссылка уйдёт ещё и в бот."""
    from portal.services import doc_links

    letters = doc_links.deal_recipients(deal)
    return letters, [email for email, _ in letters if doc_links.letter_goes_to_messenger(deal, email, kind)]


def _document_message(
    kind: str, doc, code: str, planned: list, *, reminder: bool = False, bot_event_muted: bool = False
) -> dict:
    """Счёт и акт: письмо с PDF получателям документов сделки (и та же ссылка в бот), уведомление кабинета и сообщение бота
    по событию шины — как у `email_document`, `send_link_telegram` и `notice_sources`."""
    from portal.services.doc_link_kinds import spec_of

    deal = spec_of(kind).deal(doc)
    letters, messenger = _letter_people(deal, kind)
    return _build(
        code,
        _letter_title(kind, doc, reminder=reminder),
        letters=letters,
        messenger_letters=messenger,
        planned=planned,
        attachment=bool(letters),  # файл прикладывается только к письму
        bot_event_muted=bot_event_muted,
        reach=lambda rows: _by_person(deal, rows, planned, kind),
    )


def _by_person(deal, rows: dict[str, dict], planned: list, kind: str) -> tuple[list[dict], list[dict]]:
    """Канал — у каждого человека свой (OUT-C): получателю без почты бот шлёт ссылку. Получатель — только тот, до кого
    сообщение доходит само (письмо или бот). Во втором списке остальные: кто увидит документ, лишь сам войдя в Кабинет
    (`sees_in_portal`), и кого ничем не достать."""
    from portal.services import doc_links
    from portal.services.access import can_sign_in_now, contact_in_cabinet

    contacts = {_key(plan.contact.email, plan.contact.pk): plan.contact for item in planned for plan in item.plans}
    for contact in doc_links.bot_only_contacts(deal, kind):
        key = _key(contact.email, contact.pk)
        contacts[key] = contact
        row = rows.setdefault(key, {"name": contact.name, "address": contact.email or "", "channels": []})
        if CHANNEL_TELEGRAM not in row["channels"]:
            row["channels"].insert(0, CHANNEL_TELEGRAM)
    primary = deal.contact
    if primary is not None and not primary.is_archived and not doc_links.has_email(primary):
        key = _key(primary.email, primary.pk)  # контакт сделки без почты назван, даже когда его ничем не достать
        contacts.setdefault(key, primary)
        rows.setdefault(key, {"name": primary.name, "address": primary.email or "", "channels": []})
    reached: list[dict] = []
    unreached: list[dict] = []
    for key, row in rows.items():
        if any(channel != CHANNEL_CABINET for channel in row["channels"]):
            if CHANNEL_CABINET in row["channels"]:  # без письма «Кабинет» обещаем только тому, кого в него позвали
                invited = CHANNEL_EMAIL in row["channels"] or contact_in_cabinet(contacts[key])
                if not (invited and can_sign_in_now(contacts[key])):
                    row["channels"].remove(CHANNEL_CABINET)
            reached.append(row)
        else:
            sees = key in contacts and can_sign_in_now(contacts[key])
            unreached.append({"name": row["name"], "address": row["address"], "sees_in_portal": sees})
    return reached, unreached


def describe_issue_invoice(invoice) -> dict:
    """Отправка счёта (окно «Отправка»): письмо со счётом (PDF), ссылка в мессенджер, уведомление в Кабинете. Бот по событию
    шины при выставлении молчит (`events.publish_invoice_event`), поэтому канала бота здесь нет: окно называет только то,
    что `invoice_lifecycle.send_invoice` отправит на самом деле — тем же вызовом уведомления."""
    with notice_sources.previewing() as sink:
        notice_sources.invoice_issued(invoice, bot_reaches=False)
    return _document_message("invoice", invoice, "invoice_issued", sink, bot_event_muted=True)


def draft_act(deal):
    """Акта ещё нет, а «Выставить акт» уже можно: черновик без записи в базу — ради номера и получателей описания."""
    from crm.models import Act

    return Act(deal=deal)


def describe_issue_act(act) -> dict:
    """Отправка акта (окно «Отправка»): письмо с актом (PDF), ссылка в мессенджер, уведомление в Кабинете. Бот по событию
    шины при выпуске молчит (`events.publish_act_event`), поэтому канала бота здесь нет."""
    with notice_sources.previewing() as sink:
        notice_sources.act_issued(act, bot_reaches=False)
    return _document_message("act", act, "act_issued", sink, bot_event_muted=True)


def describe_send_contract(contract) -> dict:
    """Отправка договора клиенту: письмо с договором (PDF) и личной ссылкой контактам сделки; та же ссылка — в мессенджер."""
    letters, messenger = _letter_people(contract.deal, "contract")
    return _build(
        "letter.contract",
        _letter_title("contract", contract),
        letters=letters,
        messenger_letters=messenger,
        attachment=bool(letters),
        reach=lambda rows: _by_person(contract.deal, rows, [], "contract"),
    )


def describe_sign_contract(contract) -> Optional[dict]:
    """Наша подпись договору ничего не отправляет: клиенту он уходит только через окно «Отправка» (OUTBOX), автоотправки нет."""
    return None


def describe_contract_notice(kind: str, contract, *, text: str = "") -> dict:
    """Решения по договору, о которых сообщает уведомление кабинета: отказ от продления, ответ на замечания клиента,
    «редакция принята»."""
    with notice_sources.previewing() as sink:
        if kind == "contract_renewal_declined":
            notice_sources.contract_renewal_declined(contract)
        elif kind == "contract_remark_answered":
            notice_sources.contract_remark_answered(contract, text)
        else:
            notice_sources.contract_awaiting_signature(contract)
    return _build(kind, _notice_title(kind, sink[0].params, sink[0].object_number), planned=sink)


def describe_contract_mark(kind: str, contract) -> dict:
    """Отметка в Кабинете по договору: «ждёт вашей подписи» и «подписан» (колокольчик, без письма и бота). Вызывается до
    того, как договор окажется в нужном состоянии, поэтому проверки состояния из `notice_sources` здесь нет."""
    with notice_sources.previewing() as sink:
        notice_sources._contract_notice(kind, contract, "preview")
    title = _notice_title(kind, sink[0].params, sink[0].object_number)
    return _build(kind, title, planned=sink, reach=_bell_reach(sink))


def describe_partner_goods_received(order) -> Optional[dict]:
    """Приёмка заказа поставщику: отметка в Кабинете партнёра. `None` — писать некому (кабинет партнёру не открыт)."""
    with notice_sources.previewing() as sink:
        notice_sources.partner_goods_received(SimpleNamespace(order=order, supplier_doc="", pk=0))
    if not sink or not sink[0].plans:
        return None
    kind = "partner_goods_received"
    title = _notice_title(kind, sink[0].params, sink[0].object_number)
    return _build(kind, title, planned=sink, reach=_bell_reach(sink))


def describe_partner_card_published(product) -> dict:
    """Публикация карточки, присланной партнёром: письмо тем же контактам, что выберет `notify_decision`."""
    from notifications.emails import rendered_subject

    from . import partner_decision_mail as decision

    company = product.source_supplier
    letters = [(c.email.strip().lower(), c.name) for c in decision.recipients(company)]
    with translation.override("ru"):
        title = rendered_subject(
            decision.PUBLISHED_TEMPLATE,
            {
                "contact_name": "",
                "company_name": company.name,
                "product_name": product.name,
                "card_url": decision.card_url(product.pk),
            },
        )
    return _build("partner_card_published", title, letters=letters)


def describe_partner_cards(cards, decision: str) -> dict:
    """Решение по нескольким карточкам одного партнёра: одно письмо тем же контактам, что выберет `notify_decisions`."""
    from notifications.emails import rendered_subject

    from . import partner_decision_mail as mail

    company = cards[0].source_supplier
    template = mail.TEMPLATES[decision]
    letters = [(c.email.strip().lower(), c.name) for c in mail.recipients(company)]
    with translation.override("ru"):
        context = {"contact_name": "", "company_name": company.name, **mail.batch_context(cards)}
        title = rendered_subject(template, context)
    return _build(template, title, letters=letters)


def describe_renew_by_agreement(contract) -> Optional[dict]:
    """«Продлить по соглашению»: уведомление «Договор продлён» с новой датой окончания (тот же расчёт срока, что у действия)."""
    from django.utils import timezone

    from crm.services import contract_term

    if contract.valid_until is None:
        return None
    term = contract_term.agreement_term(contract, contract_term._rules_of(contract), timezone.localdate())
    until = str(term.valid_until or "")
    with notice_sources.previewing() as sink:
        notice_sources.contract_renewed([contract], contract.deal.company, until=until)
    if not sink:
        return None
    return _build(
        "contract_renewed", _notice_title("contract_renewed", sink[0].params, sink[0].object_number), planned=sink
    )


def _deal_event(kind: str, deal) -> dict:
    """Срок поставки: уведомление идёт по сделке; параметры — как у `notice_sources.delivery_eta_changed`."""
    from portal import projections

    plans = notices.plan_notices(
        kind, company=deal.company, document_contact_ids=notice_sources._document_contacts(deal)
    )
    planned = [notice_sources.PlannedNotice(kind, {"deal": projections.deal_number(deal)}, "", plans)]
    return _build(kind, _notice_title(kind, planned[0].params, ""), planned=planned)


def _delivery_message(deal, target: str) -> dict:
    """Смена статуса поставки на `target`: то же правило, что при отправке (`notice_sources.delivery_stage`): отгрузка и
    доставка — письмом, повторное «в пути» и повтор после отката — только в Кабинете, бот молчит. Если об этапе надо
    сообщить, а дойти не до кого, получателей нет — тот же критерий, что у отметки «Не дошло»."""
    from portal import projections

    fulfillment = Fulfillment.objects.filter(deal=deal).first() or Fulfillment(deal=deal)
    fulfillment.updated_at = None  # the mark about to be made is a new change, not a replay of the last one
    stage = notice_sources.delivery_stage(fulfillment, target)
    plans = notices.plan_notices(
        "delivery_status_changed",
        company=deal.company,
        document_contact_ids=notice_sources._document_contacts(deal),
        important=bool(stage),
    )
    params = {"deal": projections.deal_number(deal), "stage": stage}
    planned = [notice_sources.PlannedNotice("delivery_status_changed", params, "", plans)]
    unheard = bool(stage) and notice_sources.nobody_is_reached(
        plans, bot_reaches=notices.crm_bot_reaches(deal.company_id)
    )
    return _build(
        "delivery_status_changed",
        _notice_title("delivery_status_changed", params, ""),
        planned=planned,
        bot_event_muted=notice_sources.already_announced(fulfillment, target),
        reach=(lambda rows: ([], list(rows.values()))) if unheard else None,
    )


def describe_mark_in_transit(deal) -> dict:
    """Отметка «В пути»."""
    return _delivery_message(deal, FulfillmentStatusCode.IN_TRANSIT)


def describe_mark_delivery(deal) -> dict:
    """Отметка «Доставлено»."""
    return _delivery_message(deal, FulfillmentStatusCode.DELIVERED)


def describe_ship_from_stock(deal) -> dict:
    """Отгрузка со склада, когда ею уйдёт весь товар."""
    return _delivery_message(deal, FulfillmentStatusCode.SHIPPED)


def describe_change_delivery_term(deal) -> dict:
    """Изменение ожидаемого срока поставки: письмо, Кабинет и бот — с новой и прежней датой."""
    return _deal_event("delivery_eta_changed", deal)


# ── Журнал отправленного ──────────────────────────────────────────────────────────────────────────────────────────────

_SUPPLIER_KINDS = ("partner_", "letter.supplier_order", "letter.price_request", "letter.partner_document")


def record_sent(
    deal, *, title: str, to: str, name: str = "", kind: str = "", object_number: str = "", messenger: bool = False
) -> None:
    """Записать в журнал проекта, что автоматическое письмо поставлено контрагенту в отправку: исполнитель видит это в
    карточке. «Поставлено» — факт на момент записи; не дошло — отдельной строкой (`record_not_delivered`).

    Поставщику (заказ, запрос цены, партнёрские события) — «Поставщику …», остальным — «Клиенту …».
    Сбой журнала не останавливает ни отправку, ни действие: строка обрезается по длине поля, запись — в своей точке
    сохранения, иначе ошибка базы сломала бы транзакцию вызвавшего."""
    if deal is None:
        return
    try:
        who = f"{name} <{to}>" if name and to else (name or to)
        audience = "Поставщику" if kind.startswith(_SUPPLIER_KINDS) else "Клиенту"
        number = object_number or projections.deal_number(deal)
        what = (
            f"поставлена в отправку ссылка в Telegram на документ {title}"
            if messenger
            else f"поставлено в отправку письмо «{title}»"
        )
        _journal(
            deal,
            f"{audience} {what} — {who}",
            {
                "deal_id": deal.pk,
                "title": title,
                "to": to,
                "name": name,
                "kind": kind,
                "number": number,
                "audience": audience,
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception("project journal: письмо контрагенту не записано (сделка %s)", getattr(deal, "pk", None))


def record_not_delivered(link) -> None:
    """Вторая строка журнала проекта: письмо или ссылка из «поставлено в отправку» до получателя не дошли."""
    from portal.services.doc_link_kinds import spec_of

    try:
        spec = spec_of(link.kind)
        deal = spec.deal(link.document)
        if deal is None:
            return
        number = spec.number(link.document) or ""
        who = link.recipient_email or (link.contact.name if link.contact is not None else "")
        audience = "Поставщику" if link.kind.startswith(_SUPPLIER_KINDS) else "Клиенту"
        what = "не дошло письмо" if link.recipient_email else "не дошла ссылка в Telegram"
        _journal(
            deal,
            f"{audience} {what} по документу {number} — {who}",
            {"deal_id": deal.pk, "kind": link.kind, "number": number, "to": who, "audience": audience},
            FAILED_EVENT,
        )
    except Exception:  # noqa: BLE001 — отметка о недоставке важнее строки журнала
        logger.exception("project journal: отказ письма не записан (ссылка %s)", getattr(link, "pk", None))


def _journal(deal, action: str, params: dict, event_code: str = JOURNAL_EVENT) -> None:
    from django.db import transaction

    from crm.models import ActivityLog

    with transaction.atomic():
        ActivityLog.objects.create(
            action=action[: ActivityLog._meta.get_field("action").max_length],
            detail=f"Сделка #{deal.pk}",
            event_code=event_code,
            event_params=params,
            level="INFO",
            deal=deal,
            company_id=deal.company_id,
        )


def sees_bell(contact) -> bool:
    """Увидит ли контакт отметку в Кабинете: его туда позвали (или он входил сам) и войти он может сегодня."""
    from portal.services.access import can_sign_in_now, contact_in_cabinet

    return contact_in_cabinet(contact) and can_sign_in_now(contact)


def _bell_reach(planned: list):
    """«Кабинет» обещаем только тому, кто отметку увидит; без других каналов такой человек в получателях не назван."""
    seen = {_key(p.contact.email, p.contact.pk) for item in planned for p in item.plans if sees_bell(p.contact)}

    def reach(rows: dict[str, dict]) -> tuple[list[dict], list[dict]]:
        for key, row in rows.items():
            if key not in seen and CHANNEL_CABINET in row["channels"]:
                row["channels"].remove(CHANNEL_CABINET)
        return [row for row in rows.values() if row["channels"]], []

    return reach


def record_bell(deal, *, kind: str, notices_sent: list, object_number: str) -> None:
    """Отметка в Кабинете клиента (без письма) — в журнал проекта, поимённо только те, кто её увидит. Повтор события строк
    не создаёт, поэтому и записи нет. Сбой журнала не отменяет действие (см. `record_sent`)."""
    if not notices_sent:
        return
    try:
        from django.db import transaction

        with transaction.atomic():
            names = [n.contact.name or n.contact.email for n in notices_sent if sees_bell(n.contact)]
            if not names:
                return
            title = _notice_title(kind, notices_sent[0].params or {}, object_number)
            _journal(
                deal,
                f"Клиенту в Кабинет ушло «{title}» — {', '.join(names)}",
                {"deal_id": deal.pk, "title": title, "kind": kind, "number": object_number, "names": names},
            )
    except Exception:  # noqa: BLE001
        logger.exception("project journal: отметка кабинета не записана (сделка %s)", getattr(deal, "pk", None))


def deal_of_notice(notice) -> Any:
    """Сделка, к которой относится уведомление кабинета; `None` — у вида сделки нет (карточки партнёра, безопасность)."""
    from crm import models as crm_models

    kind = notices.KINDS[notice.kind]
    model = {"quote": "Quote", "invoice": "Invoice", "act": "Act", "contract": "Contract"}.get(kind.object_type)
    if model is not None:
        document = getattr(crm_models, model).objects.select_related("deal").filter(pk=notice.object_id).first()
        return getattr(document, "deal", None)
    if kind.object_type == "delivery":
        from sales.models import Deal

        return Deal.objects.filter(pk=notice.object_id).first()
    if kind.object_type == "partner_rfq":
        from supply.models import PriceRequest

        found = PriceRequest.objects.select_related("deal").filter(pk=notice.object_id).first()
        return getattr(found, "deal", None)
    return None


def record_notice_email(notice) -> None:
    """Письмо по уведомлению кабинета ушло — в журнал проекта (там, где у вида есть сделка). Сбой — только в лог."""
    try:
        deal = deal_of_notice(notice)
        if deal is None:
            return
        record_sent(
            deal,
            title=_notice_title(notice.kind, notice.params or {}, notice.object_number),
            to=notice.contact.email,
            name=notice.contact.name,
            kind=notice.kind,
            object_number=notice.object_number,
        )
    except Exception:  # noqa: BLE001 — письмо уже ушло, журнал его не отменяет
        logger.exception("project journal: уведомление %s не записано", getattr(notice, "pk", None))
