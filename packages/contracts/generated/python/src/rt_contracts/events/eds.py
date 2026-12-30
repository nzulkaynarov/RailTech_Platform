# Сгенерировано scripts/gen_python.py из packages/contracts/events/ — не править руками (make contracts).

from __future__ import annotations

from datetime import date
from enum import Enum, StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AnyUrl,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    RootModel,
)


class Actor(BaseModel):
    """
    Кто сделал: сотрудник (crm_user_id) или система EDS (задача, обработчик шины)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    type: Type
    crm_user_id: int | None = None
    """
    Сотрудник при type=staff
    """


class ActorV2(BaseModel):
    """
    Кто сделал: сотрудник (crm_user_id) или система EDS (задача, обработчик шины)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    type: Type
    crm_user_id: int | None = None
    """
    Сотрудник при type=staff
    """


class Amount(RootModel[str]):
    root: Annotated[str, Field(pattern="^-?\\d+\\.\\d{2}$")]


class AmountV2(RootModel[str]):
    root: Annotated[str, Field(pattern="^-?\\d+\\.\\d{2}$")]


class Approval(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: Uuid
    template: ApprovalTemplate
    object: ApprovalObject
    title: Annotated[str | None, Field(max_length=300, min_length=1)] = None
    """
    Тема для уведомления
    """


class Approval1(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: UuidV2
    template: ApprovalTemplateV2
    object: ApprovalObjectV2
    title: Annotated[str | None, Field(max_length=300, min_length=1)] = None
    """
    Тема для уведомления
    """


class Approval2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: Uuid
    template: ApprovalTemplate
    object: ApprovalObject
    title: Annotated[str | None, Field(max_length=300, min_length=1)] = None
    """
    Тема для уведомления
    """


class Approval3(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: UuidV2
    template: ApprovalTemplateV2
    object: ApprovalObjectV2
    title: Annotated[str | None, Field(max_length=300, min_length=1)] = None
    """
    Тема для уведомления
    """


class Approval4(BaseModel):
    """
    Маршрут согласования или подписи, у которого нет документа EDS (КП, коммерческий документ ERP): ведёт к строке «Задачи»
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: UuidV2
    template: Template
    number: Annotated[str, Field(max_length=64, min_length=1)]


class Approval5(BaseModel):
    """
    Маршрут согласования или подписи, у которого нет документа EDS (КП, коммерческий документ ERP): ведёт к строке «Задачи»
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: UuidV2
    template: Template
    number: Annotated[str, Field(max_length=64, min_length=1)]


class Approval6(BaseModel):
    """
    Маршрут согласования или подписи, у которого нет документа EDS (КП, коммерческий документ ERP): ведёт к строке «Задачи»
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_approval_id: UuidV2
    template: Template
    number: Annotated[str, Field(max_length=64, min_length=1)]


class ApprovalDecidedV1(BaseModel):
    """
    Тип uz.railtech.eds.approval.decided.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Решение на шаге маршрута: approve, return (на доработку), reject; comment обязателен для return и reject. route_status — состояние маршрута после решения (open — есть следующий шаг). Что делает ERP (EDS-03) для approval.object.kind = quote и закрытого маршрута: approved — ИСХ-номер outgoing_number на КП, отправка по channels разблокирована; returned — КП «На доработке» с комментарием; rejected — КП отклонено директором. Одобрение КП, готового позже срока резолюции, допустимо (строка «срок» чек-листа — предупреждение) и помечается approved_late = true.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    approval: Approval
    step: Step
    decision: Decision
    comment: Annotated[str | None, Field(max_length=4000)]
    decided_by: PersonRef
    decided_at: AwareDatetime
    route_status: RouteStatus
    outgoing_number: OutgoingNumber | None
    """
    ИСХ-номер, присвоенный при одобрении КП (маршрут quote закрыт с approved); иначе null
    """
    channels: list[SendChannel] | None = None
    """
    Для одобренного КП: каналы отправки клиенту, выбранные директором
    """
    approved_late: bool | None = None
    """
    Для одобренного КП: true — директор одобрил КП, готовое позже срока резолюции, осознанно приняв опоздание (строка чек-листа due — предупреждение, не блок; решение архитектора 2026-10-26, C1-G-1). Нет поля или false — срок выдержан или не задан. Необязательное
    """
    actor: Actor


class ApprovalDecidedV2(BaseModel):
    """
    Тип uz.railtech.eds.approval.decided.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Решение на шаге маршрута: approve, return (на доработку), reject; comment обязателен для return и reject. route_status — состояние маршрута после решения (open — есть следующий шаг). Что делает ERP (EDS-03) для approval.object.kind = quote и закрытого маршрута: approved — ИСХ-номер outgoing_number на КП, отправка по channels разблокирована; returned — КП «На доработке» с комментарием; rejected — КП отклонено директором. Одобрение КП, готового позже срока резолюции, допустимо (строка «срок» чек-листа — предупреждение) и помечается approved_late = true.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    approval: Approval1
    step: StepV2
    decision: DecisionV2
    comment: Annotated[str | None, Field(max_length=4000)]
    decided_by: PersonRefV2
    decided_at: AwareDatetime
    route_status: RouteStatusV2
    outgoing_number: OutgoingNumberV2 | None
    """
    ИСХ-номер, присвоенный при одобрении КП (маршрут quote закрыт с approved); иначе null
    """
    channels: list[SendChannelV2] | None = None
    """
    Для одобренного КП: каналы отправки клиенту, выбранные директором
    """
    approved_late: bool | None = None
    """
    Для одобренного КП: true — директор одобрил КП, готовое позже срока резолюции, осознанно приняв опоздание (строка чек-листа due — предупреждение, не блок; решение архитектора 2026-10-26, C1-G-1). Нет поля или false — срок выдержан или не задан. Необязательное
    """
    actor: ActorV2


class ApprovalObject(BaseModel):
    """
    Что согласуется. Документ EDS (memo, application, report) — eds_document_id и number; КП ERP (quote) — erp_quote_id, quote_number, quote_version, erp_deal_id (коммерческое содержание остаётся в ERP)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: ApprovalTemplate
    eds_document_id: Uuid | None = None
    number: RegistryNumber | None = None
    erp_quote_id: int | None = None
    quote_number: Annotated[str | None, Field(max_length=64, min_length=1)] = None
    """
    КП-ГГГГ/NNN
    """
    quote_version: Annotated[int | None, Field(ge=1)] = None
    erp_deal_id: int | None = None
    deal_number: Annotated[str | None, Field(max_length=64)] = None


class ApprovalObjectV2(BaseModel):
    """
    Что согласуется. Документ EDS (memo, application, report) — eds_document_id и number; КП ERP (quote) — erp_quote_id, quote_number, quote_version, erp_deal_id (коммерческое содержание остаётся в ERP)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: ApprovalTemplateV2
    eds_document_id: UuidV2 | None = None
    number: RegistryNumberV2 | None = None
    erp_quote_id: int | None = None
    quote_number: Annotated[str | None, Field(max_length=64, min_length=1)] = None
    """
    КП-ГГГГ/NNN
    """
    quote_version: Annotated[int | None, Field(ge=1)] = None
    erp_deal_id: int | None = None
    deal_number: Annotated[str | None, Field(max_length=64)] = None


class ApprovalRequestedV1(BaseModel):
    """
    Тип uz.railtech.eds.approval.requested.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Шаг маршрута стал текущим: открыт маршрут (или новый круг после возврата) — первый шаг; решение `approve` передало маршрут дальше — следующий шаг (например, бухгалтер после директора). step.index — номер этого шага, step.assignee — кто решает. Для КП — после uz.railtech.erp.quote.ready_for_approval.v1. Подписчики v1: platform-bff (колокольчик, «Моя очередь»).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    approval: Approval2
    step: Step
    actor: Actor


class ApprovalRequestedV2(BaseModel):
    """
    Тип uz.railtech.eds.approval.requested.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Шаг маршрута стал текущим: открыт маршрут (или новый круг после возврата) — первый шаг; решение `approve` передало маршрут дальше — следующий шаг (например, бухгалтер после директора). step.index — номер этого шага, step.assignee — кто решает. Для КП — после uz.railtech.erp.quote.ready_for_approval.v1. Подписчики v1: platform-bff (колокольчик, «Моя очередь»).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    approval: Approval3
    step: StepV2
    actor: ActorV2


class ApprovalTemplate(StrEnum):
    """
    Шаблон маршрута (runbook §2.5): memo — директор, затем бухгалтер, если указана сумма; quote — директор с чек-листом; application, report — директор
    """

    memo = "memo"
    application = "application"
    report = "report"
    quote = "quote"


class ApprovalTemplateV2(StrEnum):
    """
    Шаблон маршрута (runbook §2.5): memo — директор, затем бухгалтер, если указана сумма; quote — директор с чек-листом; application, report — директор
    """

    memo = "memo"
    application = "application"
    report = "report"
    quote = "quote"


class Assignee(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    zone: Zone


class AssigneeV2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    zone: ZoneV2


class Attachment(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    filename: Annotated[str, Field(max_length=255, min_length=1)]
    content_type: Annotated[
        str, Field(max_length=127, pattern="^[a-z0-9.+-]+/[A-Za-z0-9.+-]+$")
    ]
    size: Annotated[int, Field(ge=0, le=20971520)]
    """
    Байт; не больше 20 МиБ на файл
    """
    sha256: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    """
    Контрольная сумма содержимого: CRM сверяет скачанное
    """


class Author(BaseModel):
    """
    Кто загрузил: сотрудник Платформы (crm_user_id) или пользователь Кабинета
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind9
    ref: Annotated[int, Field(ge=1)]


class Authority(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_authority_id: Uuid
    holder: Holder
    basis: Basis3
    basis_number: Annotated[str | None, Field(max_length=64)] = None
    valid_to: date
    days_left: Annotated[int, Field(ge=0)]


class Basis(StrEnum):
    charter = "charter"
    order = "order"
    power_of_attorney = "power_of_attorney"


class Basis2(Enum):
    charter = "charter"
    order = "order"
    power_of_attorney = "power_of_attorney"
    NoneType_None = None


class Basis3(StrEnum):
    charter = "charter"
    order = "order"
    power_of_attorney = "power_of_attorney"


class Content(BaseModel):
    """
    Тело письма шифртекстом: Fernet с ключом urlsafe_b64(HMAC-SHA256(секрет пары «eds → crm», "rt-mail/v1/content")); открытый текст — JSON {text, html|null, links: [{url, expires_at}]}. Первым шифрует первый секрет пары, CRM пробует каждый действующий
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    alg: Literal["fernet-pair-v1"]
    ciphertext: Annotated[str, Field(max_length=4194304, min_length=1)]


class Currency(RootModel[str]):
    root: Annotated[str, Field(pattern="^[A-Z]{3}$")]


class CurrencyV2(RootModel[str]):
    root: Annotated[str, Field(pattern="^[A-Z]{3}$")]


class Decision(StrEnum):
    approve = "approve"
    return_ = "return"
    reject = "reject"


class Decision1(StrEnum):
    signed = "signed"
    rejected = "rejected"


class DecisionV2(StrEnum):
    approve = "approve"
    return_ = "return"
    reject = "reject"


class DispatchMethod(StrEnum):
    email = "email"
    paper = "paper"
    courier = "courier"
    edo = "edo"
    other = "other"


class Document(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: Uuid
    kind: DocumentKind
    number: RegistryNumber
    subject: Annotated[str, Field(max_length=300, min_length=1)]
    author: PersonRef
    addressee: PersonRef | None = None
    registered_at: AwareDatetime
    amount: Money | None = None
    due_date: date | None = None
    erp_deal_id: int | None = None
    """
    Связь с проектом (заявкой) ERP
    """
    deal_number: Annotated[str | None, Field(max_length=64)] = None


class Document1(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: UuidV2
    kind: DocumentKindV2
    number: RegistryNumberV2
    subject: Annotated[str, Field(max_length=300, min_length=1)]
    author: PersonRefV2
    addressee: PersonRefV2 | None = None
    registered_at: AwareDatetime
    amount: MoneyV2 | None = None
    due_date: date | None = None
    erp_deal_id: int | None = None
    """
    Связь с проектом (заявкой) ERP
    """
    deal_number: Annotated[str | None, Field(max_length=64)] = None
    letter: Letter | None = None
    """
    Только у исходящего письма (`kind = letter_out`), необязательное (ЛИД-8, ADR-0026, 2026-11-16): кому письмо и на какое входящее отвечает. ERP по нему ведёт «Письма» в кабинете компании-получателя — по ссылке на компанию (`recipient.erp_company_id`) или точному ИНН получателя.
    """


class Document2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: Uuid
    kind: DocumentKind
    number: RegistryNumber
    subject: Annotated[str, Field(max_length=300, min_length=1)]
    author: PersonRef
    signer: PersonRef
    authority_id: UUID | None = None
    basis: Basis
    basis_text: str | None = None
    acting_for: PersonRef | None = None
    signed_at: AwareDatetime
    verification_code: Annotated[str, Field(pattern="^[A-Za-z0-9_-]{8,32}$")]
    verification_url: AnyUrl
    pdf_hash: Annotated[str | None, Field(pattern="^[0-9a-f]{64}$")] = None
    dispatch_method: DispatchMethod | None = None
    in_reply_to: UUID | None = None
    erp_deal_id: int | None = None
    deal_number: Annotated[str | None, Field(max_length=64)] = None


class Document3(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: UuidV2
    kind: DocumentKindV2
    number: RegistryNumberV2
    subject: Annotated[str, Field(max_length=300, min_length=1)]
    author: PersonRefV2
    signer: PersonRefV2
    authority_id: UUID | None = None
    basis: Basis
    basis_text: str | None = None
    acting_for: PersonRefV2 | None = None
    signed_at: AwareDatetime
    verification_code: Annotated[str, Field(pattern="^[A-Za-z0-9_-]{8,32}$")]
    verification_url: AnyUrl
    pdf_hash: Annotated[str | None, Field(pattern="^[0-9a-f]{64}$")] = None
    dispatch_method: DispatchMethod | None = None
    in_reply_to: UUID | None = None
    erp_deal_id: int | None = None
    deal_number: Annotated[str | None, Field(max_length=64)] = None


class DocumentArchivedV1(BaseModel):
    """
    Тип uz.railtech.eds.document.archived.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Документ перенесён в архив; номер не освобождается (runbook §2.1). Публикуется автоматически, без отдельной операции: маршрут документа завершён окончательно — одобрен на последнем шаге (служебная записка без суммы, заявление, отчёт — approved; с суммой — paid) или отклонён (rejected); исходящее письмо — при отправке (sent). Документ сохраняет итоговый статус. Входящие письма (kind = letter_in) в C1 в архив не переносятся.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    document: DocumentRef
    archived_at: AwareDatetime
    reason: Annotated[str | None, Field(max_length=1000)] = None
    actor: Actor


class DocumentArchivedV2(BaseModel):
    """
    Тип uz.railtech.eds.document.archived.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Документ перенесён в архив; номер не освобождается (runbook §2.1). Публикуется автоматически, без отдельной операции: маршрут документа завершён окончательно — одобрен на последнем шаге (служебная записка без суммы, заявление, отчёт — approved; с суммой — paid) или отклонён (rejected); исходящее письмо — при отправке (sent). Документ сохраняет итоговый статус. Входящие письма (kind = letter_in) в C1 в архив не переносятся.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    document: DocumentRefV2
    archived_at: AwareDatetime
    reason: Annotated[str | None, Field(max_length=1000)] = None
    actor: ActorV2


class DocumentKind(StrEnum):
    """
    Тип документа реестра EDS: входящее, исходящее письмо, служебная записка, заявление, отчёт
    """

    letter_in = "letter_in"
    letter_out = "letter_out"
    memo = "memo"
    application = "application"
    report = "report"


class DocumentKindV2(StrEnum):
    """
    Тип документа реестра EDS: входящее, исходящее письмо, служебная записка, заявление, отчёт
    """

    letter_in = "letter_in"
    letter_out = "letter_out"
    memo = "memo"
    application = "application"
    report = "report"


class DocumentNoticeRequestedV1(BaseModel):
    """
    Тип uz.railtech.eds.document.notice_requested.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Уведомление сотрудникам по документу EDS, у которого нет входящего письма (СЦ-9): автору служебной записки (заявления, отчёта) — решение директора (`memo_decided`) и оплата (`memo_paid`); подписанту — передан проект исходящего письма (`letter_sign_requested`); держателям права `signing.manage` — подписать некому (`letter_signer_missing`, ссылка на Настройки → Права подписи); автору — письмо подписал другой сотрудник (`letter_signed`, только письма не в ответ на входящее: для ответов есть `notice.requested`). Текст (RU) готовит EDS, доставляет CRM тем же путём, что `notice.requested`: строка колокольчика (`staff_notifications`, объект — документ, `kind = eds.<kind>`) и сообщение в Telegram, где он привязан. Один эффект на повтор доставки (inbox CRM). Ссылки на `_defs.v2.json`: номер документа — с обозначением из настроек нумерации. Подписчики v1: crm (доставка).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует уведомление с этим ключом один раз на причину (документ, вид, круг согласования или оплата)
    """
    kind: Kind
    """
    memo_decided — директор согласовал или отклонил (автору); memo_paid — бухгалтер отметил оплату (автору); letter_sign_requested — проект письма ждёт подписи (подписанту); letter_signer_missing — подписать некому (держателям `signing.manage`); letter_signed — письмо подписал другой сотрудник (автору)
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id получателей
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU)
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: комментарий решения, сумма и дата оплаты, тема и автор письма
    """
    document: NoticeDocumentRefV2
    actor: Actor
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class DocumentNoticeRequestedV21(BaseModel):
    """
    Тип uz.railtech.eds.document.notice_requested.v2, источник rt://eds. v2 (ГЛ-0, ГЛ-1, ГЛ-2, 2026-11-22): `letter_sign_withdrawn` (автор отозвал письмо с подписи), `approval_reminder` (напоминание о шаге согласования) и новые виды уведомлений о задачах «Главной» — `approve_quote` (КП ждёт решения директора), `resolve_letter` (входящее письмо ждёт резолюции), `approve_memo` и `pay_memo` (шаг маршрута служебки пришёл к сотруднику), `sign_commercial` и `visa_commercial` (подпись и виза коммерческого документа), `rework_document` (документ вернули автору); объект — `document`, `letter` или `approval` (КП и подпись коммерческого документа не имеют документа EDS); остальное — как v1. Поле data конверта (envelope.v1.json). Уведомление сотрудникам по документу EDS, у которого нет входящего письма (СЦ-9): автору служебной записки (заявления, отчёта) — решение директора (`memo_decided`) и оплата (`memo_paid`); подписанту — передан проект исходящего письма (`letter_sign_requested`); держателям права `signing.manage` — подписать некому (`letter_signer_missing`, ссылка на Настройки → Права подписи); автору — письмо подписал другой сотрудник (`letter_signed`, только письма не в ответ на входящее: для ответов есть `notice.requested`). Текст (RU) готовит EDS, доставляет CRM тем же путём, что `notice.requested`: строка колокольчика (`staff_notifications`, объект — документ, `kind = eds.<kind>`) и сообщение в Telegram, где он привязан. Один эффект на повтор доставки (inbox CRM). Ссылки на `_defs.v2.json`: номер документа — с обозначением из настроек нумерации. Подписчики v2: crm (доставка). Одно уведомление на приход задачи к сотруднику (ключ — шаг маршрута или письмо); Telegram — только для решений (подписать, согласовать, резолюция, оплата, виза), `rework_document` — только колокольчик.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует уведомление с этим ключом один раз на причину (документ, вид, круг согласования или оплата)
    """
    kind: Kind1
    """
    memo_decided — директор согласовал или отклонил (автору); memo_paid — бухгалтер отметил оплату (автору); letter_sign_requested — проект письма ждёт подписи (подписанту); letter_signer_missing — подписать некому (держателям `signing.manage`); letter_signed — письмо подписал другой сотрудник (автору); approve_quote — КП ждёт решения (держателям права решения); resolve_letter — входящее письмо ждёт резолюции (адресату); approve_memo — шаг «Директор» служебки, заявления или отчёта пришёл к сотруднику; pay_memo — шаг «Бухгалтер» (оплата); sign_commercial — шаг «Подписать» коммерческого документа (подписанту); visa_commercial — шаг визы финансиста или юриста; rework_document — документ вернули на доработку (автору, только колокольчик); letter_sign_withdrawn — автор отозвал письмо с подписи (бывшему подписанту); approval_reminder — автор напомнил о шаге согласования (текущему согласующему)
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id получателей
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU)
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: комментарий решения, сумма и дата оплаты, тема и автор письма
    """
    actor: Actor
    document: NoticeDocumentRefV2
    letter: LetterRefV2 | None = None
    approval: Approval4 | None = None
    """
    Маршрут согласования или подписи, у которого нет документа EDS (КП, коммерческий документ ERP): ведёт к строке «Задачи»
    """
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class DocumentNoticeRequestedV22(BaseModel):
    """
    Тип uz.railtech.eds.document.notice_requested.v2, источник rt://eds. v2 (ГЛ-0, ГЛ-1, ГЛ-2, 2026-11-22): `letter_sign_withdrawn` (автор отозвал письмо с подписи), `approval_reminder` (напоминание о шаге согласования) и новые виды уведомлений о задачах «Главной» — `approve_quote` (КП ждёт решения директора), `resolve_letter` (входящее письмо ждёт резолюции), `approve_memo` и `pay_memo` (шаг маршрута служебки пришёл к сотруднику), `sign_commercial` и `visa_commercial` (подпись и виза коммерческого документа), `rework_document` (документ вернули автору); объект — `document`, `letter` или `approval` (КП и подпись коммерческого документа не имеют документа EDS); остальное — как v1. Поле data конверта (envelope.v1.json). Уведомление сотрудникам по документу EDS, у которого нет входящего письма (СЦ-9): автору служебной записки (заявления, отчёта) — решение директора (`memo_decided`) и оплата (`memo_paid`); подписанту — передан проект исходящего письма (`letter_sign_requested`); держателям права `signing.manage` — подписать некому (`letter_signer_missing`, ссылка на Настройки → Права подписи); автору — письмо подписал другой сотрудник (`letter_signed`, только письма не в ответ на входящее: для ответов есть `notice.requested`). Текст (RU) готовит EDS, доставляет CRM тем же путём, что `notice.requested`: строка колокольчика (`staff_notifications`, объект — документ, `kind = eds.<kind>`) и сообщение в Telegram, где он привязан. Один эффект на повтор доставки (inbox CRM). Ссылки на `_defs.v2.json`: номер документа — с обозначением из настроек нумерации. Подписчики v2: crm (доставка). Одно уведомление на приход задачи к сотруднику (ключ — шаг маршрута или письмо); Telegram — только для решений (подписать, согласовать, резолюция, оплата, виза), `rework_document` — только колокольчик.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует уведомление с этим ключом один раз на причину (документ, вид, круг согласования или оплата)
    """
    kind: Kind1
    """
    memo_decided — директор согласовал или отклонил (автору); memo_paid — бухгалтер отметил оплату (автору); letter_sign_requested — проект письма ждёт подписи (подписанту); letter_signer_missing — подписать некому (держателям `signing.manage`); letter_signed — письмо подписал другой сотрудник (автору); approve_quote — КП ждёт решения (держателям права решения); resolve_letter — входящее письмо ждёт резолюции (адресату); approve_memo — шаг «Директор» служебки, заявления или отчёта пришёл к сотруднику; pay_memo — шаг «Бухгалтер» (оплата); sign_commercial — шаг «Подписать» коммерческого документа (подписанту); visa_commercial — шаг визы финансиста или юриста; rework_document — документ вернули на доработку (автору, только колокольчик); letter_sign_withdrawn — автор отозвал письмо с подписи (бывшему подписанту); approval_reminder — автор напомнил о шаге согласования (текущему согласующему)
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id получателей
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU)
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: комментарий решения, сумма и дата оплаты, тема и автор письма
    """
    actor: Actor
    document: NoticeDocumentRefV2 | None = None
    letter: LetterRefV2
    approval: Approval5 | None = None
    """
    Маршрут согласования или подписи, у которого нет документа EDS (КП, коммерческий документ ERP): ведёт к строке «Задачи»
    """
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class DocumentNoticeRequestedV23(BaseModel):
    """
    Тип uz.railtech.eds.document.notice_requested.v2, источник rt://eds. v2 (ГЛ-0, ГЛ-1, ГЛ-2, 2026-11-22): `letter_sign_withdrawn` (автор отозвал письмо с подписи), `approval_reminder` (напоминание о шаге согласования) и новые виды уведомлений о задачах «Главной» — `approve_quote` (КП ждёт решения директора), `resolve_letter` (входящее письмо ждёт резолюции), `approve_memo` и `pay_memo` (шаг маршрута служебки пришёл к сотруднику), `sign_commercial` и `visa_commercial` (подпись и виза коммерческого документа), `rework_document` (документ вернули автору); объект — `document`, `letter` или `approval` (КП и подпись коммерческого документа не имеют документа EDS); остальное — как v1. Поле data конверта (envelope.v1.json). Уведомление сотрудникам по документу EDS, у которого нет входящего письма (СЦ-9): автору служебной записки (заявления, отчёта) — решение директора (`memo_decided`) и оплата (`memo_paid`); подписанту — передан проект исходящего письма (`letter_sign_requested`); держателям права `signing.manage` — подписать некому (`letter_signer_missing`, ссылка на Настройки → Права подписи); автору — письмо подписал другой сотрудник (`letter_signed`, только письма не в ответ на входящее: для ответов есть `notice.requested`). Текст (RU) готовит EDS, доставляет CRM тем же путём, что `notice.requested`: строка колокольчика (`staff_notifications`, объект — документ, `kind = eds.<kind>`) и сообщение в Telegram, где он привязан. Один эффект на повтор доставки (inbox CRM). Ссылки на `_defs.v2.json`: номер документа — с обозначением из настроек нумерации. Подписчики v2: crm (доставка). Одно уведомление на приход задачи к сотруднику (ключ — шаг маршрута или письмо); Telegram — только для решений (подписать, согласовать, резолюция, оплата, виза), `rework_document` — только колокольчик.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует уведомление с этим ключом один раз на причину (документ, вид, круг согласования или оплата)
    """
    kind: Kind1
    """
    memo_decided — директор согласовал или отклонил (автору); memo_paid — бухгалтер отметил оплату (автору); letter_sign_requested — проект письма ждёт подписи (подписанту); letter_signer_missing — подписать некому (держателям `signing.manage`); letter_signed — письмо подписал другой сотрудник (автору); approve_quote — КП ждёт решения (держателям права решения); resolve_letter — входящее письмо ждёт резолюции (адресату); approve_memo — шаг «Директор» служебки, заявления или отчёта пришёл к сотруднику; pay_memo — шаг «Бухгалтер» (оплата); sign_commercial — шаг «Подписать» коммерческого документа (подписанту); visa_commercial — шаг визы финансиста или юриста; rework_document — документ вернули на доработку (автору, только колокольчик); letter_sign_withdrawn — автор отозвал письмо с подписи (бывшему подписанту); approval_reminder — автор напомнил о шаге согласования (текущему согласующему)
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id получателей
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU)
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: комментарий решения, сумма и дата оплаты, тема и автор письма
    """
    actor: Actor
    document: NoticeDocumentRefV2 | None = None
    letter: LetterRefV2 | None = None
    approval: Approval6
    """
    Маршрут согласования или подписи, у которого нет документа EDS (КП, коммерческий документ ERP): ведёт к строке «Задачи»
    """
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class DocumentNoticeRequestedV2(
    RootModel[
        DocumentNoticeRequestedV21
        | DocumentNoticeRequestedV22
        | DocumentNoticeRequestedV23
    ]
):
    root: Annotated[
        DocumentNoticeRequestedV21
        | DocumentNoticeRequestedV22
        | DocumentNoticeRequestedV23,
        Field(title="Запрошено уведомление по документу (EDS)"),
    ]
    """
    Тип uz.railtech.eds.document.notice_requested.v2, источник rt://eds. v2 (ГЛ-0, ГЛ-1, ГЛ-2, 2026-11-22): `letter_sign_withdrawn` (автор отозвал письмо с подписи), `approval_reminder` (напоминание о шаге согласования) и новые виды уведомлений о задачах «Главной» — `approve_quote` (КП ждёт решения директора), `resolve_letter` (входящее письмо ждёт резолюции), `approve_memo` и `pay_memo` (шаг маршрута служебки пришёл к сотруднику), `sign_commercial` и `visa_commercial` (подпись и виза коммерческого документа), `rework_document` (документ вернули автору); объект — `document`, `letter` или `approval` (КП и подпись коммерческого документа не имеют документа EDS); остальное — как v1. Поле data конверта (envelope.v1.json). Уведомление сотрудникам по документу EDS, у которого нет входящего письма (СЦ-9): автору служебной записки (заявления, отчёта) — решение директора (`memo_decided`) и оплата (`memo_paid`); подписанту — передан проект исходящего письма (`letter_sign_requested`); держателям права `signing.manage` — подписать некому (`letter_signer_missing`, ссылка на Настройки → Права подписи); автору — письмо подписал другой сотрудник (`letter_signed`, только письма не в ответ на входящее: для ответов есть `notice.requested`). Текст (RU) готовит EDS, доставляет CRM тем же путём, что `notice.requested`: строка колокольчика (`staff_notifications`, объект — документ, `kind = eds.<kind>`) и сообщение в Telegram, где он привязан. Один эффект на повтор доставки (inbox CRM). Ссылки на `_defs.v2.json`: номер документа — с обозначением из настроек нумерации. Подписчики v2: crm (доставка). Одно уведомление на приход задачи к сотруднику (ключ — шаг маршрута или письмо); Telegram — только для решений (подписать, согласовать, резолюция, оплата, виза), `rework_document` — только колокольчик.
    """


class DocumentNoticeResolvedV11(BaseModel):
    """
    Тип uz.railtech.eds.document.notice_resolved.v1, источник rt://eds (КОЛОКОЛ-1, 2026-11-29). Задание, о котором EDS просила уведомлением `document.notice_requested`, больше не ждёт сотрудника: шаг решён, маршрут отозван или возвращён, письмо получило резолюцию, подписант сменён. CRM снимает строки колокольчика «Требуют действия» (помечает прочитанными) — одним механизмом для всех видов. Адресация: `notice_keys` — ключи исходных уведомлений (строка совпадает точно или как начало до двоеточия: `approval:<id>:s2` снимает `approval:<id>:s2:visa_commercial`) или `object` (+ `kinds`) — для строк без ключа, созданных до события. `recipients` сужает снятие до названных сотрудников (подписант сменён — снимается только у прежнего). Повтор безвреден: прочитанное не меняется. Поле data конверта (envelope.v1.json). Подписчики: crm.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    reason: Reason
    """
    done — решено или исполнено; cancelled — отозвано, возвращено, заменено версией; reassigned — задание передано другому
    """
    notice_keys: Annotated[list[NoticeKey], Field(max_length=20, min_length=1)]
    """
    Ключи исходных уведомлений (`notice_key` из `document.notice_requested`)
    """
    object: Object | None = None
    """
    Объект задания: маршрут, документ или письмо
    """
    kinds: Annotated[list[Kind5] | None, Field(max_length=15, min_length=1)] = None
    """
    Только эти виды `document.notice_requested` (с `object`); нет поля — все виды объекта
    """
    recipients: Annotated[list[int] | None, Field(max_length=50, min_length=1)] = None
    """
    crm_user_id: снять только у них; нет поля — у всех получателей
    """
    actor: Actor


class DocumentNoticeResolvedV12(BaseModel):
    """
    Тип uz.railtech.eds.document.notice_resolved.v1, источник rt://eds (КОЛОКОЛ-1, 2026-11-29). Задание, о котором EDS просила уведомлением `document.notice_requested`, больше не ждёт сотрудника: шаг решён, маршрут отозван или возвращён, письмо получило резолюцию, подписант сменён. CRM снимает строки колокольчика «Требуют действия» (помечает прочитанными) — одним механизмом для всех видов. Адресация: `notice_keys` — ключи исходных уведомлений (строка совпадает точно или как начало до двоеточия: `approval:<id>:s2` снимает `approval:<id>:s2:visa_commercial`) или `object` (+ `kinds`) — для строк без ключа, созданных до события. `recipients` сужает снятие до названных сотрудников (подписант сменён — снимается только у прежнего). Повтор безвреден: прочитанное не меняется. Поле data конверта (envelope.v1.json). Подписчики: crm.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    reason: Reason
    """
    done — решено или исполнено; cancelled — отозвано, возвращено, заменено версией; reassigned — задание передано другому
    """
    notice_keys: Annotated[
        list[NoticeKey] | None, Field(max_length=20, min_length=1)
    ] = None
    """
    Ключи исходных уведомлений (`notice_key` из `document.notice_requested`)
    """
    object: Object1
    """
    Объект задания: маршрут, документ или письмо
    """
    kinds: Annotated[list[Kind7] | None, Field(max_length=15, min_length=1)] = None
    """
    Только эти виды `document.notice_requested` (с `object`); нет поля — все виды объекта
    """
    recipients: Annotated[list[int] | None, Field(max_length=50, min_length=1)] = None
    """
    crm_user_id: снять только у них; нет поля — у всех получателей
    """
    actor: Actor


class DocumentNoticeResolvedV1(
    RootModel[DocumentNoticeResolvedV11 | DocumentNoticeResolvedV12]
):
    root: Annotated[
        DocumentNoticeResolvedV11 | DocumentNoticeResolvedV12,
        Field(title="Задание выполнено, отменено или передано (EDS)"),
    ]
    """
    Тип uz.railtech.eds.document.notice_resolved.v1, источник rt://eds (КОЛОКОЛ-1, 2026-11-29). Задание, о котором EDS просила уведомлением `document.notice_requested`, больше не ждёт сотрудника: шаг решён, маршрут отозван или возвращён, письмо получило резолюцию, подписант сменён. CRM снимает строки колокольчика «Требуют действия» (помечает прочитанными) — одним механизмом для всех видов. Адресация: `notice_keys` — ключи исходных уведомлений (строка совпадает точно или как начало до двоеточия: `approval:<id>:s2` снимает `approval:<id>:s2:visa_commercial`) или `object` (+ `kinds`) — для строк без ключа, созданных до события. `recipients` сужает снятие до названных сотрудников (подписант сменён — снимается только у прежнего). Повтор безвреден: прочитанное не меняется. Поле data конверта (envelope.v1.json). Подписчики: crm.
    """


class DocumentRef(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: Uuid
    kind: DocumentKind
    number: RegistryNumber


class DocumentRefV2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: UuidV2
    kind: DocumentKindV2
    number: RegistryNumberV2


class DocumentRegisteredV1(BaseModel):
    """
    Тип uz.railtech.eds.document.registered.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Документ получил номер реестра: служебная записка (СЗ), заявление (ЗЯ), отчёт (ОТ) — при создании; исходящее письмо (ИСХ) — при отправке. Входящие письма — letter.registered.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    document: Document
    actor: Actor


class DocumentRegisteredV2(BaseModel):
    """
    Тип uz.railtech.eds.document.registered.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Документ получил номер реестра: служебная записка (СЗ), заявление (ЗЯ), отчёт (ОТ) — при создании; исходящее письмо (ИСХ) — при отправке. Входящие письма — letter.registered. Исходящее письмо с 2026-11-16 несёт необязательный блок `document.letter` (получатель, «в ответ на») — ADR-0026.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    document: Document1
    actor: ActorV2


class DocumentSignedV1(BaseModel):
    """
    Тип uz.railtech.eds.document.signed.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Официальный документ подписан уполномоченным лицом из реестра полномочий (SIGN-3, ADR-0024): присвоен номер ИСХ, сгенерирован код проверки, снята плашка «ПРОЕКТ». Подписчики: erp (проекция для публичной проверки в кабинете по /v/<код>), crm.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    document: Document2
    actor: Actor


class DocumentSignedV2(BaseModel):
    """
    Тип uz.railtech.eds.document.signed.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Официальный документ подписан уполномоченным лицом из реестра полномочий (SIGN-3, ADR-0024): присвоен номер ИСХ, сгенерирован код проверки, снята плашка «ПРОЕКТ». Подписчики: erp (проекция для публичной проверки в кабинете по /v/<код>), crm.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    document: Document3
    actor: ActorV2


class EdsPermission(RootModel[str]):
    root: Annotated[str, Field(pattern="^[a-z_]+\\.[a-z_]+$")]
    """
    Код права EDS (runbook волны 12 §2.2). Шаблон, а не перечень: новый код не ломает события v1; перечень кодов — EdsPermission в openapi/eds.yaml и edsPermission в platform-rbac.schema.json
    """


class EdsPermissionV2(RootModel[str]):
    root: Annotated[str, Field(pattern="^[a-z_]+\\.[a-z_]+$")]
    """
    Код права EDS (runbook волны 12 §2.2). Шаблон, а не перечень: новый код не ломает события v1; перечень кодов — EdsPermission в openapi/eds.yaml и edsPermission в platform-rbac.schema.json
    """


class ErpLinks(BaseModel):
    """
    Ссылки на коммерческие объекты ERP и клиента CRM. Ключи erp_request_id, erp_deal_id, deal_number есть всегда; null — письмо ещё не связано с заявкой (зарегистрировано вручную до erp.request.created)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_request_id: int | None
    """
    Заявка ERP (request.created)
    """
    erp_deal_id: int | None
    """
    Сделка ERP (Deal), к которой относится письмо
    """
    deal_number: Annotated[str | None, Field(max_length=64)]
    """
    Бизнес-номер заявки или проекта ERP (ЗВ-ГГГГ-NNN, ПР-ГГГГ-NNN)
    """
    crm_client_id: int | None = None
    erp_company_id: int | None = None


class ErpLinksV2(BaseModel):
    """
    Ссылки на коммерческие объекты ERP и клиента CRM. Ключи erp_request_id, erp_deal_id, deal_number есть всегда; null — письмо ещё не связано с заявкой (зарегистрировано вручную до erp.request.created)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_request_id: int | None
    """
    Заявка ERP (request.created)
    """
    erp_deal_id: int | None
    """
    Сделка ERP (Deal), к которой относится письмо
    """
    deal_number: Annotated[str | None, Field(max_length=64)]
    """
    Бизнес-номер заявки или проекта ERP (ЗВ-ГГГГ-NNN, ПР-ГГГГ-NNN)
    """
    crm_client_id: int | None = None
    erp_company_id: int | None = None


class File(BaseModel):
    """
    Исходный файл — первая версия файла, которым владеет импорт
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_file_id: Uuid
    version: Annotated[int, Field(ge=1)]
    name: Annotated[str, Field(max_length=255, min_length=1)]
    content_type: Annotated[str, Field(max_length=128)]
    size: Annotated[int, Field(ge=0)]
    sha256: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class Holder(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    full_name: Annotated[str, Field(max_length=255, min_length=1)]


class ImportRegisteredV1(BaseModel):
    """
    Тип uz.railtech.eds.import.registered.v1, источник rt://eds. Поле data конверта (envelope.v1.json). ADR-0034 §4 п. 1: EDS зарегистрировал импорт (файл или вставленный текст), выдал номер и сохранил исходный файл первой версией. `import_id` — постоянный идентификатор (ключ связей, повтора и дедупликации; номер можно изменить, `import_id` не меняется никогда). Подписчик (ERP, срез ИМП-1б) читает файл у EDS по служебному токену и запускает разбор; код номер не разбирает. Исключение — источник `platform` с ключом `legacy:price` или `legacy:request` (прежние входы «Загрузить прайс» и «Разобрать заявку», ИМП-1г-2): файл разбирает прежний путь, подписчик черновик не заводит и файл не читает, а лишь сообщает `erp.import.parsed` «Ждёт проверки» — экран проверки прежний до ИМП-2. Письмо из почты CRM (`source.kind = mail`, ИМП-4, кнопка «Импорт»): `file` — текст письма с заголовком (`.txt`), `type_hint = letter_in`, `parts` — вложения письма; `source.ref` — `mail:<id письма в CRM>`, `import_id` — тот, что назначил CRM (`crm.import.submitted`).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    import_id: Uuid
    number: Annotated[str, Field(max_length=64, min_length=1)]
    """
    Номер импорта для показа человеку (вид `import`, по умолчанию IMP-ГГГГ-NNNN)
    """
    type_hint: Annotated[str | None, Field(max_length=64)]
    """
    Код типа документа — подсказка точки входа; null — «не определён». Подтверждает тип человек (erp.import.applied)
    """
    file: File
    """
    Исходный файл — первая версия файла, которым владеет импорт
    """
    source: Source
    """
    Откуда пришёл импорт: окно Платформы, Кабинет или почта
    """
    author: Author
    """
    Кто загрузил: сотрудник Платформы (crm_user_id) или пользователь Кабинета
    """
    parts: Annotated[list[Part] | None, Field(max_length=50)] = None
    """
    Части письма (ИМП-4): вложения, у каждой свой номер `<номер импорта>/<n>` и файл-оригинал в EDS. Только `source.kind = mail`; в остальных источниках поля нет. Само письмо — `file`. Подписчик может читать только `file`: части разбираются отдельным срезом
    """


class ImportRereadRequestedV1(BaseModel):
    """
    Тип uz.railtech.eds.import.reread_requested.v1, источник rt://eds. Поле data конверта (envelope.v1.json). ADR-0034 §4 п. 2 (ИМП-2, «без тупика»): сотрудник выбрал тип файла одним нажатием или просит прочитать файл заново, потому что тип не определён, файл не прочитан или строк не найдено. EDS возвращает импорт в «Разбирается» и сообщает ERP; ERP сбрасывает прежний итог чтения черновика (строки и причину), берёт `type_code` как подсказку типа и читает файл заново, затем публикует `erp.import.parsed`. `type_code` = null — прочитать заново с прежней подсказкой. Только для импорта реестра: прежние входы (`legacy:…`) и импорт, ждущий решения Кабинета, заново не читаются. Ключ повтора — id события; повтор события над уже читающимся черновиком ничего не делает. Строк и персональных данных в событии нет.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    import_id: Uuid
    type_code: Annotated[str | None, Field(max_length=64)]
    """
    Код типа, выбранный человеком; null — тип не меняется
    """


class InReplyTo(BaseModel):
    """
    Входящее, на которое отвечает письмо (`documents.in_reply_to`); null — не ответ
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_letter_id: UuidV2
    number: LetterNumberV2


class Kind(StrEnum):
    """
    memo_decided — директор согласовал или отклонил (автору); memo_paid — бухгалтер отметил оплату (автору); letter_sign_requested — проект письма ждёт подписи (подписанту); letter_signer_missing — подписать некому (держателям `signing.manage`); letter_signed — письмо подписал другой сотрудник (автору)
    """

    memo_decided = "memo_decided"
    memo_paid = "memo_paid"
    letter_sign_requested = "letter_sign_requested"
    letter_signer_missing = "letter_signer_missing"
    letter_signed = "letter_signed"


class Kind1(StrEnum):
    """
    memo_decided — директор согласовал или отклонил (автору); memo_paid — бухгалтер отметил оплату (автору); letter_sign_requested — проект письма ждёт подписи (подписанту); letter_signer_missing — подписать некому (держателям `signing.manage`); letter_signed — письмо подписал другой сотрудник (автору); approve_quote — КП ждёт решения (держателям права решения); resolve_letter — входящее письмо ждёт резолюции (адресату); approve_memo — шаг «Директор» служебки, заявления или отчёта пришёл к сотруднику; pay_memo — шаг «Бухгалтер» (оплата); sign_commercial — шаг «Подписать» коммерческого документа (подписанту); visa_commercial — шаг визы финансиста или юриста; rework_document — документ вернули на доработку (автору, только колокольчик); letter_sign_withdrawn — автор отозвал письмо с подписи (бывшему подписанту); approval_reminder — автор напомнил о шаге согласования (текущему согласующему)
    """

    memo_decided = "memo_decided"
    memo_paid = "memo_paid"
    letter_sign_requested = "letter_sign_requested"
    letter_signer_missing = "letter_signer_missing"
    letter_signed = "letter_signed"
    approve_quote = "approve_quote"
    resolve_letter = "resolve_letter"
    approve_memo = "approve_memo"
    pay_memo = "pay_memo"
    sign_commercial = "sign_commercial"
    visa_commercial = "visa_commercial"
    rework_document = "rework_document"
    letter_sign_withdrawn = "letter_sign_withdrawn"
    approval_reminder = "approval_reminder"


class Kind10(StrEnum):
    """
    Что случилось: выдано поручение; напоминание о сроке; срок прошёл; исполнитель просит перенос; автор решил перенос; надо ознакомиться; все поручения письма исполнены
    """

    instruction_assigned = "instruction_assigned"
    instruction_reminder = "instruction_reminder"
    instruction_overdue = "instruction_overdue"
    extension_requested = "extension_requested"
    extension_decided = "extension_decided"
    acquaint_requested = "acquaint_requested"
    letter_executed = "letter_executed"


class Kind12(StrEnum):
    quote = "quote"
    contract = "contract"
    invoice = "invoice"
    act = "act"


class Kind4(StrEnum):
    approval = "approval"
    document = "document"
    letter = "letter"


class Kind5(RootModel[str]):
    root: Annotated[str, Field(max_length=40)]


class Kind6(StrEnum):
    approval = "approval"
    document = "document"
    letter = "letter"


class Kind7(RootModel[str]):
    root: Annotated[str, Field(max_length=40)]


class Kind8(StrEnum):
    platform = "platform"
    cabinet = "cabinet"
    mail = "mail"


class Kind9(StrEnum):
    employee = "employee"
    cabinet = "cabinet"


class Letter(BaseModel):
    """
    Только у исходящего письма (`kind = letter_out`), необязательное (ЛИД-8, ADR-0026, 2026-11-16): кому письмо и на какое входящее отвечает. ERP по нему ведёт «Письма» в кабинете компании-получателя — по ссылке на компанию (`recipient.erp_company_id`) или точному ИНН получателя.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    recipient: Recipient
    in_reply_to: InReplyTo | None
    """
    Входящее, на которое отвечает письмо (`documents.in_reply_to`); null — не ответ
    """
    has_file: bool | None = None
    """
    Есть ли у письма файл для кабинета: текст блоками (EDS строит из него итоговый PDF) или приложенный PDF. false — письмо внесено без текста и без PDF (бумага, курьер, ЭДО с иным файлом): файла не будет, кабинет не предлагает «Скачать». Нет поля — отправитель старее поля, ERP считает «возможно есть» и узнаёт при первой попытке скачать.
    """


class Letter1(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_letter_id: Uuid
    number: LetterNumber
    subject: Annotated[str, Field(max_length=300, min_length=1)]
    received_at: date
    """
    Дата получения письма
    """
    registered_at: AwareDatetime
    sender: Sender
    """
    Отправитель — организация клиента. Письмо, зарегистрированное автоматически по uz.railtech.erp.request.created.v1, берёт имя, ИНН и контакт из payload заявки (company_name, company_inn, contact_name); старое событие без них — имя null, клиент — по links.crm_client_id
    """
    addressee: PersonRef | None = None
    """
    На чьё имя (по умолчанию — директор)
    """
    urgent: bool | None = None


class Letter2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_letter_id: UuidV2
    number: LetterNumberV2
    subject: Annotated[str, Field(max_length=300, min_length=1)]
    received_at: date
    """
    Дата получения письма
    """
    registered_at: AwareDatetime
    sender: Sender
    """
    Отправитель — организация клиента. Письмо, зарегистрированное автоматически по uz.railtech.erp.request.created.v1, берёт имя, ИНН и контакт из payload заявки (company_name, company_inn, contact_name); старое событие без них — имя null, клиент — по links.crm_client_id
    """
    addressee: PersonRefV2 | None = None
    """
    На чьё имя (по умолчанию — директор)
    """
    urgent: bool | None = None


class LetterNumber(RootModel[str]):
    root: Annotated[str, Field(pattern="^ВХ-\\d{3,}/\\d{2}$")]
    """
    Номер входящего ВХ-NNN/ГГ; счётчик — на год по Asia/Tashkent, без пропусков
    """


class LetterNumberV2(RootModel[str]):
    root: Annotated[str, Field(pattern="^[^\\\\s/\\\\-]{1,16}-\\d{3,}/\\d{2}$")]
    """
    Номер входящего <обозначение>-NNN/ГГ (v2, задача «Н»: обозначение задаёт владелец, по умолчанию IN, выданные раньше — ВХ); счётчик — на год по Asia/Tashkent, без пропусков
    """


class LetterRef(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_letter_id: Uuid
    number: LetterNumber
    subject: Annotated[str, Field(max_length=300, min_length=1)]


class LetterRefV2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    eds_letter_id: UuidV2
    number: LetterNumberV2
    subject: Annotated[str, Field(max_length=300, min_length=1)]


class LetterRegisteredV1(BaseModel):
    """
    Тип uz.railtech.eds.letter.registered.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Письмо получило номер ВХ-NNN/ГГ в реестре EDS и ждёт резолюции директора: вручную (POST /api/v1/letters) или автоматически по uz.railtech.erp.request.created.v1 (связь с заявкой — links). Подписчики v1: platform-bff; crm — только письма из очереди «Входящая почта» (`source`, W18A-P2).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: Letter1
    links: ErpLinks
    actor: Actor
    source: Source1 | None = None
    """
    Откуда письмо (W18A-P2, необязательное, с 2026-11-02): письмо общего ящика CRM, зарегистрированное из очереди «Входящая почта», — CRM снимает его с очереди и пишет номер ВХ. Нет поля — регистрация не из очереди.
    """


class LetterRegisteredV2(BaseModel):
    """
    Тип uz.railtech.eds.letter.registered.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Письмо получило номер ВХ-NNN/ГГ в реестре EDS и ждёт резолюции директора: вручную (POST /api/v1/letters) или автоматически по uz.railtech.erp.request.created.v1 (связь с заявкой — links). Подписчики v1: platform-bff; crm — только письма из очереди «Входящая почта» (`source`, W18A-P2).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: Letter2
    links: ErpLinksV2
    actor: ActorV2
    source: Source1 | None = None
    """
    Откуда письмо (W18A-P2, необязательное, с 2026-11-02): письмо общего ящика CRM, зарегистрированное из очереди «Входящая почта», — CRM снимает его с очереди и пишет номер ВХ. Нет поля — регистрация не из очереди.
    """


class LetterRejectedV1(BaseModel):
    """
    Тип uz.railtech.eds.letter.rejected.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Директор отклонил письмо с причиной (обязательна). Что делает ERP: сделка links.erp_deal_id → LOST с причиной reason.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: LetterRef
    links: ErpLinks
    reason: Annotated[str, Field(max_length=4000, min_length=1)]
    actor: Actor


class LetterRejectedV2(BaseModel):
    """
    Тип uz.railtech.eds.letter.rejected.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Директор отклонил письмо с причиной (обязательна). Что делает ERP: сделка links.erp_deal_id → LOST с причиной reason.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: LetterRefV2
    links: ErpLinksV2
    reason: Annotated[str, Field(max_length=4000, min_length=1)]
    actor: ActorV2


class LetterResolvedV1(BaseModel):
    """
    Тип uz.railtech.eds.letter.resolved.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Директор утвердил резолюцию: исполнители (crm_user_id, зона), срок, минимальная маржа, ссылки на заявку и сделку ERP. Что делает ERP (EDS-01): задание расчёта по сделке links.erp_deal_id исполнителям, стадия CALCULATION; links.erp_deal_id = null — пропуск с записью в журнал.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: LetterRef
    links: ErpLinks
    resolution: Resolution
    actor: Actor


class LetterResolvedV2(BaseModel):
    """
    Тип uz.railtech.eds.letter.resolved.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Директор утвердил резолюцию: исполнители (crm_user_id, зона), срок, минимальная маржа, ссылки на заявку и сделку ERP. Что делает ERP (EDS-01): задание расчёта по сделке links.erp_deal_id исполнителям, стадия CALCULATION; links.erp_deal_id = null — пропуск с записью в журнал.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: LetterRefV2
    links: ErpLinksV2
    resolution: Resolution1
    actor: ActorV2


class LetterReturnedV1(BaseModel):
    """
    Тип uz.railtech.eds.letter.returned.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Директор вернул письмо менеджеру с комментарием (обязателен). Подписчики v1: platform-bff (подсказка).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: LetterRef
    links: ErpLinks
    comment: Annotated[str, Field(max_length=4000, min_length=1)]
    actor: Actor


class LetterReturnedV2(BaseModel):
    """
    Тип uz.railtech.eds.letter.returned.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Директор вернул письмо менеджеру с комментарием (обязателен). Подписчики v1: platform-bff (подсказка).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter: LetterRefV2
    links: ErpLinksV2
    comment: Annotated[str, Field(max_length=4000, min_length=1)]
    actor: ActorV2


class MailRequestedV1(BaseModel):
    """
    Тип uz.railtech.eds.mail.requested.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Исходящую почту ансамбля отправляет только почтовый сервис CRM (W18A-P1, B-INB-6): EDS письмо сама не шлёт — она рендерит тему, текст и HTML своим шаблоном и публикует это событие в транзакции изменения; CRM доставляет его через SMTP из карточки «Почта» (журнал доставки, повторы, итог). Текст, HTML и ссылки на вложения лежат в content шифртекстом ключа пары «eds → crm» (одноразовые ссылки входа и приглашений не хранятся открыто ни в outbox, ни в inbox). Вложения — по ссылке на объект хранилища отправителя (подписанная ссылка на чтение с ограниченным сроком, ключи S3 у каждого сервиса свои), не байтами в событии. Повтор с тем же request_key второго письма не даёт. Итог доставки CRM публикует событиями uz.railtech.crm.mail.sent.v1 / mail.failed.v1, только если notify = true.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    request_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ идемпотентности отправителя: одно письмо на ключ. Повторная публикация с тем же ключом (новый id конверта) второго письма не даёт; итог несёт тот же ключ
    """
    purpose: Annotated[str, Field(pattern="^[a-z][a-z0-9_.-]{0,63}$")]
    """
    Назначение письма — код шаблона отправителя (quote_sent, portal_magic_link, setup_password…): видно в журнале доставки и в итоге
    """
    to: Annotated[list[ToItem], Field(max_length=10, min_length=1)]
    """
    Получатели (одно письмо всем адресам)
    """
    reply_to: Annotated[EmailStr | None, Field(max_length=255)] = None
    """
    Адрес для ответа, если не адрес отправителя карточки «Почта»
    """
    subject: Annotated[str, Field(max_length=255, min_length=1)]
    """
    Тема (без секретов: видна в журнале доставки)
    """
    language: Annotated[str | None, Field(pattern="^[a-z]{2}$")] = None
    """
    Язык письма (ru, uz, en) — для журнала
    """
    ref: Ref | None = None
    """
    Объект отправителя, к которому относится письмо (КП, документ, приглашение) — возвращается в итоге
    """
    notify: bool | None = None
    """
    Нужен ли отправителю итог доставки (uz.railtech.crm.mail.sent.v1 / mail.failed.v1); по умолчанию false
    """
    signature: Signature | None = None
    """
    Подпись письма с документом (SIG-1): ERP ставит в письме парные метки вокруг запасной подписи (компания без имени, из бланка): в HTML `<!--rt-signature-->…<!--/rt-signature-->`, в тексте невидимые символы U+2063 U+2060 U+2063 … U+2060 U+2063 U+2060 (без видимого `[[…]]`: старый CRM отправит письмо как есть, клиент увидит только запасную подпись) — и называет только, кто исполнитель; подпись строит CRM из данных сотрудника и в приёме заменяет всю область между метками. Метки без объекта `signature` CRM убирает, запасная подпись остаётся. Нет объекта — письмо подписи не получает.
    """
    attachments: Annotated[list[Attachment] | None, Field(max_length=10)] = None
    """
    Метаданные вложений; ссылки на объекты хранилища — в content (links), в том же порядке
    """
    content: Content
    """
    Тело письма шифртекстом: Fernet с ключом urlsafe_b64(HMAC-SHA256(секрет пары «eds → crm», "rt-mail/v1/content")); открытый текст — JSON {text, html|null, links: [{url, expires_at}]}. Первым шифрует первый секрет пары, CRM пробует каждый действующий
    """


class MarginPct(RootModel[str]):
    root: Annotated[str, Field(pattern="^(100(\\.0{1,2})?|\\d{1,2}(\\.\\d{1,2})?)$")]
    """
    Процент маржи 0–100, до двух знаков после точки, строкой (как деньги): «12.5»
    """


class MarginPctV2(RootModel[str]):
    root: Annotated[str, Field(pattern="^(100(\\.0{1,2})?|\\d{1,2}(\\.\\d{1,2})?)$")]
    """
    Процент маржи 0–100, до двух знаков после точки, строкой (как деньги): «12.5»
    """


class Mode(StrEnum):
    """
    if_absent — разовый перенос (положить, только если у ERP нет); apply — принять как есть, если запись новее принятой
    """

    if_absent = "if_absent"
    apply = "apply"


class Money(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    amount: Amount
    currency: Currency


class MoneyV2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    amount: AmountV2
    currency: CurrencyV2


class NoticeDocumentRef(BaseModel):
    """
    Исходящее письмо EDS в уведомлении (EDS-REPLY-1): черновик без номера или ИСХ; ведёт к карточке документа
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: Uuid
    number: RegistryNumber | None
    """
    `ИСХ-NNN/ГГ` после регистрации; у черновика null
    """
    subject: Annotated[str, Field(max_length=300, min_length=1)]


class NoticeDocumentRefV2(BaseModel):
    """
    Исходящее письмо EDS в уведомлении (EDS-REPLY-1): черновик без номера или ИСХ; ведёт к карточке документа
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    eds_document_id: UuidV2
    number: RegistryNumberV2 | None
    """
    `ИСХ-NNN/ГГ` после регистрации; у черновика null
    """
    subject: Annotated[str, Field(max_length=300, min_length=1)]


class NoticeKey(RootModel[str]):
    root: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]


class NoticeRequestedV1(BaseModel):
    """
    Тип uz.railtech.eds.notice.requested.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Уведомления сотрудникам по поручениям входящих писем (P8b, SPEC-v3 §3.2a п. 2–5): поручение выдано, напоминание о сроке, «Просрочено», запрос переноса и решение по нему, «Ознакомиться», письмо исполнено. EDS сама сотрудникам не пишет: текст (RU) готовит EDS, доставляет CRM — строка колокольчика (`staff_notifications`, лента `crm:<id>` Платформы) и сообщение в Telegram тем, у кого он привязан (как сообщения сотрудникам по событиям ERP). EDS публикует уведомление с данным notice_key один раз (напоминания — по одному на срок); повтор доставки того же события — один эффект (inbox CRM). Подписчики v1: crm (доставка), platform-bff (подсказка). EDS-REPLY-1: те же виды покрывают путь «ответ на входящее» — `instruction_assigned` (делопроизводителю: ответ передан на регистрацию; автору и делопроизводителю: ответ не ушёл адресату, ссылка на `document`), `letter_executed` (исполнителю: поручение закрыто зарегистрированным ответом).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует уведомление с этим ключом один раз; для журнала и разбора
    """
    kind: Kind10
    """
    Что случилось: выдано поручение; напоминание о сроке; срок прошёл; исполнитель просит перенос; автор решил перенос; надо ознакомиться; все поручения письма исполнены
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id получателей
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU), без персональных данных сверх номера и темы письма
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: тема письма, срок, причина
    """
    letter: LetterRef
    document: NoticeDocumentRef | None = None
    """
    Исходящее письмо, к которому ведёт уведомление (ответ на `letter`, EDS-REPLY-1): передан на регистрацию, не отправлен. Нет — уведомление про само входящее
    """
    due: date | None = None
    """
    Срок поручения, если уведомление о нём
    """
    actor: Actor
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class NoticeRequestedV2(BaseModel):
    """
    Тип uz.railtech.eds.notice.requested.v2, источник rt://eds. v2 (задача «Н», 2026-11-13): номер с обозначением из настроек нумерации, иначе как v1. Поле data конверта (envelope.v1.json). Уведомления сотрудникам по поручениям входящих писем (P8b, SPEC-v3 §3.2a п. 2–5): поручение выдано, напоминание о сроке, «Просрочено», запрос переноса и решение по нему, «Ознакомиться», письмо исполнено. EDS сама сотрудникам не пишет: текст (RU) готовит EDS, доставляет CRM — строка колокольчика (`staff_notifications`, лента `crm:<id>` Платформы) и сообщение в Telegram тем, у кого он привязан (как сообщения сотрудникам по событиям ERP). EDS публикует уведомление с данным notice_key один раз (напоминания — по одному на срок); повтор доставки того же события — один эффект (inbox CRM). Подписчики v1: crm (доставка), platform-bff (подсказка). EDS-REPLY-1: те же виды покрывают путь «ответ на входящее» — `instruction_assigned` (делопроизводителю: ответ передан на регистрацию; автору и делопроизводителю: ответ не ушёл адресату, ссылка на `document`), `letter_executed` (исполнителю: поручение закрыто зарегистрированным ответом).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует уведомление с этим ключом один раз; для журнала и разбора
    """
    kind: Kind10
    """
    Что случилось: выдано поручение; напоминание о сроке; срок прошёл; исполнитель просит перенос; автор решил перенос; надо ознакомиться; все поручения письма исполнены
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id получателей
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU), без персональных данных сверх номера и темы письма
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: тема письма, срок, причина
    """
    letter: LetterRefV2
    document: NoticeDocumentRefV2 | None = None
    """
    Исходящее письмо, к которому ведёт уведомление (ответ на `letter`, EDS-REPLY-1): передан на регистрацию, не отправлен. Нет — уведомление про само входящее
    """
    due: date | None = None
    """
    Срок поручения, если уведомление о нём
    """
    actor: ActorV2
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class NumberingSnapshotV1(BaseModel):
    """
    Тип uz.railtech.eds.numbering.snapshot.v1, источник rt://eds. Поле data конверта (envelope.v1.json). SET-01 (DM-NUMBERING-1). Настройку пишет только ERP; этим событием EDS при старте воркера передаёт то, что было задано в ней до переезда записи. Два режима. `if_absent` (по умолчанию) — разовый перенос: EDS при старте воркера публикует виды, заданные человеком; ERP кладёт значение вида, только если у неё значения этого вида нет, и ничего не заменяет; повтор безопасен. `apply` — копия EDS с известным временем записи: в registry строки копии, written_at — самое позднее из этих времён; ERP принимает значения как есть, только если written_at новее уже принятой записи (сохранение в EDS, не дошедшее раньше), и не откатывает более новое. После приёма ERP публикует `erp.numbering.updated`. Выданные номера и счётчики не переносятся.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    registry: Registry
    """
    Настройка по видам номеров реестра EDS: только виды, у которых значение задано человеком (нет вида — значение не задано, действует умолчание кода EDS)
    """
    mode: Mode | None = "if_absent"
    """
    if_absent — разовый перенос (положить, только если у ERP нет); apply — принять как есть, если запись новее принятой
    """
    written_at: AwareDatetime | None = None
    """
    Время записи копии EDS (режим apply); снимок не новее уже принятой записи ERP игнорирует. Нет — время события
    """


class NumberingSnapshotV1KindSetting(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    label: Annotated[str | None, Field(pattern="^[A-Z0-9]{1,16}$")] = None
    """
    Обозначение вида: только латиница и цифры, до 16 знаков; код номер по обозначению не разбирает
    """
    template: Annotated[str | None, Field(max_length=64, min_length=1)] = None
    """
    Шаблон номера: {label}, {year}|{yy}, один {seq:N}, разделители - / . ; задаётся только у вида import
    """


class Object(BaseModel):
    """
    Объект задания: маршрут, документ или письмо
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind4
    id: UuidV2


class Object1(BaseModel):
    """
    Объект задания: маршрут, документ или письмо
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind6
    id: UuidV2


class Object2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind12
    object_id: int
    """
    Идентификатор сущности в ERP
    """
    number: Annotated[str, Field(max_length=64, min_length=1)]
    version: int | None = None
    """
    object.version из запроса erp.signing.requested: у договора, счёта и акта — номер редакции, у КП — её версия
    """


class Object3(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind12
    object_id: int
    """
    Идентификатор сущности в ERP
    """
    number: Annotated[str, Field(max_length=64, min_length=1)]
    version: int | None = None


class OutgoingNumber(RootModel[str]):
    root: Annotated[str, Field(pattern="^ИСХ-\\d{3,}/\\d{2}$")]
    """
    Исходящий номер ИСХ-NNN/ГГ: при одобрении КП и при отправке письма
    """


class OutgoingNumberV2(RootModel[str]):
    root: Annotated[str, Field(pattern="^[^\\\\s/\\\\-]{1,16}-\\d{3,}/\\d{2}$")]
    """
    Исходящий номер <обозначение>-NNN/ГГ (v2: по умолчанию OUT, выданные раньше — ИСХ): при одобрении КП и при отправке письма
    """


class Part(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    position: Annotated[int, Field(ge=1)]
    number: Annotated[str, Field(max_length=80, min_length=1)]
    file: File
    """
    Исходный файл — первая версия файла, которым владеет импорт
    """


class PersonRef(BaseModel):
    """
    Сотрудник: crm_user_id (идентичность — CRM) и имя из проекции EDS на момент события
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    full_name: Annotated[str, Field(max_length=255, min_length=1)]


class PersonRefV2(BaseModel):
    """
    Сотрудник: crm_user_id (идентичность — CRM) и имя из проекции EDS на момент события
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    full_name: Annotated[str, Field(max_length=255, min_length=1)]


class Reason(StrEnum):
    """
    done — решено или исполнено; cancelled — отозвано, возвращено, заменено версией; reassigned — задание передано другому
    """

    done = "done"
    cancelled = "cancelled"
    reassigned = "reassigned"


class Recipient(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    name: Annotated[str | None, Field(max_length=255)]
    inn: Annotated[str | None, Field(pattern="^\\d{9,14}$")]
    """
    ИНН получателя; без ссылки на компанию и ИНН письмо в кабинет не попадает (сделка владельца не определяет)
    """
    email: Annotated[str | None, Field(max_length=254)]
    erp_company_id: Annotated[int | None, Field(ge=1)] = None
    """
    Компания ERP — адресат письма, выбранная сотрудником. Необязательное, с 2026-12-26: ERP показывает письмо в кабинете этой компании; нет значения — по точному ИНН; нет и его — ни в чьём.
    """


class Ref(BaseModel):
    """
    Объект отправителя, к которому относится письмо (КП, документ, приглашение) — возвращается в итоге
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Annotated[str, Field(pattern="^[a-z][a-z0-9_.-]{0,31}$")]
    id: Annotated[str, Field(max_length=64, min_length=1)]


class Registry(BaseModel):
    """
    Настройка по видам номеров реестра EDS: только виды, у которых значение задано человеком (нет вида — значение не задано, действует умолчание кода EDS)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    letter_in: NumberingSnapshotV1KindSetting | None = None
    outgoing: NumberingSnapshotV1KindSetting | None = None
    memo: NumberingSnapshotV1KindSetting | None = None
    application: NumberingSnapshotV1KindSetting | None = None
    report: NumberingSnapshotV1KindSetting | None = None
    import_: Annotated[NumberingSnapshotV1KindSetting | None, Field(alias="import")] = (
        None
    )


class RegistryNumber(RootModel[str]):
    root: Annotated[
        str,
        Field(
            pattern="^(ВХ-\\d{3,}/\\d{2}|ИСХ-\\d{3,}/\\d{2}|(СЗ|ЗЯ|ОТ)-\\d{4}/\\d{3,})$"
        ),
    ]
    """
    Номер документа реестра EDS: ВХ-NNN/ГГ, ИСХ-NNN/ГГ, СЗ-ГГГГ/NNN, ЗЯ-ГГГГ/NNN, ОТ-ГГГГ/NNN
    """


class RegistryNumberV2(RootModel[str]):
    root: Annotated[
        str, Field(pattern="^[^\\\\s/\\\\-]{1,16}-(\\d{3,}/\\d{2}|\\d{4}/\\d{3,})$")
    ]
    """
    Номер документа реестра EDS (v2): <обозначение>-NNN/ГГ (входящее, исходящее) или <обозначение>-ГГГГ/NNN (служебная записка, заявление, отчёт); обозначения задаёт владелец
    """


class Resolution(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    text: Annotated[str, Field(max_length=4000, min_length=1)]
    assignees: Annotated[list[Assignee], Field(min_length=1)]
    """
    Исполнители расчёта с зоной ответственности
    """
    due: date
    """
    Срок расчёта
    """
    min_margin_pct: MarginPct | None
    """
    «Маржа не ниже, %»; null — ограничения нет. Порог для чек-листа одобрения КП
    """
    decided_by: PersonRef
    decided_at: AwareDatetime


class Resolution1(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    text: Annotated[str, Field(max_length=4000, min_length=1)]
    assignees: Annotated[list[AssigneeV2], Field(min_length=1)]
    """
    Исполнители расчёта с зоной ответственности
    """
    due: date
    """
    Срок расчёта
    """
    min_margin_pct: MarginPctV2 | None
    """
    «Маржа не ниже, %»; null — ограничения нет. Порог для чек-листа одобрения КП
    """
    decided_by: PersonRefV2
    decided_at: AwareDatetime


class RouteStatus(StrEnum):
    """
    Состояние маршрута после решения: open — есть следующий шаг; иначе маршрут закрыт
    """

    open = "open"
    approved = "approved"
    returned = "returned"
    rejected = "rejected"


class RouteStatusV2(StrEnum):
    """
    Состояние маршрута после решения: open — есть следующий шаг; иначе маршрут закрыт
    """

    open = "open"
    approved = "approved"
    returned = "returned"
    rejected = "rejected"


class SendChannel(StrEnum):
    """
    Канал отправки КП клиенту, выбранный директором при одобрении (SPEC-v3 §7.3)
    """

    telegram = "telegram"
    cabinet = "cabinet"
    email = "email"


class SendChannelV2(StrEnum):
    """
    Канал отправки КП клиенту, выбранный директором при одобрении (SPEC-v3 §7.3)
    """

    telegram = "telegram"
    cabinet = "cabinet"
    email = "email"


class Sender(BaseModel):
    """
    Отправитель — организация клиента. Письмо, зарегистрированное автоматически по uz.railtech.erp.request.created.v1, берёт имя, ИНН и контакт из payload заявки (company_name, company_inn, contact_name); старое событие без них — имя null, клиент — по links.crm_client_id
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    name: Annotated[str | None, Field(max_length=255)]
    inn: Annotated[str | None, Field(pattern="^\\d{9,14}$")] = None
    contact: Annotated[str | None, Field(max_length=255)] = None
    """
    Контактное лицо отправителя (для письма по заявке — из payload.contact_name события erp.request.created). Необязательное, с 2026-10-26 (C1-G-7)
    """


class Signature(BaseModel):
    """
    Подпись письма с документом (SIG-1): ERP ставит в письме парные метки вокруг запасной подписи (компания без имени, из бланка): в HTML `<!--rt-signature-->…<!--/rt-signature-->`, в тексте невидимые символы U+2063 U+2060 U+2063 … U+2060 U+2063 U+2060 (без видимого `[[…]]`: старый CRM отправит письмо как есть, клиент увидит только запасную подпись) — и называет только, кто исполнитель; подпись строит CRM из данных сотрудника и в приёме заменяет всю область между метками. Метки без объекта `signature` CRM убирает, запасная подпись остаётся. Нет объекта — письмо подписи не получает.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Literal["document"]
    """
    Вид письма: письмо с документом (КП, счёт, договор, акт)
    """
    executor_id: int | None = None
    """
    Исполнитель заявки — идентификатор сотрудника в CRM (`CrmUserMapping.crm_user_id` в ERP); null — исполнителя нет, письмо подписывает компания без имени
    """


class Signer(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int | None = None
    full_name: str | None = None
    position: str | None = None


class SigningAuthorityExpiringV1(BaseModel):
    """
    Тип uz.railtech.eds.signing_authority.expiring.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Напоминание (SIGN-2, ADR-0024 п. 1): до окончания срока полномочия подписи (доверенность, приказ со сроком) осталось не больше 14 дней — держателям права `signing.manage` (раздел `eds.signing.manage` каталога ролей). Текст (RU) готовит EDS, доставляет CRM тем же путём, что `notice.requested`: строка колокольчика (`staff_notifications`) и сообщение в Telegram, где он привязан. Одно напоминание на полномочие и дату окончания (перенос срока разрешает новое); повтор доставки того же события — один эффект (inbox CRM). Подписчики v1: crm (доставка).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    notice_key: Annotated[str, Field(pattern="^[A-Za-z0-9._:/-]{1,128}$")]
    """
    Ключ отправителя: EDS публикует напоминание с этим ключом один раз (полномочие и дата окончания)
    """
    recipients: Annotated[list[int], Field(max_length=50, min_length=1)]
    """
    crm_user_id держателей права `signing.manage`
    """
    title: Annotated[str, Field(max_length=200, min_length=1)]
    """
    Заголовок уведомления (RU): чья доверенность и когда заканчивается
    """
    subtitle: Annotated[str | None, Field(max_length=200)] = None
    """
    Вторая строка: что сделать
    """
    authority: Authority
    actor: Actor
    is_test: bool | None = None
    """
    ТЕСТ-2: уведомление о записи тестовой компании — CRM доставляет его сотрудникам только с включённым «Показывать тестовые»; поля нет — запись рабочая
    """


class SigningDecidedV1(BaseModel):
    """
    Тип uz.railtech.eds.signing.decided.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Решение уполномоченного лица или сервиса полномочий EDS по запросу на подписание коммерческого документа (КП, договор, счёт, акт; SIGN-4, ADR-0024). При decision=signed несёт снимок полномочия, код проверки и URL валидации; при decision=rejected — комментарий с причиной отказа. Подписчики v1: erp (выпуск документа, снятие водяного знака «ПРОЕКТ», печать отметки и QR), platform-bff.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    object: Object2
    decision: Decision1
    signer: Signer | None = None
    authority_id: UUID | None = None
    basis: Basis2 | None = None
    basis_text: str | None = None
    """
    Формулировка основания подписи для печати на документе
    """
    verification_code: Annotated[str | None, Field(pattern="^[A-Z0-9]{10}$")] = None
    """
    Случайный 10-значный код проверки подлинности
    """
    verification_url: AnyUrl | None = None
    signed_at: AwareDatetime | None = None
    comment: str | None = None
    """
    Комментарий или причина отказа при decision=rejected
    """
    actor: Actor


class SigningVisasChangedV1(BaseModel):
    """
    Тип uz.railtech.eds.signing.visas_changed.v1, источник rt://eds. Поле data конверта (envelope.v1.json). Визы маршрута подписи (ADR-0025: «Виза бухгалтера», «Виза юриста» по праву EDS) — состояние ПОСЛЕ изменения: маршрут открыт (все визы pending), виза поставлена (approved), виза возвращена с замечанием (returned) или некому визировать (no_holder: в компании нет активного держателя права). Одно событие — полный список виз документа, не приращение. object.version — версия редакции из запроса erp.signing.requested; changed_at — момент изменения: ERP не применяет событие старее уже применённого. ERP хранит проекцию у запроса подписи и не отправляет договор клиенту, пока all_approved не станет true для текущей редакции (Х-1). Подписчик: erp.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    object: Object3
    visas: list[Visa]
    """
    Все визы маршрута документа по порядку шагов. Пустой список — для вида документа виз нет.
    """
    all_approved: bool
    """
    Все визы поставлены (true и для пустого списка)
    """
    changed_at: AwareDatetime
    actor: Actor


class Source(BaseModel):
    """
    Откуда пришёл импорт: окно Платформы, Кабинет или почта
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind8
    ref: Annotated[str | None, Field(max_length=128)] = None
    """
    Ключ источника внутри вида (например, идентификатор письма); по нему ищется повтор файла; `legacy:price` и `legacy:request` — прежние входы Платформы (ИМП-1г-2)
    """


class Source1(BaseModel):
    """
    Откуда письмо (W18A-P2, необязательное, с 2026-11-02): письмо общего ящика CRM, зарегистрированное из очереди «Входящая почта», — CRM снимает его с очереди и пишет номер ВХ. Нет поля — регистрация не из очереди.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    crm_inbound_mail_id: Annotated[int, Field(ge=1)]
    """
    id письма в CRM (`inbound_mail.id`)
    """


class Status(StrEnum):
    pending = "pending"
    approved = "approved"
    returned = "returned"
    no_holder = "no_holder"


class Step(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    index: Annotated[int, Field(ge=1)]
    """
    Номер шага маршрута с 1
    """
    assignee: StepAssignee


class StepAssignee(BaseModel):
    """
    Кто решает на шаге: конкретный сотрудник (crm_user_id) или любой с правом EDS (permission); ровно одно из двух не null
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int | None
    permission: EdsPermission | None


class StepAssigneeV2(BaseModel):
    """
    Кто решает на шаге: конкретный сотрудник (crm_user_id) или любой с правом EDS (permission); ровно одно из двух не null
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int | None
    permission: EdsPermissionV2 | None


class StepV2(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    index: Annotated[int, Field(ge=1)]
    """
    Номер шага маршрута с 1
    """
    assignee: StepAssigneeV2


class Template(StrEnum):
    quote = "quote"
    signing = "signing"


class ToItem(RootModel[EmailStr]):
    root: Annotated[EmailStr, Field(max_length=255)]


class Type(StrEnum):
    system = "system"
    staff = "staff"


class Uuid(RootModel[UUID]):
    root: UUID


class UuidV2(RootModel[UUID]):
    root: UUID


class Visa(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    permission: EdsPermission
    """
    Право EDS, по которому визирует любой держатель
    """
    label: Annotated[str, Field(max_length=120, min_length=1)]
    """
    Подпись шага, например «Виза бухгалтера»
    """
    role: Annotated[str, Field(max_length=80, min_length=1)]
    """
    Роль словами для причины отказа, например «Бухгалтер»
    """
    status: Status


class Zone(StrEnum):
    """
    Зона ответственности исполнителя резолюции (SPEC-v3 §7.3): goods — товары, склад, цены поставщиков (раздел erp.calc.goods, снабженец); services — услуги, ТЗ, бригада (erp.calc.services, гл. инженер); payment_terms — условия оплаты (бухгалтер)
    """

    goods = "goods"
    services = "services"
    payment_terms = "payment_terms"


class ZoneV2(StrEnum):
    """
    Зона ответственности исполнителя резолюции (SPEC-v3 §7.3): goods — товары, склад, цены поставщиков (раздел erp.calc.goods, снабженец); services — услуги, ТЗ, бригада (erp.calc.services, гл. инженер); payment_terms — условия оплаты (бухгалтер)
    """

    goods = "goods"
    services = "services"
    payment_terms = "payment_terms"
