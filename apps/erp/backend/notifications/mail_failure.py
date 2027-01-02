"""Письмо не дошло (отказ почты): тому, кто его отправил, — строка в «Решениях» с причиной и адресом.

Итог доставки приходит от CRM (`crm.mail.failed`, `mail_bus.apply_mail_result`; CRM узнаёт об отказе из
отчётов о недоставке, `app/services/bounces.py`). КП обрабатывает `mail_bus._apply_quote_result`; здесь —
остальные письма с адресатом-сотрудником: договор, счёт, акт, приглашение в кабинет, заказ поставщику.
Отправитель определяется по объекту письма (`ref`), его в ERP хранят сами документы: автор КП договора,
менеджер сделки счёта и акта, `sent_by` заказа, инициатор приглашения. Нет отправителя — никому: письмо
остаётся в журнале писем, а штат не засыпается чужим отказом.
"""

import logging
from typing import Any, Optional
from urllib.parse import quote as url_quote

logger = logging.getLogger(__name__)

#: Виды `ref`, которые обрабатываются здесь; ключ — код события колокольчика.
EVENT_BY_KIND = {
    "contract": "contract.email_failed",
    "invoice": "invoice.email_failed",
    "act": "act.email_failed",
    "invitation": "invitation.email_failed",
    "supplier_order": "supplier_order.email_failed",
    "delivery": "delivery.email_failed",
    "partner_card": "partner_card.email_failed",
}
#: Те же строки, когда не дошла ссылка в мессенджере (получателю без почты, OUT-D).
LINK_EVENT_BY_KIND = {kind: f"{kind}.link_failed" for kind in ("contract", "invoice", "act")}
LINK_TITLES = {
    "contract": "Ссылка на договор {name} не доставлена",
    "invoice": "Ссылка на счёт {name} не доставлена",
    "act": "Ссылка на акт {name} не доставлена",
}
TITLES = {
    "contract": "Письмо с договором {name} не доставлено",
    "invoice": "Письмо со счётом {name} не доставлено",
    "act": "Письмо с актом {name} не доставлено",
    "invitation": "Приглашение в кабинет не доставлено: {name}",
    "supplier_order": "Письмо с заказом {name} не доставлено",
    "delivery": "Сообщение о поставке по проекту {name} не доставлено",
    "partner_card": "Письмо партнёру о карточке «{name}» не доставлено",
}


#: Коды причин почты и отчётов о недоставке — словами для строки колокольчика.
REASON_TEXT = {
    "domain_not_found": "такого домена нет",
    "mailbox_not_found": "такого ящика нет",
    "mailbox_full": "ящик получателя переполнен",
    "rejected": "почта получателя отклонила письмо",
    "smtp_not_configured": "почта не настроена",
    "secrets_key_missing": "почта не настроена",
    "auth_failed": "почта не приняла логин или пароль",
    "queue_unavailable": "письмо не поставлено в очередь отправки",
    "mail_not_accepted": "почтовый сервис не принял письмо",
    "no_linked_telegram": "у получателя не подключён мессенджер",
    "no_channel": "некому отправить: у людей клиента нет почты с доступом к кабинету и не подключён мессенджер",
    "bot_blocked": "получатель заблокировал бота",
    "bot_not_configured": "бот не настроен",
    "telegram_rejected": "мессенджер не принял сообщение",
    "link_unavailable": "ссылка не дошла до бота",
    "delivery_exhausted": "бот не получил ссылку после всех повторов",
}

#: Совет по классу причины: «проверьте адрес» — только когда виноват адрес. Почта не настроена или не приняла вход —
#: чинится в настройках, и адрес тут ни при чём; ящик занят или отклонил письмо — повтор позже; причина неизвестна —
#: не гадаем, что чинить.
_SETTINGS_CODES = frozenset({"smtp_not_configured", "secrets_key_missing", "auth_failed"})
_ADDRESS_CODES = frozenset({"domain_not_found", "mailbox_not_found"})
_LATER_CODES = frozenset({"mailbox_full", "rejected"})
_CONNECT_CODES = frozenset({"no_linked_telegram", "bot_blocked", "no_channel"})
_AGAIN_CODES = frozenset({"queue_unavailable", "telegram_rejected", "link_unavailable", "delivery_exhausted"})
ADVICE_SETTINGS = "Подключите почту в Настройках (Подключения · Почта), затем отправьте снова."
#: Тому, у кого раздела настроек нет (`admin.system` — администратор, в ERP `is_superuser`), экран не советуем
ADVICE_ASK_ADMIN = "Сообщите администратору."
ADVICE_ADDRESS = "Проверьте адрес и отправьте снова."
ADVICE_LATER = "Отправьте снова позже или на другой адрес."
ADVICE_OTHER = "Отправьте снова позже; причина — в журнале писем."
ADVICE_CONNECT = "Добавьте получателю почту или попросите подключить бота и отправьте снова."
ADVICE_AGAIN = "Отправьте снова позже."
#: Сообщение о поставке повторить нечем: его шлёт система сама при отметке (OUT-C2)
ADVICE_DELIVERY = "Сообщите клиенту сами или добавьте почту контакту."
#: Решение по карточке повторить нечем (SEND-TRUE-2): партнёр видит его в кабинете, почту исправляют в карточке партнёра
ADVICE_PARTNER = "Решение партнёр видит в кабинете. Проверьте адрес в карточке партнёра или сообщите ему сами."
ADVICE_SETTINGS_BOT = "Подключите бота в Настройках (Подключения · Telegram), затем отправьте снова."


def advice_for(code: str, *, can_configure: bool = False) -> str:
    """Совет отправителю по коду причины отказа; действие в настройках — только тому, кому они открыты."""
    if code in _CONNECT_CODES:
        return ADVICE_CONNECT
    if code == "bot_not_configured":
        return ADVICE_SETTINGS_BOT if can_configure else ADVICE_ASK_ADMIN
    if code in _AGAIN_CODES:
        return ADVICE_AGAIN
    if code in _SETTINGS_CODES:
        return ADVICE_SETTINGS if can_configure else ADVICE_ASK_ADMIN
    if code in _ADDRESS_CODES:
        return ADVICE_ADDRESS
    if code in _LATER_CODES:
        return ADVICE_LATER
    return ADVICE_OTHER


def notify_sender(
    kind: str,
    ref_id: str,
    to: list[str],
    reason: str,
    *,
    by_bot: bool = False,
    extra: Optional[dict] = None,
    sender: Any = None,
) -> bool:
    """Строка в колокольчик отправителю; `True` — отправитель найден и уведомлён. `by_bot` — не дошла ссылка бота."""
    resolver = _RESOLVERS.get(kind)
    if resolver is None:
        return False
    found = resolver(ref_id)
    if found is None:
        logger.info("mail failure for %s %s has no sender to tell", kind, ref_id)
        return False
    author, name, link, deal = found
    # кто нажал «Отправить»; не записан или отключён — один ответственный за документ, а не все
    if sender is None or not sender.is_active:
        sender = author
    if sender is None:
        return False
    from notifications.services import notify_user

    address = ", ".join(to)
    code = reason.split(":", 1)[0].strip()
    # незнакомый код может нести ответ почтового сервера — он остаётся в журнале писем, а не в уведомлении
    reason = REASON_TEXT.get(code, "отправить не удалось")
    advice = advice_for(code, can_configure=bool(getattr(sender, "is_superuser", False)))
    if kind == "delivery":
        advice = ADVICE_DELIVERY
    elif kind == "partner_card" and code not in _SETTINGS_CODES:
        advice = ADVICE_PARTNER
    if kind == "invoice" and deal is not None:
        link = _invoice_link(ref_id, sender) or link
    notify_user(
        user=sender,
        title=(LINK_TITLES if by_bot else TITLES)[kind].format(name=name)[:200],
        message=f"{address}: {reason}. {advice}",
        link=link,
        deal=deal,
        type_code="WARNING",
        event_code=(LINK_EVENT_BY_KIND if by_bot else EVENT_BY_KIND)[kind],
        event_params={"number": name, "to": address, "reason": reason, "kind": kind, **(extra or {})},
    )
    return True


Found = Optional[tuple[Any, str, str, Any]]  # (отправитель, как назвать, ссылка, сделка)


def _project_link(deal) -> str:
    return f"/eds/projects/{url_quote(deal.number or f'D-{deal.pk}', safe='')}"


def _invoice_link(ref_id: str, user) -> str:
    """Кто читает счета — на карточку счёта (доступа к проектам у него может не быть), остальным — проект."""
    from crm.services.deal_emails import _invoice_readers

    return f"/eds/payments/{int(ref_id)}?panel=open" if user.pk in _invoice_readers([user.pk]) else ""


def _first_active(*users):
    return next((user for user in users if user is not None and user.is_active), None)


def _document(model_name: str):
    def resolve(ref_id: str) -> Found:
        from crm import models as crm_models

        if not ref_id.isdigit():
            return None
        doc = (
            getattr(crm_models, model_name)
            .objects.select_related("deal__manager", "deal__assigned_to")
            .filter(pk=int(ref_id))
            .first()
        )
        if doc is None:
            return None
        deal = doc.deal
        quote = getattr(doc, "quote", None)
        author = getattr(quote, "prepared_by", None) if quote is not None else None
        sender = _first_active(author, deal.manager, deal.assigned_to)
        return sender, (doc.number or f"#{doc.pk}"), _project_link(deal), deal

    return resolve


def _delivery(ref_id: str) -> Found:
    """Сообщение об отгрузке или доставке: `ref_id` — id сделки; отправитель — кто ведёт сделку."""
    from sales.models import Deal

    if not ref_id.isdigit():
        return None
    deal = Deal.objects.select_related("manager", "assigned_to").filter(pk=int(ref_id)).first()
    if deal is None:
        return None
    return deal.manager or deal.assigned_to, (deal.number or f"#{deal.pk}"), _project_link(deal), deal


def notify_delivery_unreached(deal, names: list[str], stage: str) -> bool:
    """«Отгружено»/«Доставлено» не дойдёт ни до кого: одна строка исполнителю на этап (повтор события не добавляет)."""
    from notifications.models import Notification

    number = deal.number or f"#{deal.pk}"
    sent = Notification.objects.filter(
        event_code=EVENT_BY_KIND["delivery"], event_params__number=number, event_params__stage=stage
    )
    if sent.exists():
        return False
    return notify_sender("delivery", str(deal.pk), names, "no_channel", extra={"stage": stage})


def _invitation(ref_id: str) -> Found:
    """`ref_id` = `<id контакта>:<id сотрудника, отправившего>`; сотрудника нет — менеджер последней сделки компании."""
    from parties.models import Contact

    from accounts.models import CustomUser

    contact_part, _, actor_part = ref_id.partition(":")
    if not contact_part.isdigit():
        return None
    contact = Contact.objects.select_related("company").filter(pk=int(contact_part)).first()
    if contact is None:
        return None
    sender = CustomUser.objects.filter(pk=int(actor_part)).first() if actor_part.isdigit() else None
    if sender is None:
        from crm.models import Deal

        deal = (
            Deal.objects.filter(company_id=contact.company_id)
            .select_related("manager", "assigned_to")
            .order_by("-created_at", "-id")
            .first()
        )
        sender = (deal.manager or deal.assigned_to) if deal is not None else None
    # Экрана контакта по адресу в Платформе нет — без ссылки: причина и адрес в самой строке.
    return sender, (contact.name or contact.email or f"#{contact.pk}"), "", None


def _supplier_order(ref_id: str) -> Found:
    from supply.models import SupplierOrder

    if not ref_id.isdigit():
        return None
    order = SupplierOrder.objects.select_related("sent_by").filter(pk=int(ref_id)).first()
    if order is None:
        return None
    return order.sent_by, order.number, f"/erp/stock/{url_quote(order.number, safe='')}", None


def _partner_card(ref_id: str) -> Found:
    """`ref_id` = `<id карточки>:<id сотрудника, принявшего решение>`."""
    from accounts.models import CustomUser
    from catalog.models import Product

    product_part, _, actor_part = ref_id.partition(":")
    if not product_part.isdigit():
        return None
    product = Product.objects.filter(pk=int(product_part)).first()
    if product is None:
        return None
    sender = _first_active(CustomUser.objects.filter(pk=int(actor_part)).first() if actor_part.isdigit() else None)
    if sender is None and product.source_supplier_id:
        from parties.models import CompanyRelationship, RelationshipRole

        from crm.models import Deal

        # кто ведёт партнёра; у поставщика без сделок это единственный названный ответственный
        relationship = (
            CompanyRelationship.objects.filter(company_id=product.source_supplier_id, role=RelationshipRole.PARTNER)
            .select_related("responsible")
            .first()
        )

        deal = (
            Deal.objects.filter(company_id=product.source_supplier_id)
            .select_related("manager", "assigned_to")
            .order_by("-created_at", "-id")
            .first()
        )
        sender = _first_active(
            relationship.responsible if relationship else None,
            *((deal.manager, deal.assigned_to) if deal is not None else ()),
        )
    link = f"/erp/catalog?part=items&item={product.pk}"
    return sender, " ".join(product.name.split())[:80], link, None


_RESOLVERS = {
    "partner_card": _partner_card,
    "contract": _document("Contract"),
    "invoice": _document("Invoice"),
    "act": _document("Act"),
    "invitation": _invitation,
    "supplier_order": _supplier_order,
    "delivery": _delivery,
}


# КОЛОКОЛ-2: «письмо не доставлено» ждёт действия, пока причина есть. Причина снята, когда письмо ушло
# повторно или документ уже не ждёт письма: заказ передан вручную, подтверждён или отменён; счёт оплачен или
# отменён; акт и договор подписаны или отменены.
_DONE_CODES = {"contract": {"SIGNED", "CANCELLED"}, "invoice": {"PAID", "CANCELLED"}, "act": {"SIGNED", "CANCELLED"}}


def _status_code(obj) -> str:
    return str(getattr(getattr(obj, "status", None), "code", "") or "").upper()


def _cause_gone(kind: str, name: str) -> bool:
    """Документ уже не ждёт письма; документа нет или тип не разобран — причину не снимаем."""
    if kind == "supplier_order":
        from supply.models import OrderStatus, SupplierOrder

        order = SupplierOrder.objects.filter(number=name).select_related("sent_mail").first()
        if order is None:
            return False
        sent_ok = order.sent_mail is not None and order.sent_mail.status == "SENT"
        return (
            order.handed_manually
            or sent_ok
            or order.status
            in (
                OrderStatus.CONFIRMED,
                OrderStatus.RECEIVED,
                OrderStatus.CANCELLED,
            )
        )
    if kind in _DONE_CODES:
        from finance.models import Act, Invoice
        from sales.models import Contract

        model = {"contract": Contract, "invoice": Invoice, "act": Act}[kind]
        doc = model.objects.filter(number=name).select_related("status").first()
        return doc is not None and _status_code(doc) in _DONE_CODES[kind]
    return False


def _unread_failures(user=None):
    from notifications.models import Notification

    codes = [*EVENT_BY_KIND.values(), *LINK_EVENT_BY_KIND.values()]
    qs = Notification.objects.filter(is_read=False, event_code__in=codes)
    return qs.filter(user=user) if user is not None else qs


def reconcile(user) -> int:
    """Снимает строки «не доставлено» пользователя, у которых причина снята; возвращает, сколько снято."""
    done = []
    for row in _unread_failures(user):
        params = row.event_params if isinstance(row.event_params, dict) else {}
        if _cause_gone(str(params.get("kind") or ""), str(params.get("number") or "")):
            done.append(row.pk)
    if not done:
        return 0
    from notifications.models import Notification

    return Notification.objects.filter(pk__in=done).update(is_read=True)


def clear_after_resend(kind: str, ref_id: str, to: list[str]) -> int:
    """Письмо по документу ушло на `to`: прежние строки «не доставлено» этому получателю закрыты.

    У договора, счёта и акта получателей несколько — успех одного не снимает отказ другого.
    """
    if kind in ("invitation", "partner_card"):
        return 0  # у приглашения «имя» — имя контакта, у карточки — название, оба не уникальны; закрываются вручную
    resolver = _RESOLVERS.get(kind)
    found = resolver(ref_id) if resolver is not None else None
    if found is None:
        return 0
    failed = _unread_failures().filter(event_code=EVENT_BY_KIND[kind])
    failed = failed.filter(event_params__kind=kind, event_params__number=found[1])
    if kind in _DONE_CODES or kind == "delivery":  # получателей несколько
        failed = failed.filter(event_params__to__in=[*to, *(address.lower() for address in to)])
    return failed.update(is_read=True)


def clear_link_failure(kind: str, ref_id, recipient: str) -> int:
    """Получателю ушла новая ссылка: «не доставлено» по нему закрыто. Остальных получателей не трогаем."""
    found = _RESOLVERS[kind](str(ref_id)) if kind in LINK_EVENT_BY_KIND else None
    if found is None:
        return 0
    failed = _unread_failures().filter(event_code=LINK_EVENT_BY_KIND[kind], event_params__number=found[1])
    return failed.filter(event_params__to=recipient).update(is_read=True)
