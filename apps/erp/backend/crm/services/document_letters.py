"""Письмо с документом по ссылке получателя (ДК-3, ADR-0030): договор, счёт, акт — как КП.

Одно письмо на получателя: PDF во вложении и одна кнопка на личную ссылку в Кабинете (`/d/<токен>`), выпущенную именно
ему. Получатели — контакты сделки и те, кому уже уходили документы сделки (`doc_links.deal_recipients`), а не прежние
участники компании в ERP. Письмо уходит после коммита, по одной задаче на получателя (адреса друг другу не видны), и не
может уронить операцию, ради которой отправлено: сбой почты — в лог, документ остаётся выданным.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException

from core.cache import CacheUnavailable

logger = logging.getLogger(__name__)


class LinkNotCreated(APIException):
    """Получатель, названный в окне «Отправка», не получил своего канала: откатывается вся отправка (OUT-C)."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "SEND_LINK_FAILED"
    default_code = "send_link_failed"


def email_document(kind: str, doc, *, reminder: bool = False) -> int:
    """Поставить письма с документом в очередь после коммита; возвращает число получателей.

    Счёт, договор и акт — только внутри `outbox.permit` (окно «Отправка» подтверждено человеком, OUTBOX); без разрешения
    письмо не уходит и пишется в лог. Напоминание по таймеру (`reminder`) — прежним путём.
    """
    from portal.services import doc_links
    from portal.services.doc_link_kinds import spec_of

    from . import outbox

    if kind in outbox.WINDOW_KINDS and not reminder and not outbox.permitted(kind, doc.pk):
        logger.warning("%s #%s: letter refused — no confirmed «Отправка» window", kind, doc.pk)
        return 0

    if not reminder and kind in outbox.WINDOW_KINDS:
        send_links_to_bot_only(kind, doc)
    from portal.services import letter_state

    recipients = doc_links.deal_recipients(spec_of(kind).deal(doc))
    doc_id = doc.pk
    sender_id = outbox.sender_id(kind, doc_id)
    if kind in outbox.WINDOW_KINDS:
        # в транзакции отправки: карточка сразу говорит о письмах ЭТОЙ отправки, а не прежней
        letter_state.record_send(kind, doc_id, [email for email, _name in recipients], sender_id)
    if not recipients:
        return 0

    def _enqueue():
        from crm.tasks import send_document_link_email

        for email, name in recipients:
            try:
                send_document_link_email.delay(kind, doc_id, email, name, reminder, sender_id)
            except Exception:  # noqa: BLE001 — недоступный брокер не должен ронять операцию
                logger.exception("%s #%s: document letter was not enqueued", kind, doc_id)
                _tell_not_sent(kind, doc, email, name, sender_id)

    transaction.on_commit(_enqueue)
    return len(recipients)


def _tell_not_sent(kind: str, doc, email: str, name: str, sender_id: int | None = None) -> None:
    """Отказ виден отправителю (колокольчик и строка получателя в карточке), а не только в логе (OUT-D)."""
    from portal.services import doc_delivery

    try:
        with transaction.atomic():
            doc_delivery.letter_not_sent(kind, doc, email, name, sender_id=sender_id)
    except Exception:  # noqa: BLE001 — вызывается после коммита: ронять уже сделанную операцию нечем
        logger.exception("%s #%s: the sender was not told that the letter was not sent", kind, doc.pk)


def letter_lost(kind: str, doc_id: int, email: str, name: str, sender_id: int | None = None) -> None:
    """Задача письма исчерпала повторы: то же, что письмо, не вставшее в очередь, — отказ на карточке и отправителю."""
    from portal.models_doclink import DocumentLink
    from portal.services import letter_state

    doc = _load(kind, doc_id)
    if doc is None:
        return
    send = letter_state.last_send(kind, doc_id)
    gone = DocumentLink.objects.filter(
        kind=kind, recipient_email__iexact=email.strip(), email_log__isnull=False, **{kind: doc}
    )
    if send is not None and gone.filter(created_at__gte=send.timestamp).exists():
        return  # письмо уже ушло в почту, упало что-то после него
    _tell_not_sent(kind, doc, email, name, sender_id)


def send_links_to_bot_only(kind: str, doc) -> int:
    """Получателям без почты — короткая ссылка на документ в бот («звонок», без файла); у кого почта есть, тому та же
    ссылка уходит вместе с письмом (`deliver_document_letter`). Договор, счёт и акт; событие шины — в транзакции отправки.

    Частичной отправки нет: не создалась ссылка хотя бы одному — `LinkNotCreated`, транзакция отправки откатывается."""
    from portal.services import auto_messages, doc_links
    from portal.services.doc_link_kinds import spec_of

    from notifications import mail_failure

    if kind not in ("contract", "invoice", "act"):
        return 0
    spec = spec_of(kind)
    sent = 0
    for contact in doc_links.bot_only_contacts(spec.deal(doc), kind):
        # Получатель назван в окне: либо его канал появляется в той же транзакции, либо откатывается вся отправка.
        try:
            link, raw = doc_links.mint_contact_link(kind, doc, contact)
            published = doc_links.send_link_telegram(link, raw)
        except CacheUnavailable as exc:  # ссылку негде хранить до доставки боту
            raise LinkNotCreated() from exc
        if not published:
            logger.error("%s #%s: telegram link event was not published", kind, doc.pk)
            raise LinkNotCreated()
        sent += 1
        mail_failure.clear_link_failure(kind, doc.pk, contact.name)  # новая ссылка: прежнее «не доставлено» снято
        number = spec.number(doc) or ""
        auto_messages.record_sent(
            spec.deal(doc), title=number, to="", name=contact.name, kind=kind, object_number=number, messenger=True
        )
    return sent


def deliver_document_letter(
    kind: str, doc_id: int, email: str, name: str, reminder: bool = False, sender_id: int | None = None
) -> dict:
    """Выпустить ссылку получателя и отправить письмо с PDF; вызывается задачей `crm.send_document_link_email`."""
    from portal.services import doc_delivery, doc_links
    from portal.services.doc_link_kinds import spec_of

    from crm.services.request_executor import reply_to_for, signature_request
    from crm.templatetags.document_format import money
    from notifications import mail_failure
    from notifications.emails import email_brand, send_templated_email
    from notifications.models import EmailLog

    spec = spec_of(kind)
    doc = _load(kind, doc_id)
    if doc is None or not spec.visible(doc):
        return {"kind": kind, "id": doc_id, "status": "skipped_not_visible"}

    if not spec.pdf_file(doc):
        from crm.tasks import _render_pdf_for

        _render_pdf_for(kind, doc_id)
        doc = _load(kind, doc_id)
    attachments = []
    pdf = spec.pdf_file(doc) or doc.pdf_file
    if pdf:
        try:
            pdf.open("rb")
            attachments = [(_pdf_name(kind, doc), pdf.read(), "application/pdf")]
        finally:
            pdf.close()

    link, raw = doc_links.mint_document_link(kind, doc, email, name, created_by=_employee(sender_id))
    code = spec.currency_code(doc)
    language = link.contact.language if link.contact is not None else None
    context = {
        "kind": kind,
        "reminder": reminder,
        "recipient_name": name,
        "seller_name": spec.seller_name(doc),
        "number": spec.number(doc),
        "total": money(spec.total(doc), code),
        "public_link": doc_links.build_url(raw),
        **_facts(kind, doc, code, money),
        **email_brand(doc_links._seller_company(link)),
    }
    # письмо и его связь со ссылкой — одной транзакцией: отказ почты не должен прийти раньше связи
    with transaction.atomic():
        log = send_templated_email(
            "document_link_sent",
            context,
            to=[email.strip().lower()],
            channel="transactional",
            language=language,
            reply_to=reply_to_for(doc.deal),
            signature=signature_request(doc.deal),
            attachments=attachments,
            ref=(kind, doc_id),  # отказ почты вернётся отправителю документа (notifications.mail_failure)
            fail_silently=True,
        )
        if isinstance(log, EmailLog) and log.pk:
            link.email_log_id = log.pk
            link.save(update_fields=["email_log"])
    if getattr(log, "status", "") == EmailLog.STATUS_FAILED:
        # письмо не передано почте: ссылка, которой нет у получателя, не остаётся живой (повторная отправка выпустит новую)
        link.revoked_at = timezone.now()
        link.save(update_fields=["revoked_at"])
        doc_delivery.mark(link.pk, doc_delivery.NOT_ACCEPTED)
        mail_failure.notify_sender(kind, str(doc_id), [email], doc_delivery.NOT_ACCEPTED, sender=link.created_by)
        return {"kind": kind, "id": doc_id, "status": "failed", "to": email}
    try:  # ДК-4: та же ссылка — в бот, если у получателя привязан Telegram; письмо уже ушло, сбой бота его не отменяет
        doc_links.send_link_telegram(link, raw)
    except Exception:  # noqa: BLE001
        logger.exception("%s #%s: telegram link event failed for %s", kind, doc_id, email)
    mail_failure.clear_link_failure(kind, doc_id, name)
    from portal.services import auto_messages

    # OUT-A2: автоматическое письмо ушло — исполнитель сделки видит его в журнале проекта
    auto_messages.record_sent(
        doc.deal,
        title=" ".join(str(log.subject or "").split()) or spec.number(doc),
        to=email,
        name=name,
        kind=kind,
        object_number=spec.number(doc) or "",
    )
    return {"kind": kind, "id": doc_id, "status": "sent", "to": email}


def _employee(user_id: int | None):
    from accounts.models import CustomUser

    return CustomUser.objects.filter(pk=user_id).first() if user_id else None


def _facts(kind: str, doc, code: str, money) -> dict:
    if kind != "invoice":
        return {}
    from portal import projections

    due = projections.invoice_due_date(doc)
    return {
        "due_date": due.strftime("%d.%m.%Y") if due else "",
        "balance_due": money(doc.balance_due, code),
    }


def _load(kind: str, doc_id: int):
    from crm.models import Act, Contract, Invoice

    model = {"contract": Contract, "invoice": Invoice, "act": Act}[kind]
    return model.objects.select_related("deal__company", "deal__contact", "deal__client").filter(pk=doc_id).first()


def _pdf_name(kind: str, doc) -> str:
    number = (doc.number or str(doc.pk)).replace("/", "-")
    return f"{number}.pdf"
