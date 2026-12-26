"""КОЛОКОЛ-3: сделанное уходит из «Требуют действия» у всех ролей (ui-standard §17.5).

Уведомление ERP ждёт действия, пока причина есть. Когда причина снята (счёт выставлен, расчёт готов, заказ принят,
претензия закрыта), строка прочитана. Правила — таблица `_GONE`: код события → «причина снята?» по самой строке.
Нет документа или параметра — причину не снимаем. Так же, как `mail_failure.reconcile`, сверка идёт при чтении списка
и трогает только непрочитанное; прочитанное человеком не возвращается.
"""

from datetime import timedelta
from functools import cached_property
from typing import Callable

from notifications.models import Notification


def _moot(deal) -> bool:
    """CLAIM-LATE-2: a costing task or a draft invoice asks for nothing on a lost deal or a completed project. The BFF
    no longer closes rows with a rule here by the project step, so the rule says it itself."""
    from crm.constants import DealStageCode
    from crm.services.projects import project_is_done

    if deal is None or deal.stage_id is None:
        return False
    return deal.stage.code == DealStageCode.CLOSED_LOST or project_is_done(deal)


def _invoice_issued(row: Notification) -> bool:
    from finance.models import Invoice

    from crm.constants import InvoiceStatusCode

    if _moot(row.deal):
        return True
    invoice = Invoice.objects.filter(number=str(_param(row, "number"))).select_related("status").first()
    return invoice is not None and getattr(invoice.status, "code", "") != InvoiceStatusCode.DRAFT


def _calc_stage_kept(row: Notification) -> bool:
    """Сделка при назначении не стояла в «Расчёте» (стадия «не изменена резолюцией»: ушла дальше или переход не вышел)."""
    from crm.models import ActivityLog

    if "calc_open" in (row.event_params or {}):  # новые строки: признак записан при назначении
        return not row.event_params["calc_open"]
    # Старые строки: по журналу сделки — запись «стадия не изменена» в те же минуты, что и задание.
    return ActivityLog.objects.filter(
        deal_id=row.deal_id,
        event_code="deal.calc_stage_kept",
        timestamp__gte=row.created_at,
        timestamp__lte=row.created_at + timedelta(minutes=5),
    ).exists()


def _calc_done(row: Notification) -> bool:
    """Задание на расчёт выполнено по факту, а не по стадии сделки: расчёт сдан директору (КП вышло из черновика) или
    визы зон исполнителя на месте. Сделка, что при назначении стояла не в «Расчёте», стадией не закрывается."""
    from crm.constants import DealStageCode, QuoteStatusCode
    from crm.services import calc_tasks, calc_waiting, zone_access
    from crm.services.calculation import calc_of, calc_quote, is_signed, zone_of

    deal = row.deal
    if deal is None or deal.stage_id is None:
        return False
    if _moot(deal):
        return True
    kept = _calc_stage_kept(row)
    if not kept and deal.stage.code != DealStageCode.CALCULATING:
        return True  # сделка ушла из расчёта (КП клиенту, договор, закрыта): считать больше нечего
    task = calc_tasks.latest_task(deal.id)
    if task is None:
        return False
    missing = None
    if row.event_code == calc_tasks.EXECUTOR_MISSING:
        # CALC-SIGNAL-1: closed by its own fact — no needed zone of the row still waits for an executor
        missing = set(calc_tasks.open_executor_zones(deal, task, _param(row, "zones") or []))
        if not missing:
            return True
    if missing is None and _zones_gone_to_others(row, task):
        return True  # ZONE-EXEC-1: every zone of the row is in somebody else's hands now
    quote = calc_quote(deal)
    if quote is None:
        return False
    # A reminder asks for the visas missing when it was sent; a task also for those a new resolution asks to redo
    since = None if row.event_code == calc_waiting.REMINDED else row.created_at
    if quote.status_id and quote.status.code != QuoteStatusCode.DRAFT and _left_draft_after(quote, row):
        return True  # «Расчёт готов»: КП у директора, отправлено клиенту или дальше — после этого задания
    if missing is not None:
        zones = missing  # a holder may sign without being named: the work is done then too
    else:
        zones = set(
            task.assignees.filter(user_id=row.user_id, zone__in=["goods", "services"]).values_list("zone", flat=True)
        )
        held = set(zone_access.free_zones_held(task, row.user_id))  # RESP-CALC: держатель свободной зоны
        told = _param(row, "zones")
        zones |= held
        if told is not None:
            zones &= set(told)  # a row waits only for the zones it was about
    items = [item for item in quote.items.billable().select_related("product", "calc") if zone_of(item) in zones]
    return bool(items) and all(
        is_signed(item) and (since is None or calc_of(item).visa_at >= since)  # type: ignore[union-attr]
        for item in items
    )


def _zones_gone_to_others(row: Notification, task) -> bool:
    """«Задание на расчёт» asks for nothing once each of its zones has an executor who can act and it is not this
    person: a colleague took the zone, was named to it, or a resolution replaced the list. A row of two zones stays
    while one of them is still the person's or nobody's."""
    from crm.services import calc_tasks

    told = _param(row, "zones")
    if not told:
        return False
    named: dict[str, set[int]] = {}
    for _crm_id, zone, user_id in calc_tasks.visa_assignees(task, persist=False, acting_only=True):
        if user_id:
            named.setdefault(zone, set()).add(user_id)
    return all(zone in named and row.user_id not in named[zone] for zone in told)


# События журнала, которыми КП выходит из черновика (проверено по коду, все пути к директору):
# - «Расчёт готов» (`calculation.mark_ready`) → `request_director_approval` → `quote.sent_to_director` (журнал КП)
#   и `calc.ready` (журнал сделки);
# - отправка на согласование без проверяющих (`QuoteLifecycle.submit_for_review`) → `quote.submitted_for_review`,
#   затем `request_director_approval` → `quote.sent_to_director`;
# - последняя виза цепочки (`approvals`) → `request_director_approval` → `quote.sent_to_director`;
# - отправка на согласование с проверяющими → `quote.submitted_for_review` (директор позже, но КП уже не черновик).
_QUOTE_LEFT_DRAFT = ("quote.submitted_for_review", "quote.sent_to_director")


def _left_draft_after(quote, row: Notification) -> bool:
    """КП вышло из черновика после задания. КП могло существовать до назначения (расчёт взял готовое, «взять в работу»
    создало его раньше резолюции), поэтому по времени создания КП нельзя: смотрим журнал — отправку на согласование,
    передачу директору в КП и «Расчёт готов» в сделке."""
    from django.db.models import Q

    from crm.models import ActivityLog

    if quote.created_at >= row.created_at:
        return True  # КП создано уже по этому заданию, и оно не черновик
    return ActivityLog.objects.filter(
        Q(entity_type="quote", entity_id=quote.id, event_code__in=_QUOTE_LEFT_DRAFT)
        | Q(entity_type="deal", entity_id=quote.deal_id, event_code="calc.ready"),
        timestamp__gte=row.created_at,
    ).exists()


def _order_received(row: Notification) -> bool:
    from supply.models import OrderStatus, SupplierOrder

    order = SupplierOrder.objects.filter(number=str(_param(row, "number"))).first()
    return order is not None and order.status in (OrderStatus.RECEIVED, OrderStatus.CANCELLED)


def _dispute_settled(row: Notification) -> bool:
    from sales.models import DeliveryLineStatus

    wanted = str(_param(row, "line_no"))
    lines = row.deal.delivery_lines.all() if row.deal is not None else []  # prefetched by `reconcile`
    line = next((line for line in lines if str(line.line_no) == wanted), None)
    return line is not None and line.status != DeliveryLineStatus.DISPUTED


def _shipment_no_longer_disputed(row: Notification) -> bool:
    from crm.constants import FulfillmentStatusCode

    if _param(row, "status_code") != FulfillmentStatusCode.DISPUTED:
        return False  # «отгружен», «принят»: сообщение, действия не ждёт и в «Требуют» не числится
    fulfillment = getattr(row.deal, "fulfillment", None)  # prefetched by `reconcile`
    return fulfillment is not None and getattr(fulfillment.status, "code", "") != FulfillmentStatusCode.DISPUTED


def _request_taken(row: Notification) -> bool:
    """«Новая заявка»: у того, кто назначает, снята, когда у заявки есть действующий ответственный (не он); у
    ответственного — когда заявка ушла из стадий заявки, то есть за неё взялись или её закрыли."""
    from crm.constants import DealStageCode
    from crm.services.deal_recipients import responsible_seller_ids

    deal = row.deal
    if deal is None:
        return False
    lead = responsible_seller_ids(deal)
    if lead and row.user_id not in lead:
        return True
    waiting = (DealStageCode.DRAFT, DealStageCode.KYC_PENDING, DealStageCode.RFQ_OPEN)
    return deal.stage_id is not None and deal.stage.code not in waiting and not _costing_not_started(deal)


def _costing_not_started(deal) -> bool:
    """RESP-3: with the resolution off a request is born in «Расчёт» — the stage says nothing yet. It still waits for
    its lead until somebody starts the costing."""
    from crm.constants import DealStageCode
    from crm.services.calculation import calc_quote

    if deal.stage.code != DealStageCode.CALCULATING:
        return False
    return deal.calc_tasks.filter(eds_letter_id__isnull=True).exists() and calc_quote(deal) is None


def _contract_signature_given(row: Notification) -> bool:
    """SIGN-NEXT-1: «Требуется ваша подпись» leaves once this side has signed, or nobody is waited for any more."""
    from crm.constants import ContractStatusCode
    from crm.models import Contract
    from crm.services.contract_flow import signed_by_us

    contract = (
        Contract.objects.filter(deal_id=row.deal_id, number=str(_param(row, "number"))).select_related("status").first()
    )
    if contract is None:
        return False
    if contract.status_code in (ContractStatusCode.SIGNED, ContractStatusCode.CANCELLED):
        return True
    if row.deal is not None and row.user_id == row.deal.client_id:
        return contract.client_signed_at is not None
    return signed_by_us(contract)


def _param(row: Notification, key: str):
    params = row.event_params if isinstance(row.event_params, dict) else {}
    return params.get(key)


_GONE: dict[str, Callable[[Notification], bool]] = {
    "rfq.new": _request_taken,
    "invoice.draft_created": _invoice_issued,
    "deal.calc_assigned": _calc_done,
    "deal.calc_executor_missing": _calc_done,
    "calc.waiting_reminded": _calc_done,
    "supplier_order.partner_shipped": _order_received,
    "delivery.line_disputed": _dispute_settled,
    "fulfillment.status_changed": _shipment_no_longer_disputed,
    "contract.signature_required": _contract_signature_given,
}


_DISPUTE_EVENTS = ("delivery.line_disputed", "fulfillment.status_changed")


class ClaimAnswer:
    """CLAIM-LATE-3: what the rows of one answer share about claims — read once, not per row."""

    def __init__(self):
        self._closers: dict = {}

    def may_close(self, row: Notification) -> bool:
        from crm.services.deal_recipients import ClaimClosers

        if row.deal is None:
            return False
        closers = self._closers.get(row.user_id)
        if closers is None:
            closers = self._closers[row.user_id] = ClaimClosers(row.user)
        return closers(row.deal)

    @cached_property
    def holders(self) -> list[dict]:
        from crm.services.projects import mark_holders

        return [{"name": person["name"], "assign": bool(person.get("assign"))} for person in mark_holders()]


def _nothing_to_send(row: Notification) -> bool:
    """A price request is excluded: its recipient still has work — to create a new one."""
    from portal.models import DocumentLink
    from portal.services.doc_links import resend_possible

    kind = row.event_code.removesuffix(".link_closed")
    doc_id = _param(row, "doc_id")
    if kind == "price_request" or doc_id is None:
        return False
    model = DocumentLink._meta.get_field(kind).related_model
    doc = model.objects.filter(pk=doc_id).first()
    return doc is not None and not resend_possible(kind, doc)


def open_work(row: Notification, claims: ClaimAnswer) -> bool | None:
    """CLAIM-LATE-2: does the row stay open until its own fact closes it (`_GONE`), whatever the project step?
    `None` — no rule of its own (the reader of the list decides), or the row is already read and asks for nothing;
    `False` — its recipient cannot do the work, so it is news for them and not a task; `True` — their open work."""
    from crm.constants import FulfillmentStatusCode

    code = row.event_code
    if code.endswith(".link_closed"):
        # WAY-OUT-3: nothing to send any more — the row is news, not a task
        return False if _nothing_to_send(row) else None
    if row.is_read or code not in _GONE:
        return None
    if code == "fulfillment.status_changed" and _param(row, "status_code") != FulfillmentStatusCode.DISPUTED:
        return None
    if code in _DISPUTE_EVENTS:
        return claims.may_close(row)
    return True


def handled_by(row: Notification, claims: ClaimAnswer) -> list[dict]:
    """CLAIM-LATE-2: whom the reader of a claim is told about when they cannot close it themselves — names only."""
    if row.event_code != "delivery.line_disputed" or open_work(row, claims) is not False:
        return []
    return claims.holders


def reconcile(user) -> int:
    """Снимает непрочитанные строки пользователя, у которых причина снята; возвращает, сколько снято."""
    rows = (
        Notification.objects.filter(user=user, is_read=False, event_code__in=list(_GONE))
        .select_related("deal", "deal__stage", "deal__fulfillment", "deal__fulfillment__status")
        .prefetch_related("deal__delivery_lines")
    )
    done = [row.pk for row in rows if _GONE[row.event_code](row)]
    return Notification.objects.filter(pk__in=done).update(is_read=True) if done else 0
