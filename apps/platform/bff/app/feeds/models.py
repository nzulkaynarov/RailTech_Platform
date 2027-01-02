"""Ответы /menu-counters, /queue, /queue/cards, /activity/today, /notifications, /search.

Модели повторяют схемы packages/contracts/openapi/platform-bff.yaml; в тестах ответы проверяются
по самому контракту (`ContractChecker`).
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_serializer

from app.rbac_generated import ModuleCode
from app.test_tag import TestTagged

SourceState = Literal["ok", "unavailable", "not_applicable"]
ObjectKind = Literal[
    "lead",
    "client",
    "request",
    "project",
    "letter",
    "quote",
    "contract",
    "invoice",
    "act",
    "memo",
    "chat",
    "ticket",
    "integration",
    "supplier_order",
    "partner_application",
    "product",
]
StepCode = Literal[
    "REQUEST", "RESOLUTION", "CALCULATION", "QUOTE", "CONTRACT", "PAYMENT", "DONE", "LOST"
]
QueueItemKind = Literal[
    "answer_lead",
    "take_lead",
    # D17G-1: «Разобрать лида» — первая линия передаёт менеджеру с запиской
    "triage_lead",
    "create_request",
    "service_request",
    "resolve_letter",
    "approve_quote",
    "approve_memo",
    "approve_contract_template",
    "rework_document",
    "problem_project",
    "calc_task",
    "supplier_overdue",
    # План 0.7 (FR-6): дела снабженца из ERP `/stock/tasks/`
    "send_supplier_order",
    "partner_date_change",
    "receive_goods",
    "partner_application",
    "order_shortage",
    "ship_project",
    "confirm_payment",
    "issue_invoice",
    "issue_contract",
    "attach_scan",
    "issue_act",
    "pay_memo",
    "overdue_invoice",
    "ticket",
    "integration_issue",
    # P8b (SPEC-v3 §3.2a): поручение по входящему, перенос срока у автора резолюции, «Ознакомиться»
    "instruction",
    "instruction_extension",
    "acquaint",
    # W18A-P2: письмо общего ящика ждёт разбора — ВХ, лид или архив
    "inbound_mail",
    "inbound_mail_mine",
    # EDS-REPLY-1: устарел с СЦ-9 (исходящее не регистрируется без подписи; EDS строки не отдаёт)
    "register_reply",
    # СЦ-9: «Подписать» — исходящее письмо и договор, счёт, акт, КП на моём шаге подписи
    "sign_document",
]
DueLabel = Literal["overdue", "today", "tomorrow", "later", "memo"]
# ГЛ-1: группа списка «Что ждёт вас» и вид работы для фильтра со счётчиком
QueueGroup = Literal["overdue", "today", "later"]
QueueCategory = Literal[
    "sign",
    "approve",
    "resolution",
    "instruction",
    "payment",
    "lead",
    "mail",
    "supply",
    "project",
    "other",
]
NotificationTab = Literal["all", "decisions", "clients", "system"]


class Sources(BaseModel):
    """Состояние источников ответа. `eds` — только когда ответ собран и из EDS (письма, документы
    на согласовании, реестр поиска): без доступа сотрудника к EDS и без обращения к нему поля нет
    (добавляющее поле контракта 0.25.0)."""

    crm: SourceState
    erp: SourceState
    eds: SourceState | None = None

    @model_serializer(mode="wrap")
    def _without_unused_eds(self, handler: Any) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("eds") is None:
            data.pop("eds", None)
        return data


class ObjectRef(TestTagged):
    kind: ObjectKind
    number: str
    title: str | None = None
    path: str
    step: StepCode | None = None


class PersonRef(BaseModel):
    id: str
    name: str
    initials: str = Field(max_length=3)


class MenuCounter(BaseModel):
    module: ModuleCode
    section: str
    count: int = Field(ge=0)
    attention: bool
    view: str | None = None


class MenuCounters(BaseModel):
    items: list[MenuCounter]
    sources: Sources


class QueueOwner(BaseModel):
    """Чья это очередь, если строку видит заместитель («за {имя}», W15-H6)."""

    id: str
    name: str


class QueueItem(BaseModel):
    id: str
    role_id: str
    kind: QueueItemKind
    title: str
    subtitle: str
    due_label: DueLabel
    due_at: datetime | None = None
    object: ObjectRef
    on_behalf_of: QueueOwner | None = None
    # ГЛ-1: «почему это у вас» (из факта источника), группа срока, вид работы фильтра, глагол кнопки
    reason: str | None = None
    group: QueueGroup | None = None
    category: QueueCategory | None = None
    action_label: str | None = None
    # Language-independent step when the kind does not name it: the web picks the button by it.
    action_key: str | None = None
    blocked: bool | None = None
    # ZONE-EXEC-1: свободные зоны расчёта, которые строка даёт взять («Взять расчёт»)
    take_zones: list[Literal["goods", "services"]] = Field(default_factory=list)


class Queue(BaseModel):
    items: list[QueueItem]
    sources: Sources
    # ГЛ-1: один из источников отдал не всё (предел страницы) — «показаны не все»
    truncated: bool | None = None


WaitingKind = Literal["letter_signature", "approval", "instruction"]


class WaitingRow(BaseModel):
    """«Вы ждёте других»: что передано и ждёт ответа не от меня (ГЛ-1)."""

    id: str
    kind: WaitingKind
    object_id: str
    title: str
    waiting_on: QueueOwner | None = None
    waiting_label: str | None = None
    since: datetime
    due_at: datetime | None = None
    remindable: bool
    remind_available_at: datetime | None = None
    object: ObjectRef


class Waiting(BaseModel):
    items: list[WaitingRow]
    truncated: bool | None = None
    sources: Sources


class Reminded(BaseModel):
    reminded_at: datetime


class QueueCard(BaseModel):
    key: str
    label: str
    count: int = Field(ge=0)
    hint: str | None = None
    path: str


class QueueCards(BaseModel):
    cards: list[QueueCard] = Field(max_length=4)
    sources: Sources


class ActivityItem(BaseModel):
    id: str
    actor: PersonRef
    text: str
    code: str | None = None
    module: ModuleCode
    at: datetime
    object: ObjectRef | None = None


class ActivityFeed(BaseModel):
    items: list[ActivityItem]
    sources: Sources


class Notification(TestTagged):
    id: str = Field(pattern=r"^(crm|erp):[0-9]+$")
    tab: NotificationTab
    title: str
    subtitle: str | None = None
    object: ObjectRef | None = None
    # SEND-TRUE-1: переход без объекта своего вида (карточка сотрудника)
    link: str | None = None
    created_at: datetime
    read: bool
    # УВЕД-1: требует действия (решение, ответ) — всплывающее уведомление не закрывается само
    needs_action: bool = False


class NotificationPage(BaseModel):
    items: list[Notification]
    next_cursor: str | None = None
    unread_count: int = Field(ge=0)
    sources: Sources


class SearchHit(BaseModel):
    object: ObjectRef
    title: str
    subtitle: str | None = None


class SearchGroup(BaseModel):
    module: ModuleCode
    items: list[SearchHit] = Field(max_length=10)


class SearchResult(BaseModel):
    groups: list[SearchGroup]
    sources: Sources
