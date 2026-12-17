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
from typing import Any, Iterable, Optional

from django.template.loader import render_to_string
from django.utils import translation
from portal.models import NoticeChannel

from . import notice_sources, notices

logger = logging.getLogger(__name__)

TRIGGER_ACTION = "action"  # сотрудник нажал кнопку действия над документом
TRIGGER_EVENT = "event"  # событие процесса (поставка, ответ партнёра, решение по карточке)
TRIGGER_TIMER = "timer"  # расписание: напоминание или автопродление

CHANNEL_EMAIL = "email"
CHANNEL_TELEGRAM = "telegram"
CHANNEL_CABINET = "cabinet"

#: Событие журнала проекта: автоматическое письмо ушло контрагенту.
JOURNAL_EVENT = "project.client_message_sent"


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


_NOTICE = "emails/_portal_notice_{part}.txt#"
_LETTER = "emails/document_link_sent.txt#"
_EMAIL_CABINET = (CHANNEL_EMAIL, CHANNEL_CABINET)
_ALL = (CHANNEL_EMAIL, CHANNEL_TELEGRAM, CHANNEL_CABINET)
_BUYER = "контакты клиента по сделке"
_PARTNER = "контакт партнёра, выбранный сотрудником"

#: Единый реестр: код — вид уведомления кабинета (`notices.KINDS`) либо письмо с документом (`letter.*`).
REGISTRY: dict[str, AutoMessage] = {
    m.code: m
    for m in (
        AutoMessage(
            "quote_sent", "«Отправить КП» в окне «Отправка»", TRIGGER_ACTION, _BUYER, _ALL, _NOTICE + "quote_sent"
        ),
        AutoMessage("invoice_issued", "«Выставить счёт»", TRIGGER_ACTION, _BUYER, _ALL, _NOTICE + "invoice_issued"),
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
            "«Выставить акт» / «Выставить заново» / «Напомнить»",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "act_issued",
        ),
        AutoMessage(
            "delivery_status_changed",
            "Отметка «В пути» / «Доставлено»",
            TRIGGER_ACTION,
            _BUYER,
            (CHANNEL_TELEGRAM, CHANNEL_CABINET),
            _NOTICE + "delivery_status_changed",
        ),
        AutoMessage(
            "delivery_eta_changed",
            "Изменён ожидаемый срок поставки",
            TRIGGER_ACTION,
            _BUYER,
            _ALL,
            _NOTICE + "delivery_eta_changed",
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
            "контакты партнёра",
            _EMAIL_CABINET,
            _NOTICE + "partner_card_returned",
        ),
        AutoMessage(
            "partner_card_published",
            "Карточка партнёра опубликована",
            TRIGGER_ACTION,
            "контакты партнёра",
            _EMAIL_CABINET,
            _NOTICE + "partner_card_published",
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
            "Договор продлён сам по сроку (ежедневно 06:00)",
            TRIGGER_TIMER,
            _BUYER,
            _EMAIL_CABINET,
            _NOTICE + "contract_renewed",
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
            "new_device_login",
            "Вход в Кабинет с нового устройства",
            TRIGGER_EVENT,
            "администраторы и основной контакт компании",
            _ALL,
            _NOTICE + "new_device_login",
        ),
        # Письма с PDF и личной ссылкой в Кабинет (ДК-3): уходят вместе с уведомлением, второго письма нет.
        AutoMessage(
            "letter.invoice", "«Выставить счёт»", TRIGGER_ACTION, _BUYER, (CHANNEL_EMAIL,), _LETTER + "invoice"
        ),
        AutoMessage(
            "letter.invoice_reminder",
            "Срок оплаты счёта прошёл (ежедневно 10:00)",
            TRIGGER_TIMER,
            _BUYER,
            (CHANNEL_EMAIL,),
            _LETTER + "invoice_reminder",
            default_on=False,
            setting="remind_overdue_invoices",
        ),
        AutoMessage(
            "letter.act",
            "«Выставить акт» / «Выставить заново» / «Напомнить»",
            TRIGGER_ACTION,
            _BUYER,
            (CHANNEL_EMAIL,),
            _LETTER + "act",
        ),
        AutoMessage(
            "letter.contract",
            "«Отправить клиенту», наша подпись при автоотправке, новая редакция",
            TRIGGER_ACTION,
            _BUYER,
            (CHANNEL_EMAIL,),
            _LETTER + "contract",
        ),
        AutoMessage(
            "letter.supplier_order",
            "«Отправить заказ» поставщику",
            TRIGGER_ACTION,
            _PARTNER,
            (CHANNEL_EMAIL,),
            "emails/supplier_order.txt",
        ),
        AutoMessage(
            "letter.price_request",
            "«Запросить цену» у поставщика",
            TRIGGER_ACTION,
            _PARTNER,
            (CHANNEL_EMAIL,),
            "emails/price_request.txt",
        ),
    )
}

#: Действие экрана → вид сообщения, которое после него уходит. Экран показывает строку по ключу действия.
ACTION_MESSAGES: dict[str, str] = {
    "issue_invoice": "invoice_issued",
    "issue_act": "act_issued",
    "mark_delivery": "delivery_status_changed",
    "change_delivery_term": "delivery_eta_changed",
    "send_contract": "letter.contract",
    "sign_contract": "letter.contract",
    "decline_renewal": "contract_renewal_declined",
    "remark_accept": "contract_awaiting_signature",
    "remark_answer": "contract_remark_answered",
}


def timer_messages() -> list[AutoMessage]:
    return [m for m in REGISTRY.values() if m.trigger_kind == TRIGGER_TIMER]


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
            "reminder": bool(params.get("reminder")),
        },
    )


def _letter_title(kind: str, doc, *, reminder: bool = False) -> str:
    from portal.services.doc_link_kinds import spec_of

    spec = spec_of(kind)
    return _render(
        "emails/document_link_sent_subject.txt",
        {"kind": kind, "number": spec.number(doc), "reminder": reminder, "seller_name": spec.seller_name(doc)},
    )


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


def _build(
    code: str,
    title: str,
    *,
    letters: Iterable[tuple[str, str]] = (),
    planned: Iterable[notice_sources.PlannedNotice] = (),
    attachment: bool = False,
) -> dict:
    rows = _Rows()
    for email, name in letters:
        rows.add(_key(email), name, email, CHANNEL_EMAIL)
    for item in planned:
        for plan in item.plans:
            contact = plan.contact
            word = _channel_word(plan.channel)
            if plan.channel == NoticeChannel.SOURCE:
                continue
            rows.add(_key(contact.email, contact.pk), contact.name, contact.email or "", word)
    people = rows.rows()
    return {
        "code": code,
        "title": title,
        "attachment_pdf": attachment,
        "recipients": people,
        "reaches_nobody": not people,
    }


def _document_message(kind: str, doc, code: str, planned: list, *, reminder: bool = False) -> dict:
    """Счёт и акт: письмо с PDF получателям документов сделки плюс уведомление кабинета и бот — как у `email_document`
    и `notice_sources`."""
    from portal.services import doc_links
    from portal.services.doc_link_kinds import spec_of

    letters = doc_links.deal_recipients(spec_of(kind).deal(doc))
    return _build(code, _letter_title(kind, doc, reminder=reminder), letters=letters, planned=planned, attachment=True)


def describe_issue_invoice(invoice) -> dict:
    """«Выставить счёт»: письмо со счётом (PDF) контактам сделки, уведомление в Кабинете и сообщение бота."""
    with notice_sources.previewing() as sink:
        notice_sources.invoice_issued(invoice)
    return _document_message("invoice", invoice, "invoice_issued", sink)


def draft_act(deal):
    """Акта ещё нет, а «Выставить акт» уже можно: черновик без записи в базу — ради номера и получателей описания."""
    from crm.models import Act

    return Act(deal=deal)


def describe_issue_act(act) -> dict:
    """«Выставить акт» (и «Выставить заново»): письмо с актом (PDF), уведомление в Кабинете и сообщение бота."""
    with notice_sources.previewing() as sink:
        notice_sources.act_issued(act)
    return _document_message("act", act, "act_issued", sink)


def describe_send_contract(contract) -> dict:
    """Отправка договора клиенту: письмо с договором (PDF) и личной ссылкой в Кабинет контактам сделки."""
    from portal.services import doc_links

    deal = contract.deal
    return _build(
        "letter.contract",
        _letter_title("contract", contract),
        letters=doc_links.deal_recipients(deal),
        attachment=True,
    )


def describe_sign_contract(contract) -> Optional[dict]:
    """Наша подпись до отправки: договор уйдёт клиенту сам, только если сработает автоотправка (`try_auto_send`);
    иначе подпись контрагенту ничего не отправляет — `None`."""
    from crm.services import contract_templates
    from crm.services.contract_flow import send_blocker

    if contract.template_id is None or contract.status_code != "DRAFT":
        return None
    if not contract_templates.contract_rules(contract_templates._own_seller(contract))["auto_send"]:
        return None
    if contract_templates.visas_required(contract) or send_blocker(contract):
        return None
    return describe_send_contract(contract)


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


def _deal_event(kind: str, deal) -> dict:
    """Статус и срок поставки: уведомление идёт по сделке; параметры — как у `notice_sources.delivery_*`."""
    from portal import projections

    plans = notices.plan_notices(
        kind, company=deal.company, document_contact_ids=notice_sources._document_contacts(deal)
    )
    planned = [notice_sources.PlannedNotice(kind, {"deal": projections.deal_number(deal)}, "", plans)]
    return _build(kind, _notice_title(kind, planned[0].params, ""), planned=planned)


def describe_mark_delivery(deal) -> dict:
    """Отметка «В пути» / «Доставлено»: уведомление в Кабинете и сообщение бота (письма нет)."""
    return _deal_event("delivery_status_changed", deal)


def describe_change_delivery_term(deal) -> dict:
    """Изменение ожидаемого срока поставки: письмо, Кабинет и бот — с новой и прежней датой."""
    return _deal_event("delivery_eta_changed", deal)


# ── Журнал отправленного ──────────────────────────────────────────────────────────────────────────────────────────────


def record_sent(deal, *, title: str, to: str, name: str = "", kind: str = "", object_number: str = "") -> None:
    """Записать в журнал проекта, что автоматическое письмо ушло контрагенту: исполнитель сделки видит его в карточке.

    Сбой журнала не останавливает отправку: письмо уже ушло."""
    if deal is None:
        return
    try:
        from crm.models import ActivityLog

        who = f"{name} <{to}>" if name and to else (name or to)
        ActivityLog.objects.create(
            action=f"Клиенту ушло письмо «{title}» — {who}",
            detail=f"Сделка #{deal.pk}",
            event_code=JOURNAL_EVENT,
            event_params={"deal_id": deal.pk, "title": title, "to": to, "name": name, "kind": kind, "number": ""},
            level="INFO",
            deal=deal,
            company_id=deal.company_id,
        )
    except Exception:  # noqa: BLE001
        logger.exception("project journal: письмо контрагенту не записано (сделка %s)", getattr(deal, "pk", None))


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
    """Письмо по уведомлению кабинета ушло — в журнал проекта (там, где у вида есть сделка)."""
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
