"""Выпуск и отправка акта клиенту — только из окна «Отправка» (OUTBOX, DECISIONS 2026-12-15 п. 3).

Выпуск (`billing.generate_act`, `billing.reissue_act`) контрагенту не пишет ничего. Письмо с актом, уведомление Кабинета и
сам акт в Кабинете (`sent_to_client_at`) появляются здесь и только по подписи окна (`token`). Выпустить без подписи можно,
лишь когда отправлять некому («Только выпустить»): иначе отказ `SEND_CONFIRMATION_REQUIRED`.

Функции отдают `(акт, None)` или `(None, код)`; отказ окна (`SEND_*`) ничего не выпускает и не отправляет.
"""

from __future__ import annotations

from typing import Optional, Tuple

from django.db import transaction
from django.utils import timezone

from ..constants import ActStatusCode
from . import outbox

Result = Tuple[Optional[object], Optional[str]]


def _subject(invoice) -> str:
    """К чему подписано окно выпуска: счёт в его нынешней версии и последний акт по нему. Выпуск, аннулирование или
    изменённая сумма делают прежнюю подпись негодной."""
    last = invoice.acts.order_by("-pk").values_list("pk", flat=True).first()
    return f"invoice:{invoice.pk}:{invoice.updated_at.isoformat()}:{last}"


def _draft(invoice):
    """Акт, которого ещё нет: черновик без записи в базу — ради получателей и темы письма."""
    from ..models import Act

    return Act(deal=invoice.deal, contract=invoice.contract, invoice=invoice)


def _invoice(invoice_id: int):
    from ..models import Invoice

    return Invoice.objects.select_related("contract__quote", "deal").filter(pk=invoice_id).first()


def _has_act(invoice) -> bool:
    return invoice.acts.exclude(status__code=ActStatusCode.CANCELLED).exists()


def window_before_issue(invoice_id: int) -> Result:
    """Окно перед «Выпустить акт»: кому уйдёт акт по этому счёту."""
    invoice = _invoice(invoice_id)
    if invoice is None:
        return None, "NOT_FOUND"
    if _has_act(invoice):
        return None, outbox.NOT_SENDABLE
    return outbox.window("act", _draft(invoice), _subject(invoice)), None


def window_for(act) -> Result:
    """Окно существующего акта: выпущенный (отправить или напомнить) и возвращённый (выпустить заново)."""
    returned = act.status_code == ActStatusCode.DRAFT and act.rejection_reason
    if act.status_code != ActStatusCode.ISSUED and not returned:
        return None, outbox.NOT_SENDABLE
    return outbox.window("act", act), None


def _refusal(doc, token: Optional[str], subject: str = "") -> Optional[str]:
    """Без подписи окна — только акт, который никому не уходит; с подписью — показанное равно тому, что уйдёт."""
    if token is None:
        return None if outbox.reaches_nobody("act", doc) else outbox.CONFIRMATION_REQUIRED
    if code := outbox.confirmed("act", doc, token, subject):
        return code
    # некому: признак «передан клиенту» без единого получателя был бы неправдой
    return outbox.NO_RECIPIENTS if outbox.reaches_nobody("act", doc) else None


@transaction.atomic
def issue_act_from_window(invoice_id: int, user, token: Optional[str]) -> Result:
    """«Выпустить акт»: выпуск и отправка одним подтверждением окна."""
    from ..models import Invoice
    from .billing import generate_act

    # два нажатия идут по очереди: второе видит уже выпущенный акт
    Invoice.objects.select_for_update().filter(pk=invoice_id).first()
    invoice = _invoice(invoice_id)
    # акт уже есть (или счёта нет) — отказ называет `generate_act`, окно тут ни при чём
    if invoice is not None and not _has_act(invoice):
        if code := _refusal(_draft(invoice), token, _subject(invoice)):
            return None, code
    act, error = generate_act(invoice_id, actor=user)
    if error or token is None:
        return act, error
    return _deliver(act, user), None


@transaction.atomic
def reissue_act_from_window(act_id: int, user, token: Optional[str]) -> Result:
    """«Выпустить заново» возвращённый акт: выпуск и отправка одним подтверждением окна."""
    from .billing import _locked_act, act_viewer_side, reissue_act

    act = _locked_act(act_id)
    if act.status_code == ActStatusCode.DRAFT and act_viewer_side(user, act) == "issuer":
        if code := _refusal(act, token):
            return None, code
    fresh, error = reissue_act(act_id, user)
    if error or token is None:
        return fresh, error
    return _deliver(fresh, user), None


@transaction.atomic
def send_act(act_id: int, user, token: Optional[str]) -> Result:
    """Отправить (или напомнить) выпущенный акт: только с подписью окна «Отправка»."""
    from .act_flow import may_issue_acts
    from .billing import _locked_act, act_viewer_side

    act = _locked_act(act_id)
    if not may_issue_acts(user):
        return None, "MEMBER_REQUIRED_FOR_ACTION"
    if act_viewer_side(user, act) != "issuer":
        return None, "ACT_ISSUER_SIDE_REQUIRED"
    if act.status_code != ActStatusCode.ISSUED:
        return None, outbox.NOT_SENDABLE
    if token is None:
        return None, outbox.CONFIRMATION_REQUIRED
    if code := _refusal(act, token):
        return None, code
    return _deliver(act, user), None


@transaction.atomic
def _deliver(act, sender):
    """Передать акт клиенту. Вызывать после проверки подписи окна, в той же транзакции, под замком строки."""
    from integration.services import document_events, events
    from portal.services import notice_sources

    from .deal_notifications import notify_act_issued
    from .document_letters import email_document

    repeat = act.sent_to_client_at is not None
    if not repeat:  # CRM переводит сделку в «закрытие» по этому событию — с первой отправки, а не с выпуска
        events.publish_act_event("act.issued", act)
    was_visible = document_events.document_was_issued("act", act)
    fields = ["updated_at"]  # `updated_at` входит в подпись окна: после отправки прежняя подпись не действует
    if repeat:
        act.reminder_sent_at = timezone.now()  # ключ новой строки ленты и пауза «Напомнить»
        fields.append("reminder_sent_at")
    else:
        act.sent_to_client_at = timezone.localdate()
        fields.append("sent_to_client_at")
    act.save(update_fields=fields)
    document_events.publish_document_issued("act", act, was_issued=was_visible)
    with outbox.permit("act", act.pk, sender=sender):
        email_document("act", act)
    transaction.on_commit(lambda: notify_act_issued(act))
    notice_sources.act_issued(act, bot_reaches=False, reminder=repeat)
    return act


def mark_delivered_acts() -> int:
    """Отметить переданными акты, письмо с которыми уже уходило клиенту, а признака нет (их выпустила прежняя версия —
    например, после отката выкладки). Идемпотентно; акт, выпущенный «только выпустить», писем не имеет и не меняется."""
    from django.db.models import F, Min, Q

    from ..models import Act

    returned = Q(status__code=ActStatusCode.DRAFT) & ~Q(rejection_reason="")
    rows = (
        Act.objects.filter(Q(status__code=ActStatusCode.ISSUED) | returned, sent_to_client_at__isnull=True)
        # ссылка — после нынешнего выпуска: письмо до возврата не считается отправкой заново выпущенного акта
        .annotate(
            first_link=Min(
                "document_links__created_at",
                filter=Q(issuer_signed_at__isnull=True) | Q(document_links__created_at__gte=F("issuer_signed_at")),
            )
        )
        .filter(first_link__isnull=False)
        .values_list("pk", "first_link")
    )
    marked = 0
    for pk, first_link in list(rows):
        marked += Act.objects.filter(pk=pk, sent_to_client_at__isnull=True).update(
            sent_to_client_at=timezone.localtime(first_link).date()
        )
    return marked
