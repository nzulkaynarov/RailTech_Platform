"""Сырые данные на один запрос: входящие CRM, сделки ERP, письма, КП и документы на согласовании
EDS.

Источники — docs/architecture/integration-map.md §1.2.
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.clients.base import Backend
from app.feeds.feed import SNAPSHOT_TTL_SECONDS, Feed, rows
from app.feeds.models import QueueItemKind
from app.feeds.rework import Returned, load_rework
from app.feeds.work_roles import wants_work
from app.rbac import View, allows

# Сделки ERP постранично (DRF: максимум 200 на страницу); берём новейшие — поиск и счётчики
# работают по ним.
DEALS_PAGE_SIZE = 100
APPROVALS_PAGE_SIZE = 50
LETTERS_PATH = "/api/v1/letters"
LETTERS_PARAMS: dict[str, Any] = {"status": "awaiting_resolution", "limit": APPROVALS_PAGE_SIZE}
APPROVALS_PATH = "/api/v1/approvals"
# D26G-4: КП на одобрении на моём шаге маршрута EDS — тот же запрос, что экран «КП на одобрение · На
# моём шаге» (`GET /eds/quotes`): одобрение директора — маршрут EDS (`approvals.decide`), не ERP.
QUOTE_PARAMS: dict[str, Any] = {
    "mine": "true",
    "status": "open",
    "template": ["quote"],
    "limit": APPROVALS_PAGE_SIZE,
}
# Карточек маршрутов КП (клиент, сумма, срок — снимок EDS) за один опрос не больше стольких.
QUOTE_DETAILS_MAX = 20
QUOTE_DETAILS_PARALLEL = 8
# Служебные записки, заявления и отчёты на моём шаге маршрута (`mine` — по умолчанию).
# Подпись договора, счёта, акта и КП (маршрут `signing`, SIGN-4) на моём шаге: задача подписанта.
SIGNING_PARAMS: dict[str, Any] = {
    "mine": "true",
    "status": "open",
    "template": ["signing"],
    "limit": APPROVALS_PAGE_SIZE,
}
#: SIGN-DEPUTY-1: whoever has put a visa gets no «awaits visas» row about that contract any more
DECIDED_PARAMS: dict[str, Any] = {**SIGNING_PARAMS, "mine": "false", "decided": "true"}
MEMO_PARAMS: dict[str, Any] = {
    "mine": "true",
    "status": "open",
    "template": ["memo", "application", "report"],
    "limit": APPROVALS_PAGE_SIZE,
}
DEALS_PATH = "/api/v1/crm/deals/"
DEALS_PARAMS = {"page_size": DEALS_PAGE_SIZE}


@dataclass
class Covered:
    """Очередь замещаемого коллеги, которую сегодня видит заместитель (W15-H6)."""

    user_id: int
    name: str
    inbox: dict[str, list[dict[str, Any]]]


# Не больше стольких замещаемых за раз: каждый — отдельный запрос в CRM на каждый опрос очереди.
MAX_COVERED = 5


@dataclass
class Snapshot:
    inbox: dict[str, list[dict[str, Any]]] | None = None
    # LID-1: числа видов списка лидов из CRM `/leads/view-counts` (одно правило на список и числа);
    # `None` — CRM не ответил: карточки и бейдж «Лиды» без числа, ноль был бы ложью.
    lead_counts: dict[str, int] | None = None
    covered: list[Covered] = field(default_factory=list)
    # EDS (D26G-4): маршруты КП на моём шаге (`None` — не читали или EDS не ответил: строк, карточки
    # и бейджа нет) и снимки КП из карточек маршрутов (id маршрута -> `quote`) для подписи строки.
    quotes: list[dict[str, Any]] | None = None
    quotes_more: bool = False
    quote_snapshots: dict[str, dict[str, Any]] = field(default_factory=dict)
    deals: list[dict[str, Any]] = field(default_factory=list)
    # EDS: мои документы, возвращённые на доработку (D1-6b); `None` — не читали или EDS не ответил.
    rework: list[Returned] | None = None
    # EDS: `None` — источник не читали или он не ответил (карточка и бейдж без числа: ноль был бы
    # ложью), список — ответ EDS как есть (что EDS вернул по токену сотрудника, то и строки).
    letters: list[dict[str, Any]] | None = None
    memos: list[dict[str, Any]] | None = None
    # Есть следующая страница EDS: число в карточке — «не меньше», а не точное
    letters_more: bool = False
    # all letters awaiting a resolution, on every page; `None` — unknown, the menu shows no number
    letters_total: int | None = None
    memos_more: bool = False
    # Новые обращения сотрудников (CRM `staff-tickets?status=new`): админу — «Мои задачи» (W15-H7).
    tickets: list[dict[str, Any]] = field(default_factory=list)
    tickets_total: int = 0
    # Входящая почта общего ящика (CRM `inbound-mail?view=tasks`, W18A-P2): канцелярии — «Мои
    # задачи»; `None` — не читали или CRM не ответил (строк и бейджа нет), `mail_configured` —
    # настроен ли приём (иначе карточка подсказывает «Настройки · Подключения · Почта»).
    mail: list[dict[str, Any]] | None = None
    mail_total: int = 0
    mail_configured: bool = True
    # OWN-COUNTERS-1: rows of the views the menu numbers open, asked with the same parameters as the
    # screens ask; `None` — not read or the source did not answer (no number)
    my_requests: int | None = None
    my_projects: int | None = None
    overdue_rows: int | None = None
    mail_counts: dict[str, int] | None = None
    # Просроченные заказы поставщикам (ERP `stock/overdue`): снабженцу — «Мои задачи» (D2-2).
    overdue_orders: list[dict[str, Any]] = field(default_factory=list)
    # TEMPLATE-DOOR-1: шаблоны договоров на утверждении (ERP) — тому, кто может утвердить
    contract_templates: list[dict[str, Any]] = field(default_factory=list)
    # План 0.7 (FR-6): дела снабженца — ERP `/stock/tasks/`
    supply_tasks: list[dict[str, Any]] = field(default_factory=list)
    # P8b: мои поручения, переносы на решение и ознакомления (EDS `GET /letter-tasks`); `None` —
    # EDS не читали или он не ответил (строк нет).
    letter_tasks: dict[str, list[dict[str, Any]]] | None = None
    # Открытые шаги подписи коммерческих документов (EDS `/approvals?template=signing`, СЦ-9);
    # `None` — не читали или EDS не ответил.
    signing: list[dict[str, Any]] | None = None
    # SIGN-DEPUTY-1: open signing routes this employee has already decided a step of
    signing_decided: list[dict[str, Any]] | None = None
    # Сотрудник сегодня заместитель (CRM `/me/covering` не пуст): строки замещаемого из EDS
    # (`acting_for`) нужны, даже если по роли заместителя вида работы нет — решает EDS.
    deputy: bool = False
    # CRM id of a covered colleague -> `acting_for` of their rows (ERP names only the id)
    covering: dict[int, dict[str, Any]] = field(default_factory=dict)
    # D2-8, работа ERP: мои задания на расчёт (`GET /calc/tasks/?mine=1`); `None` — не читали или
    # ERP не ответил (строк и бейджа «Мои расчёты» нет).
    calc_tasks: list[dict[str, Any]] | None = None
    # Счета «Платёжки на подтверждение» и «К выставлению» (ERP `/finance/receivables/?tab=`) и числа
    # вкладок той же доски (`counts`); `None` — ERP не ответил, бейджа и карточек нет.
    invoices_with_proofs: list[dict[str, Any]] = field(default_factory=list)
    invoices_to_issue: list[dict[str, Any]] = field(default_factory=list)
    invoice_counts: dict[str, int] | None = None
    # Проекты на шагах «Договор» и «Оплата» (ERP `/crm/projects/?step=`): договор и акт к действию.
    projects_contract: list[dict[str, Any]] = field(default_factory=list)
    projects_payment: list[dict[str, Any]] = field(default_factory=list)
    # CLAIM-LATE-1: проекты, чью открытую претензию разбирает этот сотрудник (кто — решает ERP)
    projects_claim: list[dict[str, Any]] = field(default_factory=list)
    # ЕВ-З: действующих зон без действующего ответственного (CRM `responsibility-zones/summary`);
    # `None` — не читали, роли не положено или CRM не ответил (карточки нет: ноль был бы ложью).
    zones_without_responsible: int | None = None
    # RESP-3b: объекты без ответственного, которые вправе передать этот сотрудник (CRM, ERP, EDS);
    # `None` — не читали.
    unowned: list[Any] | None = None

    @property
    def deal_index(self) -> dict[int, dict[str, Any]]:
        return {int(d["id"]): d for d in self.deals if isinstance(d.get("id"), int)}


# Виды работы по лидам (секция `queue` каталога): их даёт раздел CRM-лидов; без него BFF не зовёт
# CRM `/inbox` (у сотрудника нет прав CRM на лиды — был бы 403).
LEAD_KINDS = ("answer_lead", "take_lead", "triage_lead")


def wants_inbox(view: View) -> bool:
    return any(view.wants(kind) for kind in LEAD_KINDS)


def wants_approvals(view: View) -> bool:
    return view.wants("approve_quote")


def wants_letters(view: View) -> bool:
    return view.wants("resolve_letter")


def wants_memos(view: View) -> bool:
    return view.wants("approve_memo") or view.wants("pay_memo")


def wants_memo_addressee(view: View) -> bool:
    """Шаг служебки, назначенный лично (права раздела нет): строка в «Моих задачах» у любого
    сотрудника, как `sign_document`. Кому шаг принадлежит, решает EDS (`mine=true`), роль строку
    не режет (STAND22-FIX N1)."""
    return view.wants("sign_document")


def wants_signing(view: View) -> bool:
    return view.wants("sign_document")


# Виды работы по входящим делопроизводства (P8b): поручение, перенос срока, ознакомление.
# `sign_document` — переданный на подпись ИСХ (письмо) и подпись коммерческого документа; обе
# задачи вычисляет EDS (подписант), BFF ролью их не фильтрует.
LETTER_TASK_KINDS = ("instruction", "instruction_extension", "acquaint", "sign_document")
LETTER_TASKS_PATH = "/api/v1/letter-tasks"


def wants_letter_tasks(view: View) -> bool:
    return any(view.wants(kind) for kind in LETTER_TASK_KINDS)


def wants_zones(view: View) -> bool:
    """Сигнал зон — тому, кто назначает людей в зоны: раздел `company.settings` (администратор,
    директор). Вида работы в очереди у него нет, поэтому раздел проверяется прямо."""
    return allows(view.access, "company.settings", "full")


def wants_tickets(view: View) -> bool:
    return view.wants("ticket")


def wants_mail(view: View) -> bool:
    return view.wants("inbound_mail")


def wants_mail_mine(view: View) -> bool:
    """Письма «в работе» у сотрудника или адресованные ему лично — у любого сотрудника
    (W18A-P2-3)."""
    return view.wants("inbound_mail_mine")


def wants_supplier_overdue(view: View) -> bool:
    return view.wants("supplier_overdue")


#: Виды очереди из ERP `/stock/tasks/` (план 0.7, FR-6) и вид строки ERP → вид очереди.
SUPPLY_TASK_KINDS: dict[str, QueueItemKind] = {
    "send_order": "send_supplier_order",
    "partner_date_change": "partner_date_change",
    "receive_goods": "receive_goods",
    "partner_application": "partner_application",
    "order_shortage": "order_shortage",
    "ship_project": "ship_project",
}


def wants_supply_tasks(view: View) -> bool:
    return any(view.wants(kind) for kind in SUPPLY_TASK_KINDS.values())


# Работа ERP «Моих задач» (D2-8): расчёт, счета и платёжки, договор и акт проекта.
INVOICE_KINDS: tuple[QueueItemKind, ...] = ("confirm_payment", "issue_invoice")
PROJECT_KINDS: tuple[QueueItemKind, ...] = ("issue_contract", "attach_scan", "issue_act")
CALC_TASKS_PATH = "/api/v1/calc/tasks/"
# SRV-LIMITS-2: one read serves the queue rows, the menu number and «без ответственного»
# (`with=orphans`); the rows of `state=open` are those of the list without `state`.
CALC_TASKS_PARAMS: dict[str, Any] = {
    "mine": 1,
    "state": "open",
    "limit": 200,
    "with": "orphans",
}
RECEIVABLES_PATH = "/api/v1/finance/receivables/"
# SRV-LIMITS-2: the steps, the open claims and «Мои» in one ERP answer
PROJECT_WORK_PATH = "/api/v1/crm/projects/work/"
WORK_PAGE_SIZE = 50
PROJECTS_PAGE_SIZE = 100


def wants_calc_tasks(view: View) -> bool:
    return wants_work(view, "calc_task")


def wants_invoices(view: View) -> bool:
    return any(wants_work(view, kind) for kind in INVOICE_KINDS)


def wants_project_work(view: View) -> bool:
    return any(wants_work(view, kind) for kind in PROJECT_KINDS)


def wants_projects(view: View) -> bool:
    return allows(view.access, "eds.projects", "read")


async def _project_work(feed: Feed) -> dict[str, Any]:
    payload = await feed.get(
        "erp", PROJECT_WORK_PATH, {"limit": PROJECTS_PAGE_SIZE}, ttl=SNAPSHOT_TTL_SECONDS
    )
    return payload if isinstance(payload, dict) else {}


async def _calc_tasks(feed: Feed) -> Any:
    return await feed.get("erp", CALC_TASKS_PATH, CALC_TASKS_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)


async def _supply_tasks(feed: Feed, view: View, snap: "Snapshot") -> Any:
    params: dict[str, Any] = {"with": "overdue"}
    if snap.covering:
        params["covering"] = sorted(snap.covering)
    # the deputy without the section of their own: ERP decides by the token (403 — no rows)
    return await feed.get(
        "erp",
        SUPPLY_TASKS_PATH,
        params,
        ttl=SNAPSHOT_TTL_SECONDS,
        remember_refusal=not wants_supply_tasks(view),
    )


async def _overdue_orders(feed: Feed, view: View, snap: "Snapshot") -> list[Any] | None:
    """Overdue supplier orders: with the supply tasks when those are read anyway."""
    if wants_supply_tasks(view) or snap.deputy:
        tasks = await _supply_tasks(feed, view, snap)
        if isinstance(tasks, dict) and "overdue" in tasks:
            found = tasks["overdue"]
            return None if found is None else rows(found)
    payload = await feed.get("erp", OVERDUE_PATH, ttl=SNAPSHOT_TTL_SECONDS)
    return None if payload is None else rows(payload)


def _has_more(payload: Any) -> bool:
    return isinstance(payload, dict) and bool(payload.get("next_cursor"))


async def _inbox(
    feed: Feed, params: dict[str, Any] | None = None
) -> dict[str, list[dict[str, Any]]] | None:
    payload = await feed.get("crm", "/api/v1/inbox", params, ttl=SNAPSHOT_TTL_SECONDS)
    if not isinstance(payload, dict):
        return None
    return {key: rows(payload.get(key)) for key in ("escalations", "mine", "unassigned")}


async def _lead_counts(feed: Feed) -> dict[str, int] | None:
    payload = await feed.get("crm", LEAD_COUNTS_PATH, ttl=SNAPSHOT_TTL_SECONDS)
    if not isinstance(payload, dict):
        return None
    counts = {key: payload.get(key) for key in ("waiting", "unassigned")}
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in counts.values()):
        return None
    return {key: int(value) for key, value in counts.items() if isinstance(value, int)}


async def _covering_people(feed: Feed) -> list[dict[str, Any]]:
    """За кого сотрудник сегодня заместитель (CRM `/me/covering`); сбой — пустой список."""
    payload = await feed.account_get("crm", "/api/v1/me/covering", ttl=SNAPSHOT_TTL_SECONDS)
    return [
        row
        for row in rows(payload)
        if isinstance(row.get("user_id"), int) and isinstance(row.get("full_name"), str)
    ][:MAX_COVERED]


async def _covered(feed: Feed, people: list[dict[str, Any]]) -> list[Covered]:
    """Очереди тех, за кого сотрудник заместитель. Права — свои: CRM отдаёт очередь замещаемого
    только назначенному заместителю в период и только по правам заместителя; сбой любого шага даёт
    пустой список (замещение — добавка к очереди, не её условие)."""

    async def one(row: dict[str, Any]) -> Covered | None:
        inbox = await _inbox(feed, {"on_behalf_of": row["user_id"]})
        return Covered(int(row["user_id"]), str(row["full_name"]), inbox) if inbox else None

    found = await asyncio.gather(*(one(row) for row in people))
    return [c for c in found if c is not None]


async def _quote_snapshots(feed: Feed, routes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Снимки КП (клиент, сумма, срок действия) из карточек маршрутов EDS: решающему шаг EDS их
    отдаёт, остальным — нет. Сбой карточки — строка без суммы, а не пустая очередь."""
    ids = [r["id"] for r in routes if isinstance(r.get("id"), str)][:QUOTE_DETAILS_MAX]
    sem = asyncio.Semaphore(QUOTE_DETAILS_PARALLEL)

    async def one(route_id: str) -> tuple[str, dict[str, Any] | None]:
        async with sem:
            body = await feed.get("eds", f"{APPROVALS_PATH}/{route_id}", ttl=SNAPSHOT_TTL_SECONDS)
        quote = body.get("quote") if isinstance(body, dict) else None
        return route_id, quote if isinstance(quote, dict) else None

    found = await asyncio.gather(*(one(i) for i in ids))
    return {route_id: quote for route_id, quote in found if quote is not None}


OVERDUE_PATH = "/api/v1/stock/overdue/"
ORDERS_PATH = "/api/v1/stock/orders/"
CONTRACT_TEMPLATES_PATH = "/api/v1/crm/document-templates/contracts/"
SUPPLY_TASKS_PATH = "/api/v1/stock/tasks/"
# ЕВ-З: сигнал «зона без ответственного» держателям `company.settings` (CRM `ticket_label:read`).
ZONES_SUMMARY_PATH = "/api/v1/responsibility-zones/summary"
TICKETS_PATH = "/api/v1/staff-tickets"
TICKETS_PARAMS = {"status": "new", "limit": 20}
LEAD_COUNTS_PATH = "/api/v1/leads/view-counts"
MAIL_PATH = "/api/v1/inbound-mail"
# Строки «Моих задач» (W18A-P2-3): Новые (без писем «из истории», W18A-P2-2) и мои в работе — всё
# остальное
# (чужие «в работе», «Разобрано») строкой не приходит; решает CRM (`view=tasks`), BFF только просит.
MAIL_PARAMS = {"view": "tasks"}


async def load_snapshot(
    feed: Feed,
    view: View,
    *,
    inbox: bool,
    approvals: bool,
    deals: bool,
    tickets: bool = False,
    eds: bool = False,
    stock: bool = False,
    work: bool = False,
    zones: bool = False,
    menu: bool = False,
) -> Snapshot:
    """Параллельно прочитать нужные источники. `view` — роли «вида» (активная роль, если задана);
    сделки нужны и для подписей к очереди и уведомлениям, поэтому их читает тот, кто их просит."""
    snap = Snapshot()

    # Замещение читается всегда, где читают очередь: строки замещаемого из EDS приходят и тому, у
    # кого по роли таких видов работы нет (подписывает и решает EDS по токену заместителя).
    people = await _covering_people(feed) if inbox and (eds or stock) else []
    snap.deputy = bool(people)
    snap.covering = {
        int(row["user_id"]): {"crm_user_id": int(row["user_id"]), "full_name": row["full_name"]}
        for row in people
    }

    async def load_inbox() -> None:
        if inbox and wants_inbox(view):
            snap.inbox, snap.covered, snap.lead_counts = await asyncio.gather(
                _inbox(feed), _covered(feed, people), _lead_counts(feed)
            )

    async def load_approvals() -> None:
        if approvals and eds and (wants_approvals(view) or snap.deputy):
            payload = await feed.get("eds", APPROVALS_PATH, QUOTE_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)
            if payload is not None:
                snap.quotes = [r for r in rows(payload) if r.get("template") == "quote"]
                snap.quotes_more = _has_more(payload)
                snap.quote_snapshots = await _quote_snapshots(feed, snap.quotes)

    async def load_letters() -> None:
        if eds and wants_letters(view):
            payload = await feed.get("eds", LETTERS_PATH, LETTERS_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)
            if payload is not None:
                snap.letters = rows(payload)
                snap.letters_more = _has_more(payload)
                total = payload.get("total") if isinstance(payload, dict) else None
                if isinstance(total, int):
                    snap.letters_total = total
                elif not snap.letters_more:
                    snap.letters_total = len(snap.letters)

    async def load_memos() -> None:
        if eds and (wants_memos(view) or wants_memo_addressee(view) or snap.deputy):
            payload = await feed.get("eds", APPROVALS_PATH, MEMO_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)
            if payload is not None:
                snap.memos = rows(payload)
                snap.memos_more = _has_more(payload)

    async def load_letter_tasks() -> None:
        if eds and (wants_letter_tasks(view) or snap.deputy):
            payload = await feed.get("eds", LETTER_TASKS_PATH, ttl=SNAPSHOT_TTL_SECONDS)
            if isinstance(payload, dict):
                snap.letter_tasks = {
                    key: rows(payload.get(key))
                    for key in ("instructions", "extensions", "acquaintances", "signatures")
                }

    async def load_signing() -> None:
        if eds and (wants_signing(view) or snap.deputy):
            payload = await feed.get(
                "eds", APPROVALS_PATH, SIGNING_PARAMS, ttl=SNAPSHOT_TTL_SECONDS
            )
            if payload is not None:
                snap.signing = rows(payload)

    async def load_signing_decided() -> None:
        # Only for those who get «awaits visas» rows at all
        if eds and wants_work(view, "issue_contract"):
            payload = await feed.get(
                "eds", APPROVALS_PATH, DECIDED_PARAMS, ttl=SNAPSHOT_TTL_SECONDS
            )
            if payload is not None:
                snap.signing_decided = rows(payload)

    async def load_deals() -> None:
        if deals:
            payload = await feed.get("erp", DEALS_PATH, DEALS_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)
            snap.deals = rows(payload)

    async def load_returned() -> None:
        if eds:
            snap.rework = await load_rework(feed, view)

    async def load_tickets() -> None:
        if tickets and wants_tickets(view):
            payload = await feed.get("crm", TICKETS_PATH, TICKETS_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)
            snap.tickets = rows(payload)
            total = payload.get("total") if isinstance(payload, dict) else None
            snap.tickets_total = total if isinstance(total, int) else len(snap.tickets)

    async def load_zones() -> None:
        if zones and wants_zones(view):
            payload = await feed.get("crm", ZONES_SUMMARY_PATH, ttl=SNAPSHOT_TTL_SECONDS)
            count = payload.get("without_responsible") if isinstance(payload, dict) else None
            if isinstance(count, int) and not isinstance(count, bool):
                snap.zones_without_responsible = count

    async def load_unowned() -> None:
        if not zones:
            return
        from app.unowned import ERP_PATH, collect_with

        async def read(backend: Backend, path: str) -> tuple[Any | None, bool]:
            if path == ERP_PATH and work and wants_calc_tasks(view):
                tasks = await _calc_tasks(feed)
                if tasks is None:
                    return None, False
                if "orphans" in tasks:
                    return {"results": tasks["orphans"]}, False
            payload = await feed.get(backend, path, ttl=SNAPSHOT_TTL_SECONDS, remember_refusal=True)
            return payload, False

        try:
            found = await collect_with(read)
        except Exception:  # noqa: BLE001 - сигнал, а не работа: сбой не роняет Главную
            return
        snap.unowned = list(found.items)

    async def load_mail() -> None:
        if tickets and (wants_mail(view) or wants_mail_mine(view)):
            payload = await feed.get("crm", MAIL_PATH, MAIL_PARAMS, ttl=SNAPSHOT_TTL_SECONDS)
            if isinstance(payload, dict):
                snap.mail = rows(payload)
                total = payload.get("total")
                snap.mail_total = total if isinstance(total, int) else len(snap.mail)
                counts = payload.get("counts")
                if isinstance(counts, dict):
                    snap.mail_counts = {k: v for k, v in counts.items() if isinstance(v, int)}
                mailbox = payload.get("mailbox")
                snap.mail_configured = not (
                    isinstance(mailbox, dict) and mailbox.get("configured") is False
                )

    async def load_stock() -> None:
        if stock and wants_supplier_overdue(view):
            # ERP не ответил — очередь без просроченных заказов, `sources.erp = unavailable`.
            snap.overdue_orders = await _overdue_orders(feed, view, snap) or []
        if stock and (wants_supply_tasks(view) or snap.deputy):
            snap.supply_tasks = rows(await _supply_tasks(feed, view, snap))

    async def load_contract_templates() -> None:
        if work and view.wants("approve_contract_template"):
            payload = await feed.get("erp", CONTRACT_TEMPLATES_PATH, ttl=SNAPSHOT_TTL_SECONDS)
            snap.contract_templates = [
                row for row in rows(payload) if row.get("approval_status") == "on_approval"
            ]

    async def load_claims() -> None:
        # CLAIM-LATE-1: претензия подаётся и по выполненному проекту, поэтому без фильтра по шагу
        if not (work and wants_work(view, "problem_project")):
            return
        snap.projects_claim = rows((await _project_work(feed)).get("claim"))

    async def load_calc() -> None:
        if work and wants_calc_tasks(view):
            payload = await _calc_tasks(feed)
            if isinstance(payload, dict):
                snap.calc_tasks = rows(payload)

    async def load_invoices() -> None:
        if not (work and wants_invoices(view)):
            return

        async def tab(params: dict[str, Any]) -> Any:
            params = {**params, "limit": WORK_PAGE_SIZE}
            return await feed.get("erp", RECEIVABLES_PATH, params, ttl=SNAPSHOT_TTL_SECONDS)

        proofs = await tab({"tab": "proofs", "also": "to_issue"})
        drafts = proofs.get("also") if isinstance(proofs, dict) else None
        if drafts is None and proofs is not None:
            drafts = await tab({"tab": "to_issue"})
        snap.invoices_with_proofs = rows(proofs)
        snap.invoices_to_issue = rows(drafts)
        for payload in (proofs, drafts):
            counts = payload.get("counts") if isinstance(payload, dict) else None
            if isinstance(counts, dict) and all(
                isinstance(counts.get(k), int) for k in ("proofs", "to_issue")
            ):
                snap.invoice_counts = {k: int(counts[k]) for k in ("proofs", "to_issue")}

    async def load_project_work() -> None:
        # Also for whoever only signs or decides: ERP says where the move is ours and who answers
        if not (work and (wants_project_work(view) or wants_projects(view))):
            return

        found = await _project_work(feed)
        snap.projects_contract = rows(found.get("contract"))
        if wants_project_work(view):
            snap.projects_payment = rows(found.get("payment"))

    async def load_menu_views() -> None:
        """The rows of the views behind «Заявки», «Проекты» and overdue orders."""
        if not menu:
            return

        if wants_calc_tasks(view):
            # «Заявки» · «В работе» · «Мои» (`api/erp_calc.list_requests`)
            payload = await _calc_tasks(feed)
            total = payload.get("count") if isinstance(payload, dict) else None
            snap.my_requests = total if isinstance(total, int) else None
        if wants_projects(view):
            # «Проекты» · «Мои» (`api/eds_projects.list_projects`)
            total = (await _project_work(feed)).get("mine_total")
            snap.my_projects = total if isinstance(total, int) else None
        if wants_supplier_overdue(view):
            # «Закупки» · «Только просроченные» (`api/erp_stock.list_orders`)
            found = await _overdue_orders(feed, view, snap)
            if found is None:  # the reader of the list without the right to the queue
                payload = await feed.get(
                    "erp", ORDERS_PATH, {"overdue": 1}, ttl=SNAPSHOT_TTL_SECONDS
                )
                found = rows(payload) if isinstance(payload, dict) else None
            snap.overdue_rows = None if found is None else len(found)

    await asyncio.gather(
        load_menu_views(),
        load_calc(),
        load_invoices(),
        load_project_work(),
        load_claims(),
        load_contract_templates(),
        load_inbox(),
        load_approvals(),
        load_deals(),
        load_tickets(),
        load_mail(),
        load_letters(),
        load_memos(),
        load_returned(),
        load_stock(),
        load_letter_tasks(),
        load_signing(),
        load_signing_decided(),
        load_zones(),
        load_unowned(),
    )
    return snap
