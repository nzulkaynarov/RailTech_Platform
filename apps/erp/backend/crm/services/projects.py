"""Проекты (SPEC-v3 §2.1, §7.3 «Все проекты»): сделки с принятым КП и их документы — договор, счета, акт, исполнение.

«Проект» — не отдельная таблица, а срез сделки (`Deal` от `CONTRACT_SIGNED`): ПР-номер наследует номер заявки, шаг
пути (`CONTRACT` → `PAYMENT` → `DONE`) и статус для клиента (`client-statuses.yaml`) выводятся из документов. Читает
только сотрудник компании-владельца (или администратор): покупателей и посторонних в ERP нет (FIX-13). Действия по
документам ведут свои сервисы (`contract_flow`, `act_flow`, `billing`); здесь — чтение и перечень доступных действий,
которые считает СЕРВЕР по статусу и правам зрителя (страница не угадывает).

«Выполнено» (`project_is_done`) — ЕДИНСТВЕННОЕ определение для ERP, склада, CRM, Платформы и Кабинета (решение владельца
2026-11-22): каждый живой акт принят клиентом в Кабинете или подписан сканом, все не отменённые и не черновые счета оплачены,
счёт есть. Приёмка строк поставки клиентом условием не является. Читают его: `deal_execution_is_complete` (флаг сделки),
стадия `won` контракта, `deal_closed_for_stock`, исход и статус запроса в портале; событие `deal.won` уходит в момент, когда
проект стал выполненным (`log_project_done_once`), а не при подписании договора.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from parties import do_not_work, test_companies
from sales.services import deal_numbers, delivery_wait

from core.currency import BASE_CURRENCY

from ..constants import (
    ActStatusCode,
    ContractStatusCode,
    DealStageCode,
    FulfillmentStatusCode,
    InvoiceStatusCode,
    QuoteStatusCode,
)
from ..models import ActivityLog, Contract, Deal
from . import (
    act_flow,
    billing,
    contract_flow,
    contract_original,
    contract_term,
    contract_visas,
    invoice_lifecycle,
    signing_outbound,
)
from .numbering import number_search_q

#: Сделки-проекты: КП принято клиентом (FSM `CONTRACT_SIGNED`) и дальше. Проигранные в срез не входят.
PROJECT_STAGES = (DealStageCode.CONTRACT_SIGNED, DealStageCode.CLOSED_WON)
#: Сколько проектов просматривается за один запрос (срез в памяти: фильтры «шаг» и «с проблемами» выводятся из документов).
SCAN_LIMIT = 1000
STEPS = ("CONTRACT", "PAYMENT", "DONE")
#: События журнала, которые показываются в истории документов проекта.
JOURNAL_PREFIXES = ("contract.", "act.", "invoice.", "project.", "quote.")
#: Решения клиента по строкам поставки и итог претензии (WAY-ACCEPT-1): в истории проекта, рядом с отметками доставки.
DELIVERY_DECISIONS = ("delivery.line_accepted", "delivery.line_disputed", "delivery.line_settled")


def is_staff_reader(user) -> bool:
    """Читает проекты сотрудник компании-владельца или администратор (`sees_all_deals`)."""
    from accounts.services.permissions import sees_all_deals

    return bool(user and user.is_authenticated and sees_all_deals(user))


def project_queryset() -> QuerySet:
    """Сделки-проекты с документами, подгруженными заранее (список идёт без запроса на каждую сделку)."""
    from integration.services.stages import with_stage_facts

    return with_stage_facts(
        Deal.objects.filter(stage__code__in=PROJECT_STAGES).select_related("manager", "assigned_to", "company"),
        contracts=signing_outbound.with_returns(Contract.objects.all()),
    ).order_by("-created_at", "-id")


# ── Документы сделки: «живые» и их слова SPEC ───────────────────────────────────────────────────────────


def _live_contract(deal):
    live = [c for c in deal.contracts.all() if c.status_code != ContractStatusCode.CANCELLED]
    return max(live, key=lambda c: c.id) if live else None


def _live_acts(deal) -> list:
    return [a for a in deal.acts.all() if a.status_code != ActStatusCode.CANCELLED]


def _billable_invoices(deal) -> list:
    return [
        i for i in deal.invoices.all() if i.status_code not in (InvoiceStatusCode.CANCELLED, InvoiceStatusCode.DRAFT)
    ]


def _live_invoices(deal) -> list:
    return [i for i in deal.invoices.all() if i.status_code != InvoiceStatusCode.CANCELLED]


def _accepted_quote(deal):
    approved = [q for q in deal.quotes.all() if q.status_id and q.status.code == QuoteStatusCode.APPROVED]
    return max(approved, key=lambda q: q.version) if approved else None


def invoice_word(invoice) -> str:
    """Слово статуса счёта: `to_issue` (черновик, «К выставлению»), `issued`, `partial`, `paid`, `overdue`, `cancelled`."""
    code = invoice.status_code
    if code == InvoiceStatusCode.ISSUED and invoice.due_date and invoice.due_date < timezone.localdate():
        return "overdue"
    return {
        InvoiceStatusCode.DRAFT: "to_issue",
        InvoiceStatusCode.ISSUED: "issued",
        InvoiceStatusCode.PARTIAL: "partial",
        InvoiceStatusCode.PAID: "paid",
        InvoiceStatusCode.OVERDUE: "overdue",
        InvoiceStatusCode.CANCELLED: "cancelled",
    }.get(code, "issued")


def act_word(act) -> str:
    """Слово статуса акта: `project`, `returned` (возвращён с причиной), `issued`, `signed`, `cancelled`."""
    code = act.status_code
    if code == ActStatusCode.DRAFT:
        return "returned" if act.rejection_reason else "project"
    return {ActStatusCode.ISSUED: "issued", ActStatusCode.SIGNED: "signed", ActStatusCode.CANCELLED: "cancelled"}.get(
        code, "project"
    )


# ── Шаг, «Выполнено», статус для клиента, проблемы ──────────────────────────────────────────────────────


def project_is_done(deal) -> bool:
    """Единое «проект выполнен»: акт принят клиентом в Кабинете или подписан сканом и все счета оплачены (SPEC-v3 §2.3 шаг 7).

    Без акта или без счёта проект не выполнен; аннулированные и черновые документы не в счёт. Работает на prefetch
    `acts__status` и `invoices__status`.
    """
    invoices = _billable_invoices(deal)
    if not invoices or any(i.status_code != InvoiceStatusCode.PAID for i in invoices):
        return False
    acts = _live_acts(deal)
    return bool(acts) and all(a.status_code == ActStatusCode.SIGNED for a in acts)


PROJECT_DONE = "project.done"


@transaction.atomic
def log_project_done_once(deal, actor=None) -> bool:
    """Проект стал «Выполнено» (акт подписан и счета оплачены): ровно одна запись `project.done` в журнале сделки.

    Зовётся из каждого места, где проект может стать выполненным: скан подписанного акта
    (`act_flow.attach_act_scan`), приёмка акта заказчиком в портале (`billing.sign_act`), оплата счёта
    (`billing.record_payment`), отмена неоплаченного счёта и аннулирование открытого акта (остальное уже закрыто), переход
    сделки в `CLOSED_WON` (проект выполнен раньше договора) — порядок «акт, потом оплата» и «оплата, потом акт» даёт один результат. Строка сделки
    берётся под `select_for_update`: две транзакции, каждая из которых записала своё условие, проверяют итог по очереди,
    и вторая видит запись первой; повтор не пишет второй раз. `True` — запись создана сейчас.
    """
    locked = Deal.objects.select_for_update(of=("self",)).get(pk=deal.pk)
    if not project_is_done(locked):
        return False
    created = False
    if not ActivityLog.objects.filter(deal=locked, event_code=PROJECT_DONE).exists():
        ActivityLog.objects.create(
            action="Проект выполнен",
            detail=f"Сделка #{locked.id}: акт подписан, счета оплачены",
            event_code=PROJECT_DONE,
            event_params={"deal_id": locked.id},
            user=actor,
            level="SUCCESS",
            entity_type="deal",
            entity_id=locked.id,
            deal=locked,
            company_id=locked.company_id,
        )
        created = True
    _publish_deal_won_once(locked)
    return created


#: Маркер журнала «`deal.won` уже опубликовано»: отдельный от `project.done`, потому что проект может стать выполненным
#: раньше, чем договор перейдёт в `CLOSED_WON` (событие тогда уходит при переходе), и наоборот.
DEAL_WON_PUBLISHED = "deal.won_published"


@transaction.atomic
def _publish_deal_won_once(locked) -> bool:
    """`deal.won` — один раз, когда выполнены оба условия: проект выполнен И стадия `CLOSED_WON` (под блокировкой строки)."""
    if not (locked.stage_id and locked.stage.code == DealStageCode.CLOSED_WON) or not project_is_done(locked):
        return False
    if ActivityLog.objects.filter(deal=locked, event_code=DEAL_WON_PUBLISHED).exists():
        return False
    from integration.services import events

    events.publish_deal_outcome(locked, won=True)
    ActivityLog.objects.create(
        action="Итог сделки передан в CRM",
        detail=f"Сделка #{locked.id}: событие deal.won опубликовано",
        event_code=DEAL_WON_PUBLISHED,
        event_params={"deal_id": locked.id},
        level="INFO",
        entity_type="deal",
        entity_id=locked.id,
        deal=locked,
        company_id=locked.company_id,
    )
    return True


def project_step(deal) -> str:
    """Шаг пути для проекта: `DONE`, `PAYMENT` (договор подписан) или `CONTRACT`."""
    if project_is_done(deal):
        return "DONE"
    contract = _live_contract(deal)
    if (contract is not None and contract.status_code == ContractStatusCode.SIGNED) or (
        deal.stage_id and deal.stage.code == DealStageCode.CLOSED_WON
    ):
        return "PAYMENT"
    return "CONTRACT"


def client_status(deal) -> str:
    """Статус для клиента (ключ `packages/contracts/client-statuses.yaml`), SPEC-v3 §2.5."""
    step = project_step(deal)
    if step == "DONE":
        return "done"
    if step == "CONTRACT":
        contract = _live_contract(deal)
        code = contract.status_code if contract else None
        if code in (ContractStatusCode.PENDING_MANAGER, ContractStatusCode.ISSUED_EXTERNAL):
            return "contract_signing"
        return "contract_review"
    # выпущенный, но не отправленный акт клиент не видит: приёмки от него не ждут
    if any(a.status_code == ActStatusCode.ISSUED and a.sent_to_client_at for a in _live_acts(deal)):
        return "awaiting_acceptance"
    if any(i.status_code != InvoiceStatusCode.PAID for i in _billable_invoices(deal)):
        return "awaiting_payment"
    return "fulfilling"


def project_problems(deal) -> list:
    """Что требует внимания: договор отклонён, акт возвращён, счёт просрочен, проект договора не сформирован."""
    problems = []
    contract = _live_contract(deal)
    if contract is None:
        if _accepted_quote(deal) is not None and not any(c for c in deal.contracts.all()):
            problems.append("no_contract")
    elif contract.status_code == ContractStatusCode.REJECTED:
        problems.append("contract_rejected")
    if any(a.status_code == ActStatusCode.DRAFT and a.rejection_reason for a in _live_acts(deal)):
        problems.append("act_returned")
    if any(invoice_word(i) == "overdue" for i in _billable_invoices(deal)):
        problems.append("invoice_overdue")
    return problems


def project_due(deal) -> Optional[datetime.date]:
    """Срок проекта: ожидаемая дата поставки исполнения, иначе самая поздняя дата по строкам поставки."""
    fulfillment = getattr(deal, "fulfillment", None)
    if fulfillment is not None and fulfillment.expected_delivery_date:
        return fulfillment.expected_delivery_date
    dates = [line.eta for line in deal.delivery_lines.all() if line.eta]
    return max(dates) if dates else None


# ── Список ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Filters:
    q: str = ""
    mine: bool = False
    problems: bool = False
    step: str = ""
    deal_id: Optional[int] = None
    number: str = ""
    open_claim: bool = False


def _deal_number_q(text: str) -> Q:
    """Номер сделки в запросе — по году и NNN (`deal_numbers.parse_query`): префикс не важен, после принятия КП номер
    заявки становится номером проекта с тем же NNN. Не номер — пустое условие."""
    from sales.services import deal_numbers

    parsed = deal_numbers.parse_query(text)
    return Q(number_year=parsed[0], number_seq=parsed[1]) if parsed else Q(pk__in=[])


def _apply_sql_filters(qs: QuerySet, filters: Filters, user) -> QuerySet:
    if filters.deal_id is None and not filters.number:
        qs = test_companies.hide(qs)  # ТЕСТ-1: список проектов без тестовых компаний; по номеру проект открывается
    if filters.deal_id is not None:
        qs = qs.filter(pk=filters.deal_id)
    if filters.number:
        qs = qs.filter(_deal_number_q(filters.number))
    if filters.mine:
        qs = qs.filter(Q(manager=user) | Q(assigned_to=user))
    if filters.open_claim:
        from sales.models import DeliveryLineStatus

        # by the lines only: the delivery as a whole may stay «disputed» after every claim was settled
        qs = qs.filter(delivery_lines__status=DeliveryLineStatus.DISPUTED).distinct()
    text = filters.q.strip()
    if text:
        qs = qs.filter(
            Q(title__icontains=text)
            | Q(company__name__icontains=text)
            | Q(number__icontains=text)
            | _deal_number_q(text)
            | number_search_q("contracts__number", text)
            | number_search_q("invoices__number", text)
            | number_search_q("acts__number", text)
            | number_search_q("quotes__number", text)
        ).distinct()
    return qs


#: Белый список порядка (Х-15): ключ параметра `ordering` → значение для сравнения. Поле вне списка не сортирует: порядок
#: по произвольному имени из адреса недопустим.
ORDERING = {
    # Numeric key (deal id grows with the sequence), not the displayed string: "…-1000" must follow "…-999" and a
    # configurable prefix must not reorder rows.
    "number": lambda row: row["deal_id"],
    "client": lambda row: (row["company_name"] or "").casefold(),
    "step": lambda row: STEPS.index(row["step"]) if row["step"] in STEPS else len(STEPS),
    "due_date": lambda row: row["due_date"],
    "responsible": lambda row: ((row["responsible"] or {}).get("name") or "").casefold(),
}


def parse_ordering(raw: str) -> tuple:
    """`field` или `-field` → `(поле, по убыванию)`; чужое поле → `("", False)` (порядок по умолчанию — от новых)."""
    text = (raw or "").strip()
    desc = text.startswith("-")
    field = text[1:] if desc else text
    return (field, desc) if field in ORDERING else ("", False)


def sort_rows(rows: list, ordering: str) -> list:
    """Порядок по белому списку; пустые значения — в конце при любом направлении, равные — как были (стабильно)."""
    field, desc = parse_ordering(ordering)
    if not field:
        return rows
    key = ORDERING[field]
    filled = [row for row in rows if key(row) not in (None, "")]
    empty = [row for row in rows if key(row) in (None, "")]
    return sorted(filled, key=key, reverse=desc) + empty


def _list_item(deal, filters: Filters, may_close, answerers: list) -> Optional[dict]:
    """The list row of one deal, or `None` when the derived filters drop it. `answerers` is a one-slot cache."""
    item = project_row(deal)
    if filters.step and item["step"] != filters.step:
        return None
    if filters.problems and not item["problems"]:
        return None
    # CLAIM-LATE-2: an open claim is a task only of a person who can close it
    if filters.open_claim and not may_close(deal):
        return None
    contract = item["documents"]["contract"]
    if contract and contract["our_turn"] == "answer_remarks":
        # the same people the project header names for this step
        if not answerers:
            answerers.append({p["id"] for p in _people(_STEP_PERMISSION["answer_remarks"])})
        contract["our_turn_mine"] = may_close.user.pk in answerers[0]
    return item


def list_projects(user, filters: Filters, *, limit: int, offset: int, ordering: str = "") -> tuple:
    """Страница проектов `(строки, всего)`: SQL-фильтры, затем шаг и «с проблемами» по выведенным значениям; порядок —
    `ordering` из белого списка, иначе от новых."""
    from .deal_recipients import ClaimClosers

    qs = _apply_sql_filters(project_queryset(), filters, user)[:SCAN_LIMIT]
    may_close = ClaimClosers(user)
    answerers: list = []
    rows = [item for deal in qs if (item := _list_item(deal, filters, may_close, answerers)) is not None]
    rows = sort_rows(rows, ordering)
    return rows[offset : offset + limit], len(rows)


def work_projects(user, *, limit: int) -> dict:
    """SRV-LIMITS-2: what «Задачи» of the Platform asks about projects, in one answer: the first `limit` rows on the
    «contract» and «payment» steps, the open claims this person can close, and the number of their own projects."""
    from .deal_recipients import ClaimClosers

    may_close = ClaimClosers(user)
    answerers: list = []
    out: dict = {}
    base = list(_apply_sql_filters(project_queryset(), Filters(), user)[:SCAN_LIMIT])
    for key, step in (("contract", "CONTRACT"), ("payment", "PAYMENT")):
        filters = Filters(step=step)
        found = (_list_item(deal, filters, may_close, answerers) for deal in base if project_step(deal) == step)
        out[key] = [item for item in found if item is not None][:limit]
    claim = Filters(open_claim=True)
    claimed = _apply_sql_filters(project_queryset(), claim, user)[:SCAN_LIMIT]
    found = (_list_item(deal, claim, may_close, answerers) for deal in claimed)
    out["claim"] = [item for item in found if item is not None][:limit]
    out["mine_total"] = min(_apply_sql_filters(project_queryset(), Filters(mine=True), user).count(), SCAN_LIMIT)
    return out


def _money(amount, currency: Optional[str]) -> Optional[dict]:
    if amount is None:
        return None
    return {"amount": f"{Decimal(str(amount)):.2f}", "currency": (currency or BASE_CURRENCY).upper()}


def _quote_ref(quote) -> Optional[dict]:
    if quote is None:
        return None
    return {"id": quote.id, "number": quote.number or "", "status": "accepted", "version": quote.version}


def _contract_ref(contract, *, with_signing: bool = False) -> Optional[dict]:
    if contract is None:
        return None
    sent = contract_flow.contract_sent_to_client(contract)
    return {
        "id": contract.id,
        "number": contract.number,
        "status": contract_flow.contract_v3_status(contract),
        "sent_to_client": sent,
        # Х-1: список и «Мои задачи» говорят «Отправить клиенту» только когда визы собраны.
        "send_blocker_code": None if sent else (contract_flow.send_blocker(contract) or {}).get("code"),
        # ДОГОВОР-ПОДПИСЬ: шаг пути подписи (из запроса и его виз) — слово строки и шапки одно с карточкой. В списке — только у
        # не отправленных (как `send_blocker_code`: запрос к базе на строку не растёт с числом отправленных договоров).
        "signing_state": (
            contract_visas.signing_state(contract)
            if (
                with_signing
                or not sent
                or contract.status_code in (ContractStatusCode.PENDING_MANAGER, ContractStatusCode.ISSUED_EXTERNAL)
            )
            else None
        ),
        # КОНТРАКТ-РОЛИ: наша подпись стоит — только после неё «Отметить: подписан» и скан имеют смысл
        "signed_by_us": contract_flow.signed_by_us(contract),
        "our_turn": signing_outbound.our_turn(contract),
    }


def _invoices_ref(deal) -> Optional[dict]:
    live = _live_invoices(deal)
    if not live:
        return None
    last = max(live, key=lambda i: i.id)
    return {"id": last.id, "number": last.number, "status": invoice_word(last), "count": len(live)}


def _act_ref(act) -> Optional[dict]:
    if act is None:
        return None
    # `has_scan` is the fact behind the word «signed»: a client acceptance in the cabinet may carry no file.
    return {
        "id": act.id,
        "number": act.number,
        "status": act_word(act),
        "has_scan": bool(act.signed_file),
        "sent_to_client": act.sent_to_client_at is not None,
    }


def _person(user) -> Optional[dict]:
    if user is None:
        return None
    name = (user.get_full_name() or user.email or "").strip()
    return {"id": user.id, "name": name}


def project_row(deal) -> dict:
    """Строка списка проектов: ключевые поля сделки, ссылки на документы, шаг, статус для клиента, проблемы."""
    from integration.services import stages

    quote = _accepted_quote(deal)
    acts = _live_acts(deal)
    act = max(acts, key=lambda a: a.id) if acts else None
    amount = stages.deal_amount(deal)
    return {
        "deal_id": deal.id,
        "number": deal.number or f"D-{deal.id}",
        "request_number": deal_numbers.request_number_of(deal) or f"D-{deal.id}",
        "title": deal.title or "",
        "company_id": deal.company_id,
        "company_name": deal.company.name if deal.company_id else "",
        **test_companies.flag(deal.company if deal.company_id else None),
        "created_at": deal.created_at,
        "step": project_step(deal),
        "client_status": client_status(deal),
        "total": _money(amount, stages.deal_currency(deal)),
        "manager": _person(deal.manager),
        "responsible": _person(deal.assigned_to or deal.manager),
        "due_date": project_due(deal),
        "documents": {
            "quote": _quote_ref(quote),
            "contract": _contract_ref(_live_contract(deal)),
            "invoice": _invoices_ref(deal),
            "act": _act_ref(act),
        },
        "problems": project_problems(deal),
        "act_blocker": act_blocker_for(deal, acts),
        "act_needs_delivery": act_blocker_for(deal, acts) is None and billing.act_not_delivered(deal),
    }


# ── Карточка ───────────────────────────────────────────────────────────────────────────────────────


# Шаги одобрения КП в журнале: их видит тот, кто читает КП, автор КП и тот, кто одобряет; остальным читателям проекта
# журнал приходит без этих строк.
QUOTE_APPROVAL_CODES = frozenset({"quote.sent_to_director", "quote.submitted_for_review", "quote.approved_force"})
QUOTE_APPROVAL_PREFIXES = ("quote.director_", "quote.approval_", "quote.visas_")
QUOTE_READ_RIGHTS = (
    "deal.manage",
    "quote.build",
    "quote.edit_pricing",
    "quote.view_cost_margin",
    "quote.send",
    "quote.review",
    "quote.visa_goods",
    "quote.visa_services",
)


def _is_quote_approval(code: str) -> bool:
    return code in QUOTE_APPROVAL_CODES or code.startswith(QUOTE_APPROVAL_PREFIXES)


def _sees_quote_approvals(user) -> bool:
    from accounts.services.permissions import staff_has_permission

    return user is None or staff_has_permission(user, QUOTE_READ_RIGHTS)


def _journal(deal, user=None, limit: int = 60) -> list:
    """История документов проекта: кто, когда, что сделал и по какой причине (новые первыми).

    Шаги одобрения КП видят только читатели КП и автор КП (`_sees_quote_approvals`)."""
    query = Q(event_code__in=DELIVERY_DECISIONS)
    for prefix in JOURNAL_PREFIXES:
        query |= Q(event_code__startswith=prefix)
    logs = (
        ActivityLog.objects.filter(query, deal=deal)
        .select_related("user", "contact")
        .order_by("-timestamp", "-id")[:limit]
    )
    logs = list(logs)
    if not _sees_quote_approvals(user):
        authored = set(deal.quotes.filter(prepared_by_id=user.pk).values_list("pk", flat=True))
        logs = [
            log
            for log in logs
            if not _is_quote_approval(log.event_code) or (log.entity_type == "quote" and log.entity_id in authored)
        ]
    # Строки клиента, записанные до правки, несут только `contact_id` в параметрах: имена — одним запросом.
    from parties.models import Contact

    legacy_ids = {
        p["contact_id"]
        for log in logs
        if not log.user_id and not log.contact_id and isinstance(p := log.event_params, dict) and p.get("contact_id")
    }
    legacy_names = dict(Contact.objects.filter(pk__in=legacy_ids).values_list("pk", "name")) if legacy_ids else {}
    return [_journal_row(log, legacy_names) for log in logs]


_DOC_BY_PREFIX = {"contract": "contract", "act": "act", "invoice": "invoice", "quote": "quote", "project": "project"}


def _actor_name(log, params: dict, legacy_names: Optional[dict] = None) -> Optional[str]:
    """Кто сделал: сотрудник; иначе контакт клиента из портала (`contact`, а у старых строк — `contact_name` в параметрах);
    пусто — только когда лица нет (системное действие)."""
    if log.user_id:
        return log.user.get_full_name() or log.user.email
    if log.contact_id:
        return (log.contact.name or "").strip() or None
    named = (params.get("contact_name") or "").strip()
    if not named and legacy_names:
        named = (legacy_names.get(params.get("contact_id")) or "").strip()
    return named or None


def _journal_row(log, legacy_names: Optional[dict] = None) -> dict:
    params = log.event_params if isinstance(log.event_params, dict) else {}
    return {
        "at": log.timestamp,
        "code": log.event_code,
        "text": log.action,
        "actor_name": _actor_name(log, params, legacy_names),
        "document": _DOC_BY_PREFIX.get(log.event_code.split(".")[0]),
        "number": params.get("number"),
        "reason": log.reason or params.get("reason") or params.get("note") or "",
        "on_behalf": _on_behalf(params),
        # какая строка поставки (решения клиента): у записей о документах — пусто
        "subject": params.get("title") if log.event_code in DELIVERY_DECISIONS else None,
    }


def _on_behalf(params: dict) -> Optional[dict]:
    """Значок «Отмечено сотрудником» (A1, A2 волны 18a): канал и лицо со стороны клиента из журнала."""
    found = params.get("on_behalf")
    if not isinstance(found, dict) or not found.get("channel"):
        return None
    return {"channel": found["channel"], "counterparty_person": found.get("counterparty_person") or ""}


def _history_for(journal: list, kind: str, number: Optional[str]) -> list:
    return [row for row in journal if row["document"] == kind and (number is None or row["number"] in (None, number))]


def _awaits_send(contract) -> bool:
    return not contract_flow.contract_sent_to_client(contract)


def _client_links(kind: str, doc, user) -> Optional[dict]:
    """SRV-LIMITS-2: the recipient links of a card document, so the screen does not ask for each one separately.
    `None` — the reader may not send this document."""
    from portal.services import doc_links

    from accounts.services.permissions import is_seller, staff_has_permission

    if user is None or not (is_seller(user) and staff_has_permission(user, doc_links.SEND_RIGHT[kind])):
        return None
    return doc_links.client_links_block(kind, doc)


def _contract_card(contract, user, journal: list) -> Optional[dict]:
    if contract is None:
        return None
    _allowed = contract_flow.allowed_actions(contract, user)
    return {
        **_contract_ref(contract, with_signing=True),
        **_signing_state_of("contract", contract),
        "total": _money(contract.total_amount, contract.currency.code if contract.currency_id else None),
        "created_at": contract.created_at,
        "client_agreed_at": contract.client_signed_at,
        "signed_at": contract.manager_signed_at if contract.status_code == ContractStatusCode.SIGNED else None,
        "has_pdf": bool(contract.pdf_file),
        "has_scan": bool(contract.signed_file),
        "actions": [a for a in _allowed if a not in ("mark_signed", "withdraw")],
        "signing_actions": [a for a in _allowed if a == "mark_signed"],
        # DOC-CANCEL: «Отменить договор» — отдельный список, как `signing_actions` (enum прежних `actions` не растёт).
        "cancel_actions": [a for a in _allowed if a == "withdraw"],
        "template": _contract_template_card(contract, user),
        "returned": _returned(contract),
        "extra_terms": _extra_terms_card(contract, user),
        "term": contract_term.term_card(contract, user),
        "remark": _remark_card(contract, user),
        "agreed_remark": _agreed_remark_card(contract),
        "record_actions": _record_actions(contract, user),
        # OBL-1: «Внести подписанный оригинал» и что уже внесено на бумаге.
        "original_actions": contract_original.actions_for(contract, user),
        "paper_original": contract_original.card(contract),
        # Х-1: пока проект не ушёл клиенту — что мешает его отправить (визы словами); `null` — ничего.
        "send_blocker": contract_flow.send_blocker(contract) if _awaits_send(contract) else None,
        "signing_signer": contract_visas.signing_signer(contract),
        "signing_signed_at": contract_visas.signing_signed_at(contract),
        # БЕЗ-КАНАЛА-1: дошёл ли договор до клиента — письмо уходит по адресам сделки (`email_document`).
        "client_reachable": _client_reachable(contract),
        "can_resend": contract_flow.can_resend(contract, user),
        "not_delivered": _not_delivered("contract", contract),
        "history": _history_for(journal, "contract", contract.number),
        "client_links": _client_links("contract", contract, user),
    }


def _not_delivered(kind: str, doc) -> bool:
    from portal.services import doc_delivery

    return doc_delivery.has_undelivered(kind, doc)


def _mail(kind: str, doc) -> Optional[dict]:
    from portal.services import letter_state

    return letter_state.of_document(kind, doc)


def _client_reachable(contract) -> Optional[bool]:
    """Есть ли у клиента адрес, куда уйдёт договор (письмо с личной ссылкой в Кабинет); `None` — договор клиенту не отправлялся."""
    if not contract_flow.contract_sent_to_client(contract):
        return None
    from portal.services import doc_links

    return bool(doc_links.deal_recipients(contract.deal) or doc_links.bot_only_contacts(contract.deal, "contract"))


def _record_actions(contract, user) -> list:
    """КЛИЕНТ-ЗАМЕЧАНИЯ: `record_remark` — «Записать замечания клиента»: договор у клиента, прежних замечаний на согласовании
    нет, у сотрудника есть право `contract.manage`."""
    from . import contract_remarks as remarks

    if (
        contract.status_code == ContractStatusCode.PENDING_CLIENT
        and user is not None
        and contract_flow.is_staff(user)
        and contract_flow.may(user, "contract.manage")
        and remarks.open_remark(contract) is None
    ):
        return ["record_remark"]
    return []


def on_behalf_source(source: str, person: str, occurred_on, recorded_by) -> Optional[dict]:
    """КЛИЕНТ-ЗАМЕЧАНИЯ: «со слов клиента» — канал, кто у клиента, когда, кто из сотрудников записал; `None` — из Кабинета."""
    if not source:
        return None
    return {
        "source": source,
        "person": person,
        "occurred_on": occurred_on,
        "recorded_by": (recorded_by.get_full_name() or recorded_by.email) if recorded_by else None,
    }


def _remark_card(contract, user) -> Optional[dict]:
    """ДП-1: замечания контрагента, ждущие ответа (`None` — их нет); действия — по правам и ответам этого сотрудника."""
    from . import contract_remarks as remarks

    remark = remarks.open_remark(contract) if contract.status_code == ContractStatusCode.PENDING_CLIENT else None
    if remark is None:
        return None
    tally = remarks.tally(remark)
    waiting = remarks.awaiting(remark, contract)
    reviewer_ids = {u.pk for u in remarks.reviewers(contract)}
    deciders = remarks.deciders(contract)
    dispute = bool(tally["disagree"]) and not waiting
    actions = []
    if user is not None and contract_flow.is_staff(user) and user.pk in reviewer_ids:
        actions.append("vote")
    # Решающий голос закрывает замечания в любой момент: кто-то может так и не ответить (ДП-1)
    if user is not None and contract_flow.is_staff(user) and contract_flow.may(user, remarks.DECIDE_PERMISSION):
        actions.append("decide")
    return {
        **_remark_facts(remark),
        "votes": _remark_votes(tally),
        "awaiting": [{"id": u.pk, "name": u.get_full_name() or u.get_username()} for u in remarks.told(waiting)],
        "deciders": [{"id": u.pk, "name": u.get_full_name() or u.get_username()} for u in remarks.told(deciders)],
        "dispute": dispute,
        "actions": actions,
    }


def _agreed_remark_card(contract) -> Optional[dict]:
    """The accepted client edition a new one is made from: the same card, nothing left to answer."""
    from . import contract_remarks as remarks

    remark = remarks.agreed_remark(contract)
    if remark is None:
        return None
    return {
        **_remark_facts(remark),
        "votes": _remark_votes(remarks.tally(remark)),
        "awaiting": [],
        "deciders": [],
        "dispute": False,
        "actions": [],
    }


def _remark_votes(tally: dict) -> list:
    return [
        {
            "user": {"id": v.user_id, "name": v.user.get_full_name() or v.user.get_username()},
            "agree": v.agree,
            "comment": v.comment,
            "at": v.created_at,
        }
        for v in tally["votes"]
    ]


def _remark_facts(remark) -> dict:
    summary = {
        "changed": [],
        "added": [],
        "removed": [],
        "total": 0,
        "more": 0,
        "comparable": False,
        **(remark.summary or {}),
    }
    return {
        "id": remark.id,
        "edition": remark.edition,
        "received_at": remark.created_at,
        "author_name": remark.author_name,
        "comment": remark.comment,
        "file_name": remark.file_name,
        "has_file": bool(remark.file),
        "summary": summary,
        "items": remark.items or [],
        "on_behalf": on_behalf_source(remark.source, remark.source_person, remark.occurred_on, remark.recorded_by),
    }


def _contract_template_card(contract, user) -> Optional[dict]:
    """ДОК-10: договор по утверждённому шаблону — редакция, отступление, путь по фактам и доступные действия."""
    if contract.template_id is None:
        return None
    from . import contract_templates as templates

    state = templates.deviation_state(contract)
    draft = contract.status_code == ContractStatusCode.DRAFT
    actions = []
    blocked = ""
    if draft and contract_flow.is_staff(user):
        if contract.manager_signed_at is None and state != "requested" and contract_flow.may(user, "contract.sign"):
            blocked = templates.sign_ours_blocked(contract)
            if not blocked:
                actions.append("sign_ours")
        actions += _terms_actions(contract, user)
    return {
        "id": contract.template_id,
        "name": contract.template.name,
        "edition": contract.template_edition or contract.template.edition,
        "deviation": state,
        "deviation_text": contract.deviation_text,
        "visas_required": templates.visas_required(contract),
        "sign_ours_blocked": blocked,
        "steps": templates.path_steps(contract),
        "actions": actions,
    }


def _terms_actions(contract, user) -> list:
    """What this employee can do about the additional conditions of a draft, with a template or without one."""
    from . import contract_templates as templates

    if contract.status_code != ContractStatusCode.DRAFT or not contract_flow.is_staff(user):
        return []
    state = templates.deviation_state(contract)
    actions = []
    allowed = templates.contract_rules(templates._own_seller(contract))["deviations_allowed"]
    if allowed and state != "requested" and contract_flow.may(user, "contract.manage"):
        actions.append("request_deviation")
    if state == "requested" and templates.is_approver(user):
        actions.append("decide_deviation")
    return actions


def _returned(contract) -> bool:
    """A draft the client has already had: it came back to work, so «not sent yet» would be untrue."""
    return contract.status_code == ContractStatusCode.DRAFT and signing_outbound._returns(contract.pk).exists()


def _extra_terms_card(contract, user) -> Optional[dict]:
    """The additional conditions of the edition: of a draft, or of any contract they were once asked for. A contract
    with a template keeps its own buttons (`template.actions`)."""
    from . import contract_remarks as remarks
    from . import contract_templates as templates
    from .document_blocks import terms_have_place

    state = templates.deviation_state(contract)
    draft = contract.status_code == ContractStatusCode.DRAFT
    if not draft and state == "none":
        return None
    agreed = remarks.agreed_remark(contract) if draft else None
    asked_since = agreed is not None and (
        (state == "requested" and contract.deviation_requested_at > agreed.resolved_at)
        or templates.approved_since(contract, agreed.resolved_at)
    )
    return {
        "deviation": state,
        "text": contract.deviation_text,
        "current": contract.notes or "",
        "approved": templates.approved_text_in_force(contract),
        "printed": terms_have_place(contract),
        "allowed": templates.contract_rules(templates._own_seller(contract))["deviations_allowed"],
        "needed": agreed is not None and not asked_since,
        "deciders": _people(templates.APPROVE_PERMISSION) if state == "requested" else [],
        "actions": _terms_actions(contract, user) if contract.template_id is None else [],
    }


def _signing_state_of(kind: str, doc) -> dict:
    refusal = signing_outbound.signing_refusal(kind, doc)
    return {"can_request_signing": not refusal, "signing_refusal": refusal}


def _invoice_card(invoice, user=None) -> dict:
    return {
        "actions": ["cancel"] if user is not None and invoice_lifecycle.can_cancel_invoice(invoice, user) else [],
        "can_send": user is not None and invoice_lifecycle.can_send_invoice(invoice, user),
        "id": invoice.id,
        "number": invoice.number,
        "status": invoice_word(invoice),
        "total": _money(invoice.total_incl_vat, invoice.currency.code if invoice.currency_id else None),
        "paid": _money(invoice.amount_paid, invoice.currency.code if invoice.currency_id else None),
        "balance_due": _money(invoice.balance_due, invoice.currency.code if invoice.currency_id else None),
        "issued_at": invoice.issued_at,
        "due_date": invoice.due_date,
        "has_pdf": bool(invoice.pdf_file),
        **dict(zip(("sent_to_client", "sent_to_client_on"), invoice_lifecycle.client_sending(invoice))),
        "not_delivered": _not_delivered("invoice", invoice),
        "mail": _mail("invoice", invoice),
        **_signing_state_of("invoice", invoice),
        "client_links": _client_links("invoice", invoice, user),
    }


def _cancelled_cards(deal, deal_currency: str) -> tuple:
    """DOC-CANCEL: отменённые счета и акты проекта — для строки «зачёркнуто, Отменён» (документ был, его отменили).

    Причина и время — из журнала (`invoice.cancelled` / `act.cancelled`); у акта причина лежит ещё и в самом акте.
    Одним запросом на сделку, независимо от окна журнала карточки."""
    invoices = sorted(
        (i for i in deal.invoices.all() if i.status_code == InvoiceStatusCode.CANCELLED), key=lambda i: i.id
    )
    acts = sorted((a for a in deal.acts.all() if a.status_code == ActStatusCode.CANCELLED), key=lambda a: a.id)
    if not invoices and not acts:
        return [], []
    logs = {}
    for log in ActivityLog.objects.filter(deal=deal, event_code__in=("invoice.cancelled", "act.cancelled")).order_by(
        "timestamp", "id"
    ):
        params = log.event_params if isinstance(log.event_params, dict) else {}
        logs[(log.event_code.split(".")[0], params.get("number"))] = log

    def card(kind: str, doc, amount, currency) -> dict:
        log = logs.get((kind, doc.number))
        params = (log.event_params if log and isinstance(log.event_params, dict) else {}) or {}
        return {
            "id": doc.id,
            "number": doc.number,
            "status": "cancelled",
            "total": _money(amount, currency),
            "cancelled_at": log.timestamp if log else None,
            "reason": (log.reason if log else "")
            or params.get("reason")
            or getattr(doc, "cancellation_reason", "")
            or "",
        }

    return (
        [card("invoice", i, i.total_incl_vat, i.currency.code if i.currency_id else None) for i in invoices],
        [card("act", a, a.total_amount, deal_currency) for a in acts],
    )


def _act_card(act, user, journal: list, deal_currency: str) -> Optional[dict]:
    if act is None:
        return None
    return {
        **_act_ref(act),
        **_signing_state_of("act", act),
        "total": _money(act.total_amount, deal_currency),
        "issued_at": act.issued_at,
        "signed_at": act.signed_at,
        "rejection_reason": act.rejection_reason or "",
        "has_pdf": bool(act.pdf_file),
        "sent_to_client": act.sent_to_client_at is not None,
        "sent_to_client_on": act.sent_to_client_at,
        "can_send": act.status_code == ActStatusCode.ISSUED and act_flow.may_issue_acts(user),
        "not_delivered": _not_delivered("act", act),
        "mail": _mail("act", act),
        "actions": act_flow.allowed_actions(act, user),
        "cancel_actions": act_flow.cancel_actions(act, user),
        "history": _history_for(journal, "act", act.number),
        "client_links": _client_links("act", act, user),
    }


def _fulfillment_card(deal, user) -> Optional[dict]:
    from sales.services import delivery_progress

    fulfillment = getattr(deal, "fulfillment", None)
    if fulfillment is None:
        # DELIVERY-STEP: счёт выставлен, а исполнения нет — первая отметка его заведёт, сотрудник её видит сразу.
        return delivery_progress.virtual_card(deal, user)
    status = fulfillment.status
    proof = fulfillment.delivery_proof
    return {
        "status": status.code if status else None,
        "status_name": status.name if status else None,
        "expected_delivery_date": fulfillment.expected_delivery_date,
        "shipped_at": fulfillment.shipped_at,
        "delivered_at": fulfillment.delivered_at,
        "accepted_at": fulfillment.accepted_at,
        "tracking_number": fulfillment.tracking_number,
        "carrier": fulfillment.carrier,
        # L0-1: отметки «В пути» / «Доставлено», доступные этому сотруднику сейчас, и файл подтверждения доставки.
        "actions": delivery_progress.available_actions(fulfillment, user),
        "goods_not_shipped": delivery_progress.goods_not_shipped(fulfillment),
        "proof_attachment_id": proof.pk if proof else None,
        "proof_name": proof.original_filename if proof else None,
    }


def _may_supply(user) -> bool:
    from inventory.access import can_manage_supply

    return bool(contract_flow.is_staff(user) and can_manage_supply(user))


def _delivery_step(deal, user) -> dict:
    """WAY-3: the next step of the delivery, whether this person can do it (the step's own right) and the order it is
    about."""
    from sales.services import delivery_progress

    step, order_number = delivery_wait.delivery_wait(deal)
    # отгрузка и отметки — только после подписанного договора: шаг остаётся ожиданием, действия нет. Договор называется
    # раньше счёта, как в отказе сервера (`shipping_blocker`)
    early = (
        step in (delivery_wait.INVOICE, delivery_wait.SHIPMENT, delivery_wait.MARK)
        and not delivery_progress.goods_gone(getattr(deal, "fulfillment", None))
        and delivery_progress.needs_contract(deal)
    )
    if step is None or early:
        allowed = False
    elif step == delivery_wait.INVOICE:
        allowed = _may_create_invoice(deal, user)
    elif step in (delivery_wait.SHIPMENT, delivery_wait.MARK):
        allowed = delivery_progress.may_mark(user)
    else:
        allowed = _may_supply(user)
    return {
        "delivery_wait": step,
        "delivery_can_act": allowed,
        "delivery_order": order_number,
        "delivery_mark": delivery_wait.next_mark(deal),
        "delivery_needs_contract": early,
    }


def _delivery_closing(deal) -> Optional[str]:
    """SHIP-NEXT-2: что остаётся после доставки — `acceptance` (приёмка клиентом) или `claim` (претензия по строке);
    `None` — ждать нечего: товар ещё не доставлен, уже принят или проект выполнен (приёмку клиенту больше не предлагают).
    Претензию по строке подают и после выполнения (`delivery_lines.claim_refusal`), открытая остаётся шагом. У проигранной
    заявки карточки проекта нет (`PROJECT_STAGES`)."""
    from sales.models import DeliveryLineStatus

    fulfillment = getattr(deal, "fulfillment", None)
    if fulfillment is None or not fulfillment.status_id:
        return None
    if fulfillment.status.code not in (FulfillmentStatusCode.DELIVERED, FulfillmentStatusCode.DISPUTED):
        return None
    disputed = fulfillment.status.code == FulfillmentStatusCode.DISPUTED
    if disputed or any(line.status == DeliveryLineStatus.DISPUTED for line in deal.delivery_lines.all()):
        return "claim"
    return None if project_is_done(deal) else "acceptance"


def _missing_items(deal, user) -> list:
    """SUPPLY-STUCK: позиции, которые не закрыты ни складом, ни резервом, ни заказом партнёру: без них проект не дойдёт
    до «Отгружено». `actions` — что может сделать этот сотрудник (`order` — право снабжения). Проект, закрытый для
    склада (проигран или выполнен), позиций не показывает."""
    from inventory.services.stock import deal_closed_for_stock
    from sales.services.delivery_progress import goods_gone
    from supply.services import shortage

    if deal_closed_for_stock(deal) or goods_gone(getattr(deal, "fulfillment", None)):
        return []
    actions = ["order"] if _may_supply(user) else []
    return [{**item, "actions": actions} for item in shortage.project_shortage(deal)]


def _shipped_from_stock(deal) -> tuple[dict, list, list]:
    """SHIP-NEXT-1: (строка поставки → отгружено со склада, трек-номера и перевозчики всех отгрузок по порядку). Проект без складских
    отгрузок и строка без карточки каталога количества не имеют."""
    from inventory.models import Shipment
    from sales.models import QuoteItem
    from supply.services import shortage

    shipments = list(Shipment.objects.filter(deal=deal).order_by("shipped_at", "id"))
    if not shipments:
        return {}, [], []
    lines = list(deal.delivery_lines.all())
    items = QuoteItem.objects.filter(pk__in=[line.quote_item_id for line in lines]).select_related(
        "product__domain_type"
    )
    stocked = {item.pk for item in items if item.product_id and not item.product.is_service}
    shipped = shortage.shipped_by_item(stocked)
    trackings = dict.fromkeys(shipment.tracking for shipment in shipments if shipment.tracking)
    carriers = dict.fromkeys(shipment.carrier for shipment in shipments if shipment.carrier)
    by_line = {line.pk: shipped.get(line.quote_item_id, 0) for line in lines if line.quote_item_id in stocked}
    return by_line, list(trackings), list(carriers)


def _delivery_lines(deal, user, shipped: dict) -> list:
    from sales.services.client_record import claim_times, line_actions, line_record

    claimed = claim_times(deal)
    return [
        {
            "line_no": line.line_no,
            "title": line.title,
            "quantity": line.quantity,
            "shipped_quantity": shipped.get(line.pk),
            "unit": line.unit,
            "status": line.status,
            "eta": line.eta,
            "shipped_at": line.shipped_at,
            "tracking": line.tracking,
            "actions": line_actions(line, user),
            "client_record": line_record(line, claimed.get(line.pk)),
        }
        for line in deal.delivery_lines.all()
    ]


def act_blocker_for(deal, acts: list) -> Optional[str]:
    """Часть блокера акта без пользователя (строка списка и очередь): `act_exists`, `no_invoice`. Доставку блокером не
    называем (значение enum осталось прежним): её отдаёт `act_needs_delivery`."""
    if acts:
        return "act_exists"
    issuable = (InvoiceStatusCode.ISSUED, InvoiceStatusCode.PARTIAL, InvoiceStatusCode.PAID)
    if not any(i.status_code in issuable for i in deal.invoices.all()):
        return "no_invoice"
    return None


def _act_blocker(deal, user, acts: list) -> Optional[str]:
    """Почему нельзя выпустить акт сейчас: `forbidden`, `act_exists`, `no_invoice`; `None` — можно (доставку смотрит `act_needs_delivery`)."""
    if not act_flow.may_issue_acts(user):
        return "forbidden"
    return act_blocker_for(deal, acts)


#: Кто может действие: право ERP → ключ `who_can` (слова и имена — на карточке «Договор» и в строке «Акт»).
_WHO_CAN = {
    "request_signing": "contract.manage",
    "mark_signed": "contract.sign",
    "issue_act": "fulfillment.act",
    # WAY-1b: «Выставить счёт» вручную
    "create_invoice": "finance.invoice",
    # SUPPLY-STUCK: отметки «Отправлено, в пути» / «Доставлено» и заказ недостающего партнёру.
    "mark_delivery": "fulfillment.manage",
    "supply": "supply.manage",
}


def _staff_person(user, **extra) -> dict:
    from accounts.services.staff_position import position_of

    return {
        "id": user.pk,
        "name": user.get_full_name() or user.get_username(),
        "position": position_of(user) or None,
        **extra,
    }


def _people(permission: str) -> list:
    """Сотрудники своей компании с правом `permission` в ролях: `[{id, name, position}]` по имени (без администраторов).
    Права не держит никто — те, кто может его назначить, с `assign: true` (WAY-1b)."""
    from accounts.models import CustomUser

    from . import zone_access
    from .deal_notifications import permission_holder_user_ids

    ids = permission_holder_user_ids(permission)
    assign = not ids
    users = zone_access.assigners() if assign else CustomUser.objects.filter(pk__in=ids)
    return sorted((_staff_person(u, **({"assign": True} if assign else {})) for u in users), key=lambda p: p["name"])


def contract_signers() -> list:
    """Кто отмечает договор подписанным или вносит скан — те же люди, что в `who_can.mark_signed` карточки."""
    return _people(_WHO_CAN["mark_signed"])


def payment_recorders() -> list:
    """Who records a payment (`finance.payment`): the viewer of an invoice card is told who can."""
    return _people("finance.payment")


def invoice_issuers() -> list:
    """Кто выставляет счёт — те же люди, что в `who_can.create_invoice` карточки."""
    return _people(_WHO_CAN["create_invoice"])


def _draft_step(contract) -> str:
    """Шаг чернового договора — из ЕДИНОЙ проверки отправки `contract_flow.send_blocker` (те же слова, что у кнопки
    «Отправить клиенту»): `None` — отправлять можно; наша подпись до отправки — `sign_ours`; отступление — `deviation`;
    визы собираются — `visas`; визы не запрошены, отклонены или возвращены — `request_signing`."""
    blocker = contract_flow.send_blocker(contract)
    if blocker is None:
        return "send_to_client"
    code = blocker["code"]
    if code == "CONTRACT_NEEDS_OUR_SIGNATURE":
        return "visas" if contract_visas.signing_state(contract) == "visas" else "sign_ours"
    if code == "CONTRACT_DEVIATION_PENDING":
        return "deviation"
    if code == contract_visas.PENDING:
        return "visas"
    return "request_signing"


def awaiting_step(contract) -> Optional[str]:
    """Чего ждёт сделка по договору (одно слово шага, из фактов договора): `request_signing` (отправить на визы),
    `visas`, `sign` (подпись уполномоченного, реестр полномочий EDS), `sign_ours` (наша подпись до отправки по правилу
    компании), `deviation` (решение «Права» по отступлению), `send_to_client`, `client` (согласие клиента),
    `answer_remarks` (замечания клиента открыты), `new_edition` (редакция клиента принята, нужна новая),
    `mark_signed` (наша подпись есть, отметить подпись клиента); `None` — договор подписан, закрыт или не создан."""
    if contract is None:
        return None
    turn = signing_outbound.our_turn(contract)
    if turn is not None:
        return turn
    code = contract.status_code
    if code == ContractStatusCode.DRAFT:
        return _draft_step(contract)
    if code in (ContractStatusCode.PENDING_MANAGER, ContractStatusCode.ISSUED_EXTERNAL):
        if contract_flow.signed_by_us(contract):
            return "mark_signed"
        state = contract_visas.signing_state(contract)
        return {None: "request_signing", "visas": "visas", "on_signature": "sign", "signed": "sign"}[state]
    if code == ContractStatusCode.PENDING_CLIENT:
        return "client"
    return None


_STEP_PERMISSION = {
    "request_signing": "contract.manage",
    "send_to_client": "contract.manage",
    "answer_remarks": "contract.sign",  # contract_remarks.DECIDE_PERMISSION
    "new_edition": "contract.manage",
    "mark_signed": "contract.sign",
    "sign_ours": "contract.sign",
    "deviation": "contract.approve_template",
}


def _awaiting_card(contract) -> Optional[dict]:
    """Шапка проекта: что сделка ждёт по договору и от кого (имена — по праву шага; визы, подпись и клиент — без имён)."""
    step = awaiting_step(contract)
    if step is None:
        return None
    permission = _STEP_PERMISSION.get(step)
    return {"waits_for": step, "who": _people(permission) if permission else []}


def mark_holders() -> list:
    """Who closes a claim: every holder of the delivery-marks right (nobody holds it — who can grant it, `assign`)."""
    return _people(_WHO_CAN["mark_delivery"])


def delivery_markers(deal) -> list:
    """Кто отмечает поставку проекта сейчас — тот же список, что `who_can.mark_delivery` карточки."""
    return _who_can_card(deal)["mark_delivery"]


def _who_can_card(deal) -> dict:
    """SHIP-NEXT-1: отметку отгруженного проекта ждут от того, кто отгрузил (если он вправе её поставить), а не от всех
    держателей права."""
    from sales.services import delivery_progress

    result = {key: _people(permission) for key, permission in _WHO_CAN.items()}
    if delivery_wait.next_mark(deal):
        shipper = delivery_progress.shippers([deal.pk]).get(deal.pk)
        if shipper is not None and delivery_progress.may_mark(shipper):
            result["mark_delivery"] = [_staff_person(shipper)]
    return result


def _may_create_invoice(deal, user) -> bool:
    """DOC-CANCEL: «Выставить счёт» вручную — своя сторона с правом `finance.invoice`, пока проект не выполнен.
    Нужна, когда живого счёта нет (например, единственный отменён): иначе сделка встаёт."""
    return bool(
        contract_flow.is_staff(user)
        and user is not None
        and contract_flow.may(user, "finance.invoice")
        and not project_is_done(deal)
    )


def _client_receives(
    deal,
    user,
    contract_card: Optional[dict],
    contract,
    act,
    fulfillment_card: Optional[dict],
    can_issue_act: bool,
    act_actions: list,
) -> dict:
    """OUT-A2: «Клиент получит: …» до нажатия — что уйдёт контрагенту после каждого действия карточки, решением сервера
    (`portal.services.auto_messages`: тот же выбор получателей и каналов, что при отправке). Ключ — действие экрана;
    `None` — у действия сообщения контрагенту нет или самого действия сейчас нет."""
    from portal.services import auto_messages as am

    def of(card: Optional[dict], field: str) -> list:
        part = (card or {}).get(field)
        return list(part.get("actions", [])) if isinstance(part, dict) else []

    out: dict = {
        "send_contract": None,
        "sign_contract": None,
        "decline_renewal": None,
        "renew_by_agreement": None,
        "remark_accept": None,
        "remark_vote": None,
        "remark_answer": None,
        "issue_act": None,
        "mark_in_transit": None,
        "mark_delivery": None,
        "change_delivery_term": None,
        "client_agreed": None,
        "remark_sign": None,
        "request_signing": None,
        "record_original": None,
    }
    if contract is not None and contract_card is not None:
        if "send_to_client" in contract_card["actions"] or "send_new_edition" in of(contract_card, "term"):
            out["send_contract"] = am.describe_send_contract(contract)
        if "sign_ours" in of(contract_card, "template"):
            out["sign_contract"] = am.describe_sign_contract(contract)
        if "decline_renewal" in of(contract_card, "term"):
            out["decline_renewal"] = am.describe_contract_notice("contract_renewal_declined", contract)
        if "renew" in of(contract_card, "term"):
            out["renew_by_agreement"] = am.describe_renew_by_agreement(contract)
        if of(contract_card, "remark"):
            out["remark_accept"] = am.describe_contract_notice("contract_awaiting_signature", contract)
            out["remark_answer"] = am.describe_contract_notice("contract_remark_answered", contract)
            if "vote" in of(contract_card, "remark") and _vote_completes_consensus(contract, user):
                # Последний голос «согласен» принимает редакцию: клиенту уйдёт то же, что при решении директора.
                out["remark_vote"] = out["remark_accept"]
        out.update(_cabinet_marks(contract, contract_card, of))
    if can_issue_act or (act is not None and "reissue" in act_actions):
        out["issue_act"] = am.describe_issue_act(act if act is not None else am.draft_act(deal))
    if fulfillment_card is not None:
        out["mark_in_transit"] = am.describe_mark_in_transit(deal)
        out["mark_delivery"] = am.describe_mark_delivery(deal)
        # SHIP-NEXT-1: после доставки срок не меняют — «Если срок изменится…» не обещаем.
        if fulfillment_card.get("delivered_at") is None:
            out["change_delivery_term"] = am.describe_change_delivery_term(deal)
    return out


def our_signature_sends_mark(contract) -> bool:
    """Клиент редакцию уже согласовал, нашей подписи нет: подпись сразу ставит договор на подпись клиента."""
    from . import contract_flow

    return not contract_flow.signed_by_us(contract) and contract.status_code in (
        ContractStatusCode.PENDING_MANAGER,
        ContractStatusCode.ISSUED_EXTERNAL,
    )


def _cabinet_marks(contract, card: dict, of) -> dict:
    """Отметки Кабинета «ждёт вашей подписи» и «подписан»: у каких действий карточки они появятся."""
    from portal.services import auto_messages as am

    from . import contract_flow

    out: dict = {}
    if contract_flow.signed_by_us(contract):
        # Наша подпись уже стоит: согласие клиента (или принятая редакция) сразу ставит договор на его подпись.
        if "client_agreed" in card["actions"]:
            out["client_agreed"] = am.describe_contract_mark("contract_your_signature", contract)
    elif card.get("signing_state") in ("visas", "on_signature") or (
        card.get("can_request_signing") and our_signature_sends_mark(contract)
    ):
        # Круг подписи идёт (его открывают и на черновике) или его вот-вот откроют после согласия клиента.
        out["request_signing"] = am.describe_contract_mark("contract_your_signature", contract)
    if "record_original" in card.get("original_actions", ()):
        out["record_original"] = am.describe_contract_mark("contract_signed", contract)
    return out


def _vote_completes_consensus(contract, user) -> bool:
    """«Согласен» этого сотрудника завершает единогласие: все остальные проверяющие уже ответили «Согласен». Собственный
    голос не учитывается: кто менял «Не согласен» на «Согласен», тоже видит строку до нажатия."""
    from . import contract_remarks as remarks

    remark = remarks.open_remark(contract)
    if remark is None or user is None:
        return False
    answers = {v.user_id: v.agree for v in remark.votes.all()}
    others = [u for u in remarks.reviewers(contract) if u.pk != user.pk]
    return all(answers.get(u.pk) is True for u in others)


def project_card(deal, user) -> dict:
    """Карточка проекта: строка списка плюс документы с историей и действиями, исполнение с отметками доставки, журнал."""
    from sales.services import delivery_progress

    row = project_row(deal)
    journal = _journal(deal, user)
    contract = _live_contract(deal)
    acts = _live_acts(deal)
    act = max(acts, key=lambda a: a.id) if acts else None
    quote = _accepted_quote(deal)
    may_manage = contract_flow.is_staff(user) and contract_flow.may(user, "contract.manage")
    deal_currency = row["total"]["currency"] if row["total"] else BASE_CURRENCY
    cancelled_invoices, cancelled_acts = _cancelled_cards(deal, deal_currency)
    contract_card = _contract_card(contract, user, journal)
    fulfillment_card = _fulfillment_card(deal, user)
    act_blocker = _act_blocker(deal, user, acts)
    can_issue_act = act_blocker is None and act is None
    act_card = _act_card(act, user, journal, deal_currency)
    act_card_actions = act_card["actions"] if act_card else []
    shipped, trackings, carriers = _shipped_from_stock(deal)
    if fulfillment_card is not None:
        # Перевозчик каждой отгрузки: пока ушла часть заказа, у самого исполнения его ещё нет
        own = fulfillment_card["carrier"]
        fulfillment_card["carrier"] = ", ".join(dict.fromkeys([*carriers, *([own] if own else [])]))
    return {
        **row,
        "quote": (
            {
                **_quote_ref(quote),
                "outgoing_number": quote.outgoing_number or "",
                "valid_until": quote.valid_until,
                # сумма КП без НДС в валюте проекта: из неё Платформа заполняет «Выставить счёт» (форма принимает без НДС)
                "total_excl_vat": _money(quote.total_excl_vat, deal_currency),
            }
            if quote
            else None
        ),
        "contract": contract_card,
        "client_receives": _client_receives(
            deal, user, contract_card, contract, act, fulfillment_card, can_issue_act, act_card_actions
        ),
        "awaiting": _awaiting_card(contract),
        "who_can": _who_can_card(deal),
        "can_create_contract": bool(quote and contract is None and may_manage),
        "invoices": [_invoice_card(i, user) for i in sorted(_live_invoices(deal), key=lambda i: i.id)],
        "act": act_card,
        "cancelled_invoices": cancelled_invoices,
        "cancelled_acts": cancelled_acts,
        "can_create_invoice": _may_create_invoice(deal, user),
        "act_blocker": act_blocker,
        "fulfillment": fulfillment_card,
        "can_mark_delivery": delivery_progress.may_mark(user),
        "missing_items": _missing_items(deal, user),
        **_delivery_step(deal, user),
        "delivery_closing": _delivery_closing(deal),
        "delivery_lines": _delivery_lines(deal, user, shipped),
        "shipment_trackings": trackings,
        "journal": journal,
        # Х-8: с компанией не работаем — полоса в карточке; документы в работе не отменяются
        "do_not_work": do_not_work.facts(deal.company) if deal.company_id else None,
    }


def project_for_user(user, deal_id: int) -> Optional[Any]:
    """Сделка-проект по id или `None`: чужая и непроектная сделки одинаково «не найдены»."""
    return project_queryset().filter(pk=deal_id).first() if is_staff_reader(user) else None
