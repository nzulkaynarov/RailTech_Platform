"""Транзакционные письма пути «после контракта» (G3).

До этой волны на отрезке счёт → оплата → закрывающий документ не было НИ ОДНОГО письма —
только уведомления внутри приложения. Это ровно тот случай, когда in-app недостаточно:
покупатель здесь часто внешний контрагент, который в систему может и не зайти, а
«in-app физически не достаёт отсутствующего пользователя».

Почему писем ровно четыре. Бенчмарк (Stripe, Odoo, Xero, QuickBooks, PandaDoc, DocuSign,
Bill.com) сходится на минимуме: счёт выставлен, оплата получена, напоминание о просрочке,
документ ждёт ответа второй стороны. Всё остальное — создание черновика, смены статуса,
доставку, приёмку — эталоны оставляют внутри системы. Это не экономия ради экономии:
репутация домена считается целиком, и жалобы на малоценные письма бьют по доставке
критичных (порог Google/Yahoo — 0,3% жалоб, ориентир 0,1%).

Обвязка одна на все письма: по ОДНОЙ задаче на получателя (компании-конкуренты не должны
видеть адреса друг друга) и только `on_commit` — письмо не должно пережить откат транзакции.
Мёртвый брокер не имеет права свалить бизнес-операцию, ради которой письмо отправляли.
"""

import logging

from django.db import transaction

from notifications.services import deal_path, platform_url
from notifications.text_format import text_money

logger = logging.getLogger(__name__)


def _invoice_readers(user_ids) -> set:
    """Who of them can open an invoice card in the Platform."""
    from finance.views_receivables import READ_PERMISSIONS

    from accounts.models import CustomUser
    from accounts.services.permissions import staff_has_permission

    users = CustomUser.objects.filter(pk__in=list(user_ids))
    return {u.pk for u in users if staff_has_permission(u, READ_PERMISSIONS)}


def _currency_code(invoice) -> str:
    """Код валюты счёта; у счёта без валюты — базовая (`text_money` подставит её сам)."""
    return invoice.currency.code if invoice.currency_id else ""


def _emails_for(user_ids) -> list:
    from accounts.models import CustomUser

    return list(
        CustomUser.objects.filter(pk__in=list(user_ids), is_active=True).exclude(email="").values_list("email", "pk")
    )


def send_deal_email(template: str, context: dict, user_ids, *, deal) -> int:
    """Поставить письмо сотрудникам в очередь после коммита. Возвращает число адресатов.

    `deal` обязателен (ТЕСТ-2): по записи тестовой компании письмо получают только сотрудники с включённым «Показывать
    тестовые»; письма клиенту (Кабинет, `document_letters`) идут другим путём и не затрагиваются."""
    from notifications.gate import staff_recipients

    recipients = _emails_for(staff_recipients(user_ids, deal))
    if not recipients:
        return 0

    def _enqueue():
        from notifications.tasks import send_transactional_email

        for email, user_id in recipients:
            try:
                send_transactional_email.delay(template, context, to=[email], channel="transactional", user_id=user_id)
            except Exception:  # noqa: BLE001 — недоступный брокер не должен ронять операцию
                logger.exception("%s email enqueue failed for %s", template, email)

    transaction.on_commit(_enqueue)
    return len(recipients)


def email_invoice_issued(invoice) -> int:
    """Контактам сделки: счёт выставлен и его ждут к оплате (ДК-3).

    Письмо с PDF и личной ссылкой получателя в Кабинет (`document_letters`), а не прежним участникам компании в ERP.
    Черновик письма НЕ порождает — только выставление.
    """
    from .document_letters import email_document

    return email_document("invoice", invoice)


def email_payment_received(payment) -> int:
    """Ответственному сделки и тому, кто выставил этот счёт: деньги пришли (`payment_recipients`, STAFF-SIGNAL-1).

    Ссылка — на Платформу: у кого есть право на счета — карточка этого счёта, остальным — их проект."""
    from .deal_recipients import payment_recipients

    invoice = payment.invoice
    deal = invoice.deal
    context = {
        "invoice_number": invoice.number,
        "deal_title": deal.title or "",
        "buyer_name": deal.company.name if deal.company_id else "",
        "amount": text_money(payment.amount, _currency_code(invoice)),
        "paid_total": text_money(invoice.amount_paid, _currency_code(invoice)),
        "total": text_money(invoice.total_incl_vat, _currency_code(invoice)),
        "is_fully_paid": invoice.amount_paid >= invoice.total_incl_vat,
    }
    recipients = payment_recipients(payment)
    readers = _invoice_readers(recipients)
    groups = (
        (True, f"/eds/payments/{invoice.pk}?panel=open&tab=payment", [uid for uid in recipients if uid in readers]),
        (False, deal_path(deal), [uid for uid in recipients if uid not in readers]),
    )
    return sum(
        send_deal_email(
            "payment_received",
            context | {"opens_invoice": opens_invoice, "open_url": platform_url(path)},
            user_ids,
            deal=deal,
        )
        for opens_invoice, path, user_ids in groups
        if user_ids
    )


def email_payment_reminder(invoice) -> int:
    """Контактам сделки: срок оплаты прошёл (ДК-3).

    Единственное событие отрезка, где эталоны шлют не одно письмо, а серию (Odoo +15/+30/+40,
    Xero +7/+14/+21). Начинаем с ОДНОГО напоминания — эскалацию добавлять, только если она
    понадобится: лишние письма дороже молчания. Ссылка в письме — новая, на того же получателя.
    """
    from .document_letters import email_document

    return email_document("invoice", invoice, reminder=True)
