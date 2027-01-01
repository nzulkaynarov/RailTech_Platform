"""Источники уведомлений кабинета: события ERP для контрагента → колокольчик и внешний канал (NOTIFY-2).

Вызываются публикаторами событий (`integration/services/events.py`) в той же транзакции, что и событие шины, — поэтому
уведомление есть ровно тогда, когда есть событие (откат — нет ни того, ни другого), и в том числе у компании, не
сопоставленной клиенту CRM (события на шине у неё нет, бот ей не пишет — маршрутизатор шлёт письмо). Ключ события
(`dedup`) делает повтор идемпотентным: переотправка того же КП, повторная публикация статуса не дают второй строки.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Iterator, Optional

from portal import projections

from core.currency import BASE_CURRENCY
from crm.constants import FulfillmentStatusCode

from ..models import NoticeChannel
from . import notices

_PLAN_KEYS = (
    "bot_reaches",
    "already_emailed",
    "document_contact_ids",
    "email_skip",
    "contact_ids",
    "cabinet_only",
    "important",
)
_preview: ContextVar[Optional[list]] = ContextVar("notice_preview", default=None)


@dataclass(frozen=True)
class PlannedNotice:
    """Что уйдёт контрагенту, не записанное в базу: вид, параметры события и выбор канала по каждому контакту."""

    kind: str
    params: dict
    object_number: str
    plans: list


@contextmanager
def previewing() -> Iterator[list]:
    """Вызвать источник уведомления «вхолостую»: те же аргументы и тот же выбор получателей, но строк и писем нет.

    Окно «Клиент получит» (OUT-A2) читает решение сервера из этого же кода, которым событие уходит на самом деле:
    правила у экрана нет, расхождения между показанным и отправленным не бывает."""
    sink: list[PlannedNotice] = []
    token = _preview.set(sink)
    try:
        yield sink
    finally:
        _preview.reset(token)


def notify(kind_code: str, **kwargs: Any) -> list:
    sink = _preview.get()
    if sink is None:
        return notices.notify(kind_code, **kwargs)
    plans = notices.plan_notices(
        kind_code, company=kwargs["company"], **{key: kwargs[key] for key in _PLAN_KEYS if key in kwargs}
    )
    params = {key: "" if value is None else str(value) for key, value in (kwargs.get("params") or {}).items()}
    sink.append(PlannedNotice(kind_code, params, kwargs.get("object_number") or "", plans))
    return []


def _deal_ref(deal) -> str:
    return projections.deal_number(deal) if deal is not None else ""


def _document_contacts(deal) -> tuple[int, ...]:
    """Контакты документа сделки: контакт сделки и каждый, кому уходил документ сделки по ссылке (ДК-3, ADR-0030 п. 8) —
    им письмо-уведомление идёт и без приглашения в кабинет и без входа (решение лида по #402)."""
    if deal is None:
        return ()
    from portal.services.doc_links import document_contact_ids

    return document_contact_ids(deal)


def _legacy_buyer_emails(deal) -> set[str]:
    """Адреса, которым письмо о счёте, акте и просрочке уже ушло как письмо с документом (`document_letters`): получателям
    документов сделки второе письмо-уведомление не нужно. Прежних участников компании в ERP здесь нет (ДК-3)."""
    from portal.services.doc_links import deal_recipients

    return {email for email, _name in deal_recipients(deal)}


def quote_sent(
    quote, channels: Optional[list[str]] = None, bot_reaches: Optional[bool] = None, cabinet_only: bool = False
) -> None:
    """КП отправлено клиенту — ждёт решения. Письмо с КП уже уходит получателю КП (каналы ERP-11): ему второго не шлём;
    бот пишет, если среди каналов есть Telegram (нет списка — все каналы)."""
    from crm.services.quotes import resolve_quote_recipient

    deal = quote.deal
    emailed: set[str] = set()
    if channels is None or "email" in channels:
        recipient = resolve_quote_recipient(quote)
        if recipient:
            emailed.add(recipient[0])
    if channels is not None and "telegram" not in channels:
        bot_reaches = False
    number = projections.quote_number(quote)
    notify(
        "quote_sent",
        company=deal.company,
        object_id=quote.pk,
        object_number=number,
        params={"number": number, "deal": _deal_ref(deal)},
        link=f"/quotes/{quote.pk}",
        dedup=f"{quote.pk}:v{quote.version}",
        bot_reaches=bot_reaches,
        already_emailed=emailed,
        document_contact_ids=_document_contacts(deal),
        cabinet_only=cabinet_only,
    )


def _currency(invoice) -> str:
    """Код валюты счёта — как в событии `invoice.*` (`events.publish_invoice_event`): справочник или строка, нет — UZS."""
    currency = getattr(invoice, "currency", None)
    return (getattr(currency, "code", None) or (str(currency) if currency else BASE_CURRENCY)).upper()


def invoice_issued(invoice, bot_reaches: Optional[bool] = None) -> None:
    deal = invoice.deal
    number = invoice.number or f"INV-{invoice.pk}"
    notify(
        "invoice_issued",
        company=deal.company,
        object_id=invoice.pk,
        object_number=number,
        params={
            "number": number,
            **projections.money(invoice.total_incl_vat, _currency(invoice)),
            "due_date": invoice.due_date.isoformat() if invoice.due_date else "",
        },
        link=f"/invoices?focus={invoice.pk}",
        dedup=f"{invoice.pk}",
        bot_reaches=bot_reaches,
        already_emailed=_legacy_buyer_emails(deal),
        document_contact_ids=_document_contacts(deal),
    )


def invoice_paid(invoice, bot_reaches: Optional[bool] = None) -> None:
    """Счёт оплачен полностью (`invoice.paid`): колокольчик и письмо; контакту, которому пишет бот CRM, — бот."""
    deal = invoice.deal
    number = invoice.number or f"INV-{invoice.pk}"
    notify(
        "invoice_paid",
        company=deal.company,
        object_id=invoice.pk,
        object_number=number,
        params={"number": number, **projections.money(invoice.total_incl_vat, _currency(invoice))},
        link=f"/invoices?focus={invoice.pk}",
        dedup=f"{invoice.pk}",
        bot_reaches=bot_reaches,
        document_contact_ids=_document_contacts(deal),
    )


def payment_overdue(invoice, bot_reaches: Optional[bool] = None) -> None:
    deal = invoice.deal
    number = invoice.number or f"INV-{invoice.pk}"
    notify(
        "payment_overdue",
        company=deal.company,
        object_id=invoice.pk,
        object_number=number,
        params={
            "number": number,
            **projections.money(invoice.balance_due, _currency(invoice)),
            "due_date": invoice.due_date.isoformat() if invoice.due_date else "",
        },
        link=f"/invoices?focus={invoice.pk}",
        dedup=f"{invoice.pk}:{invoice.due_date.isoformat() if invoice.due_date else ''}",
        bot_reaches=bot_reaches,
        already_emailed=_legacy_buyer_emails(deal),
        document_contact_ids=_document_contacts(deal),
    )


def act_issued(act, bot_reaches: Optional[bool] = None, *, reminder: bool = False) -> None:
    """Акт выставлен (или выставлен заново после возврата) и ждёт приёмки; `reminder` — напоминание исполнителя: новая
    строка ленты и письмо (бот о напоминании не пишет — событие шины не публикуется)."""
    deal = act.deal
    number = act.number or f"ACT-{act.pk}"
    if reminder:
        stamp = f"remind:{act.reminder_sent_at.isoformat() if act.reminder_sent_at else ''}"
        bot_reaches = False
    else:
        stamp = act.issuer_signed_at.isoformat() if act.issuer_signed_at else str(act.issued_at or "")
    notify(
        "act_issued",
        company=deal.company,
        object_id=act.pk,
        object_number=number,
        params={"number": number, "reminder": "1" if reminder else ""},
        link=f"/acts?focus={act.pk}",
        dedup=f"{act.pk}:{stamp}",
        bot_reaches=bot_reaches,
        already_emailed=_legacy_buyer_emails(deal),
        document_contact_ids=_document_contacts(deal),
    )


#: Статусы поставки, о которых сообщаем контрагенту: решения самого клиента (принято, оспорено) ему не повторяем.
CLIENT_DECISION_STATUSES = ("ACCEPTED", "DISPUTED")


def _change_stamp(fulfillment) -> str:
    """Порядок изменения поставки: время сохранения строки исполнения в транзакции события. Повтор того же события — тот же
    ключ; возврат на прежние статус или дату — новое изменение и новое уведомление (не от значения, а от изменения)."""
    stamp = getattr(fulfillment, "updated_at", None)
    return stamp.isoformat() if hasattr(stamp, "isoformat") else ""


#: Товар уже ушёл от нас / уже доехал.
_GONE_STATUSES = frozenset(
    {
        FulfillmentStatusCode.SHIPPED,
        FulfillmentStatusCode.IN_TRANSIT,
        FulfillmentStatusCode.DELIVERED,
        FulfillmentStatusCode.ACCEPTED,
        FulfillmentStatusCode.DISPUTED,
    }
)
STAGE_SHIPPED = "shipped"
STAGE_DELIVERED = "delivered"
_ANNOUNCED_FIELD = {STAGE_SHIPPED: "shipment_announced_at", STAGE_DELIVERED: "delivery_announced_at"}


def _told_by_another_change(fulfillment, stage: str) -> bool:
    """Об этапе клиенту уже сообщали (факт на строке исполнения, откат статуса его не стирает). Повтор того же события —
    тот же `updated_at` — другим изменением не считается: ключ уведомления у него тот же и второго письма не даёт."""
    told = getattr(fulfillment, _ANNOUNCED_FIELD[stage], None)
    return told is not None and told != getattr(fulfillment, "updated_at", None)


def delivery_stage(fulfillment, status: str) -> str:
    """О чём сообщить клиенту письмом при статусе `status` (OUT-C2): «отгружено» (отгрузка со склада или отметка «В пути»)
    и «доставлено» — по одному разу; иначе пусто (только колокольчик кабинета)."""
    if status in (FulfillmentStatusCode.SHIPPED, FulfillmentStatusCode.IN_TRANSIT):
        stage = STAGE_SHIPPED
    elif status == FulfillmentStatusCode.DELIVERED:
        stage = STAGE_DELIVERED
    else:
        return ""
    return "" if _told_by_another_change(fulfillment, stage) else stage


def already_announced(fulfillment, status: str) -> bool:
    """О случившемся клиент уже знает (отгружено → «в пути», откат и повтор отметки, приёмка): бот повторно не пишет."""
    if status == FulfillmentStatusCode.PENDING:  # откат отметки: «комплектуем» после объявленной отгрузки не новость
        return getattr(fulfillment, "shipment_announced_at", None) is not None
    if status not in _GONE_STATUSES or delivery_stage(fulfillment, status):
        return False
    shipped = getattr(fulfillment, "shipment_announced_at", None)
    delivered = getattr(fulfillment, "delivery_announced_at", None)
    if status in (FulfillmentStatusCode.SHIPPED, FulfillmentStatusCode.IN_TRANSIT):
        return shipped is not None
    if status == FulfillmentStatusCode.DELIVERED:
        return delivered is not None
    return shipped is not None or delivered is not None  # решение самого клиента (принял, оспорил)


def _record_announced(fulfillment, stage: str) -> None:
    """Записать факт «об этапе сообщено». Доставка означает, что и об отгрузке сообщать больше нечего. `update()` не
    двигает `updated_at` — по нему узнаётся повтор того же события."""
    fields = [_ANNOUNCED_FIELD[STAGE_SHIPPED]]
    if stage == STAGE_DELIVERED:
        fields.append(_ANNOUNCED_FIELD[STAGE_DELIVERED])
    values = {name: fulfillment.updated_at for name in fields if getattr(fulfillment, name, None) is None}
    if not values:
        return
    for name, value in values.items():
        setattr(fulfillment, name, value)
    type(fulfillment).objects.filter(pk=fulfillment.pk).update(**values)


def nobody_is_reached(plans, *, bot_reaches: bool) -> bool:
    """Сообщение не дойдёт ни до кого письмом или ботом (только колокольчик Кабинета или никого). Бот считается и там, где
    ERP не знает, подключён ли клиент (`telegram_if_connected`): компания сопоставлена клиенту CRM, событие уходит, чат
    может знать только CRM. Отказ получателя от писем — его выбор, это не «не дошло». Один критерий для предупреждения до
    нажатия и для отметки «Не дошло»."""
    from . import auto_messages

    bot_event = auto_messages.REGISTRY["delivery_status_changed"].bot_event
    return not any(
        plan.channel != NoticeChannel.CABINET
        or plan.reason == notices.REASON_DISABLED_BY_CONTACT
        or (bot_reaches and auto_messages._bot_channel(plan.contact, bot_event) is not None)
        for plan in plans
    )


def delivery_status_changed(fulfillment, status: str, bot_reaches: Optional[bool] = None) -> None:
    """Статус поставки. Отгрузка и доставка — письмом (один раз), прочие смены — только колокольчик. Объект — поставка
    сделки: она одна на сделку (`Fulfillment.deal` — один к одному) и в кабинете открывается внутри проекта, поэтому
    `object.id` — id сделки, как в `start_param=delivery_<id>`.
    """
    code = fulfillment.status.code if getattr(fulfillment, "status_id", None) else ""
    if code in CLIENT_DECISION_STATUSES:
        return
    deal = fulfillment.deal
    stage = delivery_stage(fulfillment, code)
    notify(
        "delivery_status_changed",
        company=deal.company,
        object_id=deal.pk,
        object_number=_deal_ref(deal),
        params={"deal": _deal_ref(deal), "status": status, "stage": stage},
        link=f"/deals/{deal.pk}",
        # у отгрузки и доставки ключ без времени: повтор события не шлёт второго письма
        dedup=f"{fulfillment.pk}:{stage}" if stage else f"{fulfillment.pk}:{status}:{_change_stamp(fulfillment)}",
        bot_reaches=bot_reaches,
        document_contact_ids=_document_contacts(deal),
        important=bool(stage),
    )
    # предпросмотр («Клиент получит») ничего не записывает
    if stage and _preview.get() is None:
        _record_announced(fulfillment, stage)
        _report_unreached(deal, stage, bot_reaches)


def _report_unreached(deal, stage: str, bot_reaches: Optional[bool]) -> None:
    """Сообщение не дойдёт ни до кого — исполнителю «Не дошло» (путь OUT-D)."""
    from notifications import mail_failure

    if bot_reaches is None:
        bot_reaches = notices.crm_bot_reaches(deal.company_id)
    plans = notices.plan_notices(
        "delivery_status_changed",
        company=deal.company,
        bot_reaches=bot_reaches,
        document_contact_ids=_document_contacts(deal),
        important=True,
    )
    if not nobody_is_reached(plans, bot_reaches=bot_reaches):
        return
    names = [plan.contact.name for plan in plans] or [deal.company.name]
    mail_failure.notify_delivery_unreached(deal, names, stage)


def delivery_eta_changed(fulfillment, previous_eta, bot_reaches: Optional[bool] = None) -> None:
    """Сдвиг срока поставки — важное. Ключ — от изменения, а не от даты: возврат на прежнюю дату тоже сообщается."""
    deal = fulfillment.deal
    eta = fulfillment.expected_delivery_date.isoformat() if fulfillment.expected_delivery_date else ""
    previous = previous_eta.isoformat() if hasattr(previous_eta, "isoformat") else str(previous_eta or "")
    notify(
        "delivery_eta_changed",
        company=deal.company,
        object_id=deal.pk,
        object_number=_deal_ref(deal),
        params={"deal": _deal_ref(deal), "eta": eta, "previous_eta": previous},
        link=f"/deals/{deal.pk}",
        dedup=f"{fulfillment.pk}:{previous}>{eta}:{_change_stamp(fulfillment)}",
        bot_reaches=bot_reaches,
        document_contact_ids=_document_contacts(deal),
    )


def manager_replied(message) -> None:
    """Ответ менеджера в чате кабинета (CHAT-1, `crm.cabinet.message_sent`) — колокольчик всем контактам компании.

    Письмо — через 10 минут, если не прочитано (в колокольчике или в чате) и контакт не был в кабинете; тому, кто сейчас в
    чате, — только лента. Бот CRM ответы канала `cabinet` в Telegram не шлёт, поэтому письмо получает и контакт с Telegram
    (временное решение архитектора, DECISIONS 2026-11-04). Объект — чат, `id` — сообщение (прочтение ленты до него гасит
    уведомление).
    """
    from .notices import present_contacts

    company = message.company
    present = present_contacts(company.pk)
    notify(
        "manager_replied",
        company=company,
        object_id=message.pk,
        object_number="",
        params={"author": message.author_name or ""},
        link="/messages",
        dedup=f"{message.pk}",
        bot_reaches=False,
        email_skip={contact_id: "present" for contact_id in present},
    )


def partner_order_sent(order, *, contact_ids=None) -> list:
    """Заказ поставщику отправлен — ждёт подтверждения (колокольчик и письмо контактам партнёра).

    Возвращает созданные уведомления: по каналу видно, кому ушло письмо со ссылкой (ДК-5 — оно единственное по заказу).
    `contact_ids` — кому писать: подтвердить заказ могут только контакты с этим правом."""
    from .access import company_access

    company = getattr(order, "supplier", None)
    if company is None:
        return []
    _roles, modules = company_access(company.pk)
    if "my_products" not in modules:
        return []
    number = order.number or f"PO-{order.pk}"
    rows = notify(
        "partner_order_sent",
        company=company,
        object_id=order.pk,
        object_number=number,
        params={"number": number},
        link=f"/partner/orders?orderId={order.pk}",
        dedup=f"{order.pk}:sent",
        bot_reaches=False,
        contact_ids=contact_ids,
    )
    return rows


def partner_rfq_sent(price_request, *, email_skip=None, contact_ids=None) -> int:
    """Число строк ленты, созданных `partner_rfq_notices`."""
    return len(partner_rfq_notices(price_request, email_skip=email_skip, contact_ids=contact_ids))


def partner_rfq_notices(price_request, *, email_skip=None, contact_ids=None) -> list:
    """Запрос цены направлен поставщику — ждёт ответа (колокольчик и письмо контактам партнёра).

    Возвращает созданные уведомления (ДК-5: по каналу видно, кому ушло письмо со ссылкой). `email_skip` — контакты, которым
    письмо не нужно (нет права отвечать): колокольчик у них остаётся."""
    from .access import company_access

    company = getattr(price_request, "supplier", None)
    if company is None:
        return []
    _roles, modules = company_access(company.pk)
    if "my_products" not in modules:
        return []
    # Что запрашиваем — часть темы после «—» (СЦ-10: без номера нашего проекта); длинное — с многоточием.
    ref = (price_request.subject or "").rsplit(" — ", 1)[-1].strip() or f"RFQ-{price_request.pk}"
    if len(ref) > 100:
        ref = ref[:99].rstrip() + "…"
    rows = notify(
        "partner_rfq_sent",
        company=company,
        object_id=price_request.pk,
        object_number=ref,
        params={"number": ref},
        link=f"/partner/orders?view=rfq&rfqId={price_request.pk}",
        dedup=f"{price_request.pk}:sent",
        bot_reaches=False,
        email_skip=email_skip,
        contact_ids=contact_ids,
    )
    return rows


def partner_goods_received(receipt) -> list:
    """Склад принял поставку по заказу — колокольчик контактам партнёра."""
    from .access import company_access

    order = getattr(receipt, "order", None)
    if order is None:
        return []
    company = getattr(order, "supplier", None)
    if company is None:
        return []
    _roles, modules = company_access(company.pk)
    if "my_products" not in modules:
        return []
    number = order.number or f"PO-{order.pk}"
    doc = receipt.supplier_doc or str(receipt.pk)
    rows = notify(
        "partner_goods_received",
        company=company,
        object_id=order.pk,
        object_number=number,
        params={"number": number, "receipt": doc},
        link=f"/partner/orders?orderId={order.pk}",
        dedup=f"{receipt.pk}:received",
        bot_reaches=False,
    )
    return rows


def contract_renewed(contracts, company, *, until: str) -> list:
    """ДС-1: срок договора продлён (сам или по соглашению). Одно уведомление на компанию и новую дату окончания: в нём
    номера всех продлённых договоров; ключ повтора — те же договоры и дата (повторная отправка строк не добавляет)."""
    first = contracts[0]
    template = first.template
    text = ((template.renewal_notice or {}) if template is not None else {}).get("ru", "")
    ids = "-".join(str(c.pk) for c in contracts)
    return notify(
        "contract_renewed",
        company=company,
        object_id=first.pk,
        object_number=first.number,
        params={
            "number": ", ".join(c.number for c in contracts),
            "until": until,
            "count": len(contracts),
            "note": text,
        },
        link="/contracts",
        dedup=f"{company.pk}:{until}:{ids}",
    )


def contract_renewal_declined(contract) -> None:
    """ДС-1: компания отказалась от продления — договор закончится в конце срока."""
    until = contract.valid_until.isoformat() if contract.valid_until else ""
    notify(
        "contract_renewal_declined",
        company=contract.deal.company,
        object_id=contract.pk,
        object_number=contract.number,
        params={"number": contract.number, "until": until},
        link="/contracts",
        dedup=f"{contract.pk}:{until}",
    )


def contract_remark_answered(contract, text: str) -> None:
    """ДП-1: компания ответила на замечания клиента своей редакцией — текст ответа виден в «Договорах»."""
    notify(
        "contract_remark_answered",
        company=contract.deal.company,
        object_id=contract.pk,
        object_number=contract.number,
        params={"number": contract.number, "text": (text or "")[:300]},
        link="/contracts",
        dedup=f"{contract.pk}:{contract.remarks.count()}:answered",
    )


def contract_awaiting_signature(contract) -> None:
    """ДП-1: редакция принята — осталось подписание."""
    notify(
        "contract_awaiting_signature",
        company=contract.deal.company,
        object_id=contract.pk,
        object_number=contract.number,
        params={"number": contract.number},
        link="/contracts",
        dedup=f"{contract.pk}:{contract.remarks.count()}:agreed",
    )


def _contract_notice(kind: str, contract, dedup: str) -> list:
    return notify(
        kind,
        company=contract.deal.company,
        object_id=contract.pk,
        object_number=contract.number,
        params={"number": contract.number},
        link=f"/contracts?focus={contract.pk}",
        dedup=dedup,
    )


def contract_sent(contract) -> None:
    """CONTRACT-SIGN-1: the draft went to the client. A revised edition is sent again and rings again."""
    _contract_notice("contract_sent", contract, f"{contract.pk}:{contract.updated_at.isoformat()}")


def contract_your_signature(contract) -> None:
    """CONTRACT-SIGN-1: the edition is agreed and our signature is on it, the client's signature is what is missing.
    Does nothing in every other state, so each path that may reach this one can simply call it."""
    if not projections.contract_awaits_client_signature(contract):
        return
    _mark("contract_your_signature", contract, f"{contract.pk}:{contract.manager_signed_at.isoformat()}")


def contract_signed(contract) -> None:
    """CONTRACT-SIGN-1: signed by both sides."""
    _mark("contract_signed", contract, f"{contract.pk}:signed")


def _mark(kind: str, contract, dedup: str) -> None:
    """Отметка только в Кабинете: письма нет, поэтому в журнал проекта её пишем сами (OUT-A2)."""
    from .auto_messages import record_bell

    sent = _contract_notice(kind, contract, dedup)
    record_bell(contract.deal, kind=kind, notices_sent=sent, object_number=contract.number)
