# Сгенерировано scripts/gen_python.py из packages/contracts/events/ — не править руками (make contracts).

from __future__ import annotations

from datetime import date
from enum import StrEnum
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


class ActAcceptedV1(BaseModel):
    """
    Тип uz.railtech.erp.act.accepted.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события act.accepted из events.schema.json без version, event, occurred_at. Что делает CRM: лента.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: ActEvent


class ActCancelledV1(BaseModel):
    """
    Тип uz.railtech.erp.act.cancelled.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Что делает CRM: лента. EDS: строка реестра «Все документы» становится «Отменён». Публикуется только для акта, о котором шина уже знает: был act.issued (отправка клиенту) или act.returned (записан возврат).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: ActEvent


class ActEvent(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_act_id: int
    number: str
    reason: str | None = None
    erp_document_id: int | None = None


class ActIssuedV1(BaseModel):
    """
    Тип uz.railtech.erp.act.issued.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события act.issued из events.schema.json без version, event, occurred_at. Что делает CRM: бот CRM: «акт ждёт подтверждения».
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: ActEvent
    telegram_muted_user_ids: list[int] | None = None
    """
    Telegram-аккаунты контактов, отключивших эту группу уведомлений в кабинете: бот CRM им не пишет (FX-9). Нет поля — ограничений нет.
    """


class ActReturnedV1(BaseModel):
    """
    Тип uz.railtech.erp.act.returned.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события act.returned из events.schema.json без version, event, occurred_at. Что делает CRM: лента; уведомление ответственному.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: ActEvent


class Action(StrEnum):
    created = "created"
    updated = "updated"


class Actor(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    type: Type
    name: str | None = None


class Amount(RootModel[str]):
    root: Annotated[str, Field(pattern="^-?\\d+\\.\\d{2}$")]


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
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    crm_contact_id: int | None
    """
    Контакт CRM по сопоставлению ERP; null — сопоставления нет
    """
    name: Annotated[str, Field(max_length=255)]
    """
    Имя контакта для подписи сообщения
    """


class By(StrEnum):
    """
    Кто подписал. `both` — подписан скан (оба участника); `company` — подпись компании. `client` ERP больше не публикует (согласие клиента в кабинете — `contract.status_changed`, DECISIONS 2026-11-22); значение оставлено для совместимости и старых событий.
    """

    client = "client"
    company = "company"
    both = "both"


class CabinetMessagePostedV1(BaseModel):
    """
    Тип uz.railtech.erp.cabinet.message_posted.v1, источник rt://erp (CHAT-1, ADR-0023). Поле data конверта (envelope.v1.json). Контакт компании-контрагента отправил сообщение в чат кабинета (POST /messages портала): ERP пишет строку ленты кабинета и это событие одной транзакцией. Подписчик — CRM: сообщение ложится в беседу канала cabinet клиента (одна беседа на компанию) и в очередь «Сообщения» Платформы; бот-ИИ на него не отвечает. Текст на шине — по ADR-0023; стирание ПД клиента чистит и проекцию ERP (crm.lead.erased.v1, cabinet_erp_company_id). Компания без сопоставления с клиентом CRM тоже публикует событие (crm_client_id: null) — сообщение не теряется. Повтор с тем же client_message_id в пределах компании — тот же эффект (идемпотентность приёмника).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания-контрагент в ERP (компания сессии кабинета)
    """
    crm_client_id: int | None
    """
    Клиент CRM по сопоставлению ERP; null — сопоставления ещё нет (CRM ищет клиента по erp_company_id)
    """
    actor: ClientActor
    payload: Payload


class CalcZone(StrEnum):
    """
    Зона визы расчёта: goods — товары и склад (снабженец), services — услуги (гл. инженер); ADR-0012 п. 6
    """

    goods = "goods"
    services = "services"


class Channel(StrEnum):
    telegram = "telegram"
    cabinet = "cabinet"
    email = "email"


class Channel1(StrEnum):
    """
    Как сторона сообщила решение
    """

    phone = "phone"
    email = "email"
    messenger = "messenger"
    in_person = "in_person"
    paper = "paper"


class Channel2(StrEnum):
    telegram = "telegram"
    email = "email"


class ClientActor(BaseModel):
    """
    Действие клиента в Cabinet (Actor с type=client)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    type: Literal["client"]
    name: str | None = None


class Company(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    name: Annotated[str, Field(max_length=255, min_length=1)]
    inn: Annotated[str | None, Field(max_length=32)]
    """
    ИНН РУз; null — нет
    """
    registration_number: Annotated[str | None, Field(max_length=64)]
    """
    Рег. номер страны регистрации (нерезидент); null — нет
    """
    country: Annotated[str | None, Field(pattern="^[A-Z]{2}$")]
    """
    ISO 3166-1 alpha-2; null — не указана
    """
    legal_address: Annotated[str | None, Field(max_length=1000)]
    updated_at: AwareDatetime
    """
    Когда ERP изменила реквизиты — порядок снимков
    """
    do_not_work: DoNotWork | None = None
    """
    Отметка «Не работать» (план Х-8): факты, а не флаг. null — отметки нет или она снята. Поле необязательное: снимок без него отметку не меняет (старый издатель). Срок CRM сверяет сам — отметка действует, пока until пуст или не раньше сегодняшнего дня.
    """
    is_test: bool | None = None
    """
    Тестовая компания (ТЕСТ-1): CRM, EDS и Платформа не показывают её в рабочих списках, счётчиках и отчётах; поле необязательное — снимок без него отметку не меняет (старый издатель).
    """


class CompanyClientRoleRemovedV1(BaseModel):
    """
    Тип uz.railtech.erp.company.client_role_removed.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Сотрудник бэк-офиса нажал «Не клиент»: компания заведена клиентом по ошибке, ERP сняла сопоставление с клиентом CRM crm_client_id. CRM снимает со своего клиента erp_company_id и убирает клиента из рабочих списков (is_active = false), пишет это в журнал аудита; клиент, чья привязка к этой компании уже снята или перенесена, не меняется — повтор безопасен. Только идентификаторы.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: Annotated[int, Field(ge=1)]
    """
    Компания в ERP, с которой снята роль клиента
    """
    crm_client_id: Annotated[int, Field(ge=1)]
    """
    Клиент CRM, чьё сопоставление с компанией ERP снято
    """
    actor: Actor


class CompanyUpdatedV1(BaseModel):
    """
    Тип uz.railtech.erp.company.updated.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP — владелец названия, ИНН и реквизитов компании-контрагента (ADR-0028 п. 6, СУЩ-2.7): при их изменении ERP публикует снимок целиком, CRM держит проекцию у клиента со ссылкой erp_company_id (название, ИНН, страна, рег. номер). Своя компания ERP не публикуется. Каждое событие — полный снимок: более старый (по company.updated_at) проекцию не перезаписывает. Подписчики: CRM; EDS (только is_test, ТЕСТ-1).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: Annotated[int, Field(ge=1)]
    """
    Компания-контрагент в ERP
    """
    actor: Actor | None = None
    company: Company


class ContactNewDeviceNoticeRequested(BaseModel):
    """
    Кому сообщить о входе с нового устройства и какой раздел кабинета назвать
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    """
    Контакт в ERP
    """
    crm_contact_id: int
    """
    Контакт в CRM (CrmContactMapping): его привязанный Telegram получит сообщение
    """
    language: Language1 | None = None
    """
    Язык контакта в ERP
    """
    place: Place
    """
    Раздел кабинета получателя, где завершить вход. Администратор: «Компания» → «Журнал безопасности» (company) или «Профиль» → «Безопасность» (profile). Основной контакт без прав администратора: «Компания» или «Профиль» → «Входы с новых устройств» (company_sign_ins, profile_sign_ins)
    """


class ContactNewDeviceNoticeRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.contact.new_device_notice_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP в Telegram не пишет (бот принадлежит CRM): о входе в кабинет с нового устройства бот CRM присылает администраторам и основному контакту компании короткое сообщение на язык контакта на его привязанный Telegram. Раздел, где завершить сеанс, ERP выбирает по модулям кабинета компании получателя (payload.place): сообщение не называет раздел, который получатель открыть не может. Публикуется только контакту с привязанным Telegram и сопоставлением с CRM; имени вошедшего, устройства и IP в событии нет. Итог доставки не возвращается.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания контакта в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM; CRM сверяет, что контакт принадлежит этому клиенту
    """
    actor: Actor
    payload: ContactNewDeviceNoticeRequested


class ContactSecurityNoticeRequested(BaseModel):
    """
    Кому и о чём прислать уведомление безопасности (FX-4)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    """
    Контакт в ERP
    """
    crm_contact_id: int
    """
    Контакт в CRM (CrmContactMapping): его привязанный Telegram получит сообщение
    """
    language: Language1 | None = None
    """
    Язык контакта в ERP
    """
    kind: Kind2
    """
    Подан запрос на смену реквизитов, смена подтверждена сотрудником или отклонена
    """


class ContactSecurityNoticeRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.contact.security_notice_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP в Telegram не пишет (бот принадлежит CRM): событие безопасности компании (смена банковских реквизитов, FX-4) уходит администраторам и основному контакту по всем их каналам, и бот CRM присылает короткое сообщение на язык контакта на его привязанный Telegram. Группу security контакт отключить не может. Публикуется только контакту с привязанным Telegram и сопоставлением с CRM; реквизитов и причин в событии нет. Итог доставки не возвращается.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания контакта в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM; CRM сверяет, что контакт принадлежит этому клиенту
    """
    actor: Actor
    payload: ContactSecurityNoticeRequested


class ContactTelegramTestRequested(BaseModel):
    """
    Кому прислать проверочное сообщение (NOTIFY-1)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    """
    Контакт в ERP
    """
    crm_contact_id: int
    """
    Контакт в CRM (CrmContactMapping): его привязанный Telegram получит сообщение
    """
    language: Language4 | None = None
    """
    Язык контакта в ERP; на нём бот пишет сообщение
    """


class ContactTelegramTestRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.contact.telegram_test_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Контакт в кабинете (Профиль → «Уведомления») нажал «Отправить проверочное сообщение»: ERP в Telegram не пишет (бот принадлежит CRM) — публикует запрос, бот CRM присылает контакту короткое сообщение на его языке на привязанный Telegram. ERP прореживает запросы (не чаще раза в минуту на контакт) и публикует только контакту с привязанным Telegram и сопоставлением с CRM (NOTIFY-1, ADR-0023 п. 3). Итог доставки не возвращается; секретов и персональных данных нет.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания контакта в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM; CRM сверяет, что контакт принадлежит этому клиенту
    """
    actor: Actor
    payload: ContactTelegramTestRequested


class ContactTelegramUnlinkRequested(BaseModel):
    """
    Чей Telegram отвязать (NOTIFY-1, ADR-0023 п. 3)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    """
    Контакт в ERP
    """
    crm_contact_id: int
    """
    Контакт в CRM (CrmContactMapping): чей Telegram отвязать
    """


class ContactTelegramUnlinkRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.contact.telegram_unlink_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Контакт в кабинете (Профиль → «Уведомления») отключил Telegram. Привязка Telegram принадлежит CRM (ADR-0015, один владелец у поля; ADR-0023 п. 3), поэтому ERP поле не меняет, а просит: CRM отвязывает Telegram от контакта и клиента и публикует uz.railtech.crm.contact.updated.v1 без telegram_user_id — по нему ERP обновляет проекцию, и вход в Mini App закрывается. Повтор и запрос для уже отвязанного контакта — без действий. Секретов и персональных данных в событии нет.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания контакта в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM; CRM сверяет, что контакт принадлежит этому клиенту
    """
    actor: Actor
    payload: ContactTelegramUnlinkRequested


class Contacts(BaseModel):
    """
    MAIL-SIG-1: контакты своей компании из её карточки — для подписи и колонтитула письма. Добавлено в v1 необязательным; нет поля — контакты не заданы (подпись без них). Пустая строка — не задано.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    phone: Annotated[str | None, Field(max_length=50)] = None
    email: Annotated[str | None, Field(max_length=255)] = None
    website: Annotated[str | None, Field(max_length=255)] = None
    country: Annotated[str | None, Field(max_length=255)] = None
    """
    Название страны регистрации (по умолчанию — русское)
    """
    country_uz: Annotated[str | None, Field(max_length=255)] = None
    country_en: Annotated[str | None, Field(max_length=255)] = None
    logo_version: Annotated[str | None, Field(max_length=32)] = None
    """
    Отпечаток логотипа карточки компании (его отдаёт публичный `GET /operator/logo` портала); пусто — логотипа нет. По нему CRM рисует шапку письма (documents-standard §8): картинка по адресу кабинета, байты в CRM не хранятся.
    """


class Content(BaseModel):
    """
    Тело письма шифртекстом: Fernet с ключом urlsafe_b64(HMAC-SHA256(секрет пары «erp → crm», "rt-mail/v1/content")); открытый текст — JSON {text, html|null, links: [{url, expires_at}]}. Первым шифрует первый секрет пары, CRM пробует каждый действующий
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    alg: Literal["fernet-pair-v1"]
    ciphertext: Annotated[str, Field(max_length=4194304, min_length=1)]


class ContentType(StrEnum):
    image_png = "image/png"
    image_jpeg = "image/jpeg"
    image_webp = "image/webp"


class Context(BaseModel):
    """
    Метка документа, со страницы которого написали («Написать менеджеру»); нет — общее сообщение
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind3
    erp_id: int
    number: Annotated[str, Field(max_length=64)]


class ContractSigned(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contract_id: int
    number: str | None = None
    by: By
    """
    Кто подписал. `both` — подписан скан (оба участника); `company` — подпись компании. `client` ERP больше не публикует (согласие клиента в кабинете — `contract.status_changed`, DECISIONS 2026-11-22); значение оставлено для совместимости и старых событий.
    """


class ContractSignedV1(BaseModel):
    """
    Тип uz.railtech.erp.contract.signed.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события contract.signed из events.schema.json без version, event, occurred_at. Что делает CRM: лента.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: ContractSigned


class ContractStatusChanged(BaseModel):
    """
    Договор сменил статус по SPEC-v3 §2.4 (D2-5). Договор подписывают вне платформы (у оператора ЭДО): в ERP фиксируются статусы и скан. `project` — проект (флаг `sent_to_client` — ушёл ли клиенту на согласование редакции), `client_agreed` — согласован клиентом, `issued_at_operator` — выставлен у оператора, `signed` — подписан (прикреплён скан), `rejected` — отклонён клиентом, `cancelled` — отменён. Событие порождает каждый переход и создание проекта договора.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contract_id: int
    number: str
    status: Status
    sent_to_client: bool
    amount: Amount | None = None
    currency: Currency | None = None
    reason: str | None = None
    """
    Причина отклонения клиентом (для `rejected`)
    """


class ContractStatusChangedV1(BaseModel):
    """
    Тип uz.railtech.erp.contract.status_changed.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Новый тип D2-5 (SPEC-v3 §2.4): договор подписывают вне платформы, ERP фиксирует статусы «Проект», «Согласован клиентом», «Выставлен у оператора», «Подписан (скан)», «Отклонён». Что делает EDS: проекция документа проекта в реестре «Все документы». CRM тип не доставляется (`NOT_FOR_CRM`).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: ContractStatusChanged


class Currency(RootModel[str]):
    root: Annotated[str, Field(pattern="^[A-Z]{3}$")]


class DealLostV1(BaseModel):
    """
    Тип uz.railtech.erp.deal.lost.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события deal.lost из events.schema.json без version, event, occurred_at. Что делает CRM: зеркало сделки CRM → lost; стадия лида не меняется (CRM ADR-0022).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: DealOutcome


class DealOutcome(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    amount: Amount
    currency: Currency
    lost_reason: str | None = None


class DealRef(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_deal_id: int
    number: str
    title: str
    stage: DealStage
    amount: Amount | None
    """
    Сумма последней версии КП, отправленной клиенту; null — КП клиенту ещё не отправлялось (черновики и КП на согласовании не учитываются)
    """
    currency: Currency


class DealStage(StrEnum):
    request = "request"
    quoting = "quoting"
    quote_sent = "quote_sent"
    accepted = "accepted"
    contract = "contract"
    invoiced = "invoiced"
    paid = "paid"
    fulfilment = "fulfilment"
    closing = "closing"
    won = "won"
    lost = "lost"


class DealStageChanged(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    from_: Annotated[DealStage, Field(alias="from")]
    to: DealStage
    reason: str | None = None


class DealStageChangedV1(BaseModel):
    """
    Тип uz.railtech.erp.deal.stage_changed.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события deal.stage_changed из events.schema.json без version, event, occurred_at. Что делает CRM: лента; external_stage в CRM.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: DealStageChanged


class DealWonV1(BaseModel):
    """
    Тип uz.railtech.erp.deal.won.v1, источник rt://erp. Публикуется один раз, когда проект выполнен: каждый живой акт принят клиентом в Кабинете или подписан сканом и все выставленные счета оплачены (решение владельца 2026-11-22); прежде уходило при подписании договора. Поле data конверта (envelope.v1.json); прежнее тело события deal.won из events.schema.json без version, event, occurred_at. Что делает CRM: зеркало сделки CRM → won; стадия лида не меняется (CRM ADR-0022).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: DealOutcome


class DeliveryEtaChangedV1(BaseModel):
    """
    Тип uz.railtech.erp.delivery.eta_changed.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события delivery.eta_changed из events.schema.json без version, event, occurred_at. Что делает CRM: бот CRM по политике «сообщать о сдвигах».
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: DeliveryEvent
    telegram_muted_user_ids: list[int] | None = None
    """
    Telegram-аккаунты контактов, отключивших эту группу уведомлений в кабинете: бот CRM им не пишет (FX-9). Нет поля — ограничений нет.
    """


class DeliveryEvent(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    line_summary: str
    """
    Краткое описание строк, к которым относится событие
    """
    line_nos: list[LineNo] | None = None
    status: Status1
    eta: date | None = None
    previous_eta: date | None = None
    tracking: str | None = None


class DeliveryLineAcceptedV1(BaseModel):
    """
    Тип uz.railtech.erp.delivery.line_accepted.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события delivery.line_accepted из events.schema.json без version, event, occurred_at. Что делает CRM: лента (FIX-37); actor.type=client.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: ClientActor
    payload: DeliveryLineDecision


class DeliveryLineDecision(BaseModel):
    """
    Решение клиента по строке поставки в Cabinet (FIX-22): принял или оспорил с замечанием
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    line_no: Annotated[int, Field(ge=1)]
    title: str
    status: Status2
    remark: Annotated[str | None, Field(max_length=2000)] = None
    """
    Замечание клиента; обязательно при disputed
    """
    decided_at: AwareDatetime
    resolution: Resolution | None = None
    """
    Только при status=accepted: строка принята не клиентом, а как итог претензии, которую закрыл сотрудник (КЛИЕНТ-ЗА-2); actor при этом остаётся client без имени, отличие — это поле
    """


class DeliveryLineDisputedV1(BaseModel):
    """
    Тип uz.railtech.erp.delivery.line_disputed.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события delivery.line_disputed из events.schema.json без version, event, occurred_at. Что делает CRM: лента; уведомление ответственному (FIX-37); actor.type=client, замечание обязательно.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: ClientActor
    payload: DeliveryLineDecision


class DeliveryStatusChangedV1(BaseModel):
    """
    Тип uz.railtech.erp.delivery.status_changed.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события delivery.status_changed из events.schema.json без version, event, occurred_at. Что делает CRM: бот CRM по политике «сообщать о сдвигах».
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: DeliveryEvent
    telegram_muted_user_ids: list[int] | None = None
    """
    Telegram-аккаунты контактов, отключивших эту группу уведомлений в кабинете: бот CRM им не пишет (FX-9). Нет поля — ограничений нет.
    """


class DoNotWork(BaseModel):
    """
    Отметка «Не работать» (план Х-8): факты, а не флаг. null — отметки нет или она снята. Поле необязательное: снимок без него отметку не меняет (старый издатель). Срок CRM сверяет сам — отметка действует, пока until пуст или не раньше сегодняшнего дня.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    reason: Annotated[str, Field(max_length=1000, min_length=1)]
    """
    Причина — текст для коллег
    """
    set_by: Annotated[str | None, Field(max_length=255)]
    """
    Кто поставил отметку (имя сотрудника ERP); null — сотрудник удалён
    """
    set_at: AwareDatetime
    """
    Когда поставлена
    """
    until: date | None
    """
    До какой даты действует; null — без срока
    """


class DocumentCreated(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_document_id: int
    kind: Kind
    number: str
    title: str | None = None


class DocumentCreatedV1(BaseModel):
    """
    Тип uz.railtech.erp.document.created.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события document.created из events.schema.json без version, event, occurred_at. Что делает CRM: индекс документов клиента в CRM (без файла).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef | None = None
    actor: Actor
    payload: DocumentCreated


class DocumentKind(StrEnum):
    """
    Вид документа по ссылке
    """

    quote = "quote"
    contract = "contract"
    invoice = "invoice"
    act = "act"


class DocumentLinkTelegramRequested(BaseModel):
    """
    Что прислать контакту в его привязанный Telegram по личной ссылке документа (ДК-4, ADR-0030): код входа по ссылке (`kind=code`) или саму ссылку (`kind=link`). ERP шлёт событие только контакту с привязанным Telegram и сопоставлением с CRM; иначе — только письмо. Код и ссылка — секреты: в outbox и inbox лежит маска `***`, значение — в кэше и в теле доставки inline-обработчика
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    """
    Контакт-получатель в ERP
    """
    crm_contact_id: int
    """
    Контакт в CRM (CrmContactMapping): его привязанный Telegram получит сообщение
    """
    language: Language1 | None = None
    """
    Язык контакта в ERP
    """
    kind: Kind1
    """
    `code` — шесть цифр входа по ссылке (в сообщении нет данных документа); `link` — личная ссылка получателя на документ, одной короткой строкой с кнопкой
    """
    document_kind: DocumentKind
    """
    Вид документа по ссылке
    """
    number: str | None = None
    """
    Номер документа — только для `kind=link`
    """
    seller_name: str | None = None
    """
    Название компании-продавца — только для `kind=link`
    """
    code: Annotated[str | None, Field(pattern="^[0-9]{4,12}$")] = None
    """
    Только `kind=code`. Одноразовый код — секрет: не хранить и не логировать в CRM
    """
    expires_at: AwareDatetime | None = None
    """
    Только `kind=code`: когда код перестаёт действовать
    """
    url: str | None = None
    """
    Только `kind=link`. Личная ссылка получателя (`/d/<токен>`) — секрет: токен знает только получатель
    """
    link_id: int | None = None
    """
    Только `kind=link`: запись ссылки в ERP (не секрет). Не доставили — CRM возвращает это число в `crm.document_link.delivery_failed`
    """


class DocumentLinkTelegramRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.document_link.telegram_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP в Telegram не пишет (бот принадлежит CRM): код входа по личной ссылке документа и сама ссылка (КП, договор, счёт, акт; ДК-4) уходят не только письмом, но и в бот, если у получателя привязан Telegram. Бот CRM пишет на привязанный Telegram контакта (`telegram_identity_id`) одно короткое сообщение на его языке: для `kind=code` — только код и срок, без данных документа; для `kind=link` — вид, номер, продавец и кнопка со ссылкой. payload.code и payload.url — секреты: подписчик не пишет их в ленту, журнал, inbox-лог и логи. Публикуется только контакту с привязанным Telegram и сопоставлением с CRM; успех не возвращается, отказ по ссылке (`kind=link`) — событием `crm.document_link.delivery_failed.v1`.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания контакта в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM; CRM сверяет, что контакт принадлежит этому клиенту
    """
    actor: Actor
    payload: DocumentLinkTelegramRequested


class EditedEnum(StrEnum):
    name = "name"
    email = "email"
    phone = "phone"
    position = "position"


class En(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    company_name: Annotated[str | None, Field(max_length=255)] = None
    legal_address: Annotated[str | None, Field(max_length=2000)] = None
    signatory_position: Annotated[str | None, Field(max_length=255)] = None
    footer_text: Annotated[str | None, Field(max_length=2000)] = None


class FontFamily(StrEnum):
    sans = "sans"
    serif = "serif"


class ImportAppliedV1(BaseModel):
    """
    Тип uz.railtech.erp.import.applied.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ADR-0034 §4 п. 3, §6: человек утвердил принятое, ERP записала карточки, цены и строки с началом `import` и сообщает, что создано и обновлено. EDS записывает ссылки в реестр импорта (по ним архив и боковое окно показывают «Создано»), ставит подтверждённый тип и состояние «Завершён». Ключ повтора — `import_id` и запись (`kind`, `id`): повтор события и повтор применения вторых ссылок не дают. Список `records` усечён (не больше 200 записей каждого вида), полные числа — в `totals`. Содержимого файла и персональных данных в событии нет, `label` — название записи для показа (название товара, артикул).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    import_id: UUID
    part_id: UUID | None
    """
    Часть импорта (письмо и вложения, ИМП-4); null — импорт целиком
    """
    author_ref: int | None
    """
    CRM-идентификатор автора импорта. Из окна проверки — автор черновика (прайс может применить и снабжение, итог всё равно попадает в реестр автора); из прежних кнопок «Загрузить прайс» и «Разобрать заявку» — сотрудник, применивший импорт (сопоставление ERP-пользователя с CRM). EDS применяет итог только к открытому импорту сотрудника с этим автором; null или чужой автор — итог отклоняется
    """
    type_code: Annotated[str | None, Field(max_length=64)]
    """
    Подтверждённый тип документа (`price_list`, `request`); применение и есть подтверждение. null — тип не определён
    """
    records: Annotated[list[Record], Field(max_length=600)]
    """
    Созданные и обновлённые записи; не больше 200 каждого вида (остальное — только в `totals`)
    """
    totals: Annotated[list[Total], Field(max_length=3)]
    """
    Сколько записей каждого вида затронуто всего, включая не вошедшие в `records`
    """


class ImportAppliedV1kind(StrEnum):
    """
    `catalog_item` — карточка каталога, `supplier_price` — цена поставщика, `request_line` — строка расчёта по заявке. Перечень расширяют только новой версией
    """

    catalog_item = "catalog_item"
    supplier_price = "supplier_price"
    request_line = "request_line"


class ImportCancelledV1(BaseModel):
    """
    Тип uz.railtech.erp.import.cancelled.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ADR-0034 §2 (состояния, отмена): человек отменил импорт в окне проверки, ERP удалила неиспользованные цены и черновики карточек этого импорта. EDS ставит импорту состояние «Отменён», снимает ссылки «Создано» только на удалённые записи (`removed_records`; записи, которые импорт лишь обновил, остаются в ERP и ссылки на них остаются) и пишет в журнал, кто и когда отменил созданное. Применяется только к открытому или завершённому импорту сотрудника с автором `author_ref`; повтор события ничего не меняет. Содержимого файла и персональных данных в событии нет.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    import_id: UUID
    part_id: UUID | None
    """
    Часть импорта (письмо и вложения, ИМП-4); null — импорт целиком
    """
    author_ref: int | None
    """
    CRM-идентификатор автора импорта (автор черновика): отменить чужой черновик вправе и снабжение, итог всё равно попадает в реестр автора. EDS применяет отмену только к импорту сотрудника с этим автором; null или чужой автор — отмена отклоняется
    """
    cancelled_by: int | None
    """
    CRM-идентификатор того, кто отменил созданное (может отличаться от автора импорта: отменить чужой черновик вправе снабжение); null — у пользователя ERP нет сопоставления с CRM
    """
    cancelled_at: AwareDatetime
    """
    Когда ERP удалила созданное
    """
    removed_records: list[RemovedRecord]
    """
    Удалённые записи ERP: вид и идентификатор (тот же, что в `erp.import.applied.records`). EDS снимает ссылки «Создано» только на них; число записей сверх списка ссылок, показанных одной строкой «ещё N», уменьшает эту строку. Список не усечён
    """


class ImportParsedV1(BaseModel):
    """
    Тип uz.railtech.erp.import.parsed.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ADR-0034 §4 п. 2: ERP прочитала файл импорта (событие eds.import.registered), создала черновик разбора и сообщает итог: состояние, предложенный тип, число строк и предложений. EDS обновляет состояние импорта и проекцию типа (`type_confirmed` остаётся false: тип подтверждает человек). Строк, текста и персональных данных в событии нет. Ключ повтора — `import_id` и `part_id`; повтор даёт то же состояние. Если ИИ недоступен или расходы исчерпаны, импорт читается кодом: `proposals_count` = 0, причина — в `reason`. Не прочитан (`unreadable`) — файл пустой, закрыт паролем или не поддерживается; `reason` — стабильный код, текст по нему строит интерфейс.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    import_id: UUID
    part_id: UUID | None
    """
    Часть импорта (письмо и вложения, ИМП-4); null — импорт целиком
    """
    author_ref: int | None = None
    """
    Только для импорта прежнего входа (`legacy:…`, ИМП-1б-2): CRM-идентификатор сотрудника, чей запрос читал файл. EDS принимает итог такого импорта только от его автора; для остальных импортов не задаётся
    """
    state: State
    """
    `awaiting_review` — «Ждёт проверки»; `unreadable` — «Не прочитан» (с причиной)
    """
    proposed_type_code: Annotated[str | None, Field(max_length=64)]
    """
    Код типа документа, предложенный разбором; null — не определён. Предложение, не подтверждение. Вместе с `reason = type_unknown` реестр снимает неподтверждённый тип (подсказку точки входа)
    """
    rows_count: Annotated[int, Field(ge=0)]
    proposals_count: Annotated[int, Field(ge=0)]
    """
    Сколько строк и значений предложила модель (не прочитал код: таблицу читает код); 0, если импорт прочитан кодом
    """
    reason: Annotated[str | None, Field(max_length=64)]
    """
    Код причины: для `unreadable` — `file_empty`, `file_unsupported`, `file_too_large`, `file_unavailable`, `read_failed`; для прежнего входа — код отказа ERP строчными (`name_column_not_found`, `ai_extract_failed`, `ai_extract_empty`, …); для `awaiting_review` — `ai_unavailable`, `ai_budget_exhausted`, `ai_policy_strict_scan` (импорт прочитан кодом, предложений нет, строки есть) либо null; `awaiting_review` с `type_unknown` — подсказку точки входа чтение не подтвердило: строк нет, тип человек выбирает в окне проверки; в остальном импорт без строк не ждёт проверки, а «Не прочитан» (`unreadable`) с той же причиной либо `type_unknown` (тип не определён: человек выбирает его одним нажатием, событие `eds.import.reread_requested`) или `no_rows` (строк не найдено)
    """


class InviteRequested(BaseModel):
    """
    Приглашение контакта в Cabinet через бот CRM (D1-9). Рабочей ссылки и токенов нет: контакт входит в Mini App по своему Telegram-аккаунту (initData), поэтому событие не секретно.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    channel: Literal["telegram"]
    erp_contact_id: int
    crm_contact_id: int
    language: Language | None = None
    """
    Язык контакта в ERP; бот CRM берёт язык лида, если он известен
    """


class InviteRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.invite.requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP в Telegram не пишет (бот принадлежит CRM): сотрудник или передача из CRM пригласили контакта в канал telegram — ERP публикует событие, бот CRM присылает контакту сообщение с кнопкой «Открыть кабинет» (Mini App; вход по Telegram-аккаунту контакта, секретов в событии нет). Что делает CRM: доставка ботом; итог (отправлено или причина отказа словами) виден менеджеру в карточке клиента. ERP публикует событие только контакту с crm_contact_id и привязанным telegram_user_id (D1-9).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    actor: Actor
    payload: InviteRequested


class InviteSent(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    channels: Annotated[list[Channel2], Field(min_length=1)]
    erp_contact_id: int | None = None
    crm_contact_id: int | None = None


class InviteSentV1(BaseModel):
    """
    Тип uz.railtech.erp.invite.sent.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события invite.sent из events.schema.json без version, event, occurred_at. Что делает CRM: лента.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef | None = None
    actor: Actor
    payload: InviteSent


class InvoiceCancelledV1(BaseModel):
    """
    Тип uz.railtech.erp.invoice.cancelled.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Что делает CRM: лента. EDS: строка реестра «Все документы» становится «Отменён». Публикуется только для выставленного счёта (черновик никому не объявлялся).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: InvoiceEvent


class InvoiceEvent(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_invoice_id: int
    number: str
    amount: Amount
    currency: Currency
    due_date: date
    link: AnyUrl | None = None
    """
    Ссылка на счёт в Cabinet
    """
    erp_document_id: int | None = None


class InvoiceIssuedV1(BaseModel):
    """
    Тип uz.railtech.erp.invoice.issued.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события invoice.issued из events.schema.json без version, event, occurred_at. Что делает CRM: бот CRM: «счёт выставлен».
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: InvoiceEvent
    telegram_muted_user_ids: list[int] | None = None
    """
    Telegram-аккаунты контактов, отключивших эту группу уведомлений в кабинете: бот CRM им не пишет (FX-9). Нет поля — ограничений нет.
    """


class InvoiceOverdueV1(BaseModel):
    """
    Тип uz.railtech.erp.invoice.overdue.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события invoice.overdue из events.schema.json без version, event, occurred_at. Что делает CRM: напоминание шлёт ERP письмом; бот CRM дублирует по политике.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: InvoiceEvent


class InvoicePaidV1(BaseModel):
    """
    Тип uz.railtech.erp.invoice.paid.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события invoice.paid из events.schema.json без version, event, occurred_at. Что делает CRM: лента; бот по политике.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: InvoiceEvent
    telegram_muted_user_ids: list[int] | None = None
    """
    Telegram-аккаунты контактов, отключивших эту группу уведомлений в кабинете: бот CRM им не пишет (FX-9). Нет поля — ограничений нет.
    """


class Kind(StrEnum):
    quote = "quote"
    contract = "contract"
    invoice = "invoice"
    act = "act"
    waybill = "waybill"
    receipt = "receipt"
    other = "other"


class Kind1(StrEnum):
    """
    `code` — шесть цифр входа по ссылке (в сообщении нет данных документа); `link` — личная ссылка получателя на документ, одной короткой строкой с кнопкой
    """

    code = "code"
    link = "link"


class Kind2(StrEnum):
    """
    Подан запрос на смену реквизитов, смена подтверждена сотрудником или отклонена
    """

    bank_requisites_change_requested = "bank_requisites_change_requested"
    bank_requisites_changed = "bank_requisites_changed"
    bank_requisites_change_rejected = "bank_requisites_change_rejected"


class Kind3(StrEnum):
    deal = "deal"
    quote = "quote"
    invoice = "invoice"
    act = "act"


class Kind4(StrEnum):
    catalog_item = "catalog_item"
    supplier_price = "supplier_price"
    request_line = "request_line"


class Kind5(StrEnum):
    """
    Вид коммерческого документа
    """

    quote = "quote"
    contract = "contract"
    invoice = "invoice"
    act = "act"


class Language(StrEnum):
    """
    Язык контакта в ERP; бот CRM берёт язык лида, если он известен
    """

    ru = "ru"
    uz = "uz"
    en = "en"


class Language1(StrEnum):
    """
    Язык контакта в ERP
    """

    ru = "ru"
    uz = "uz"
    en = "en"


class Language4(StrEnum):
    """
    Язык контакта в ERP; на нём бот пишет сообщение
    """

    ru = "ru"
    uz = "uz"
    en = "en"


class Language5(StrEnum):
    """
    Язык документов компании в ERP
    """

    ru = "ru"
    uz = "uz"
    en = "en"


class Language6(StrEnum):
    ru = "ru"
    uz = "uz"
    en = "en"


class Letterhead(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    company_name: Annotated[str, Field(max_length=255)]
    """
    Полное юридическое наименование (пусто — не задано): для реквизитов и колонтитула письма, не для названия продукта
    """
    brand_name: Annotated[str | None, Field(max_length=255)] = None
    """
    Название продукта — короткое название компании из её карточки (`Company.name`), без «ООО»: заголовок вкладки, экран входа, буквы логотипа, приветствия бота, шапка кабинета. Добавлено в v1 необязательным; нет поля — подписчик берёт company_name
    """
    inn: Annotated[str, Field(max_length=20)]
    legal_address: Annotated[str, Field(max_length=2000)]
    bank_details: Annotated[str, Field(max_length=2000)]
    signatory_name: Annotated[str, Field(max_length=255)]
    """
    ФИО подписанта — подписант писем по умолчанию (директор)
    """
    signatory_position: Annotated[str, Field(max_length=255)]
    footer_text: Annotated[str, Field(max_length=2000)]
    accent_color: Annotated[str, Field(pattern="^(#[0-9a-fA-F]{6})?$")]
    """
    Акцентный цвет #rrggbb; пусто — цвет бланка по умолчанию
    """
    font_family: FontFamily
    logo: Logo | None
    """
    Логотип документов байтами; null — логотипа нет или он не подходит (logo_omitted)
    """
    logo_omitted: LogoOmitted | None = None
    """
    Почему логотипа нет при загруженном файле: hidden — «Показывать логотип» выключено, unsupported — SVG/GIF или файл не читается, too_large — больше 512 КиБ после уменьшения
    """
    translations: Translations | None = None
    """
    TPL-3 (план 2.7): бланк на узбекском и английском — только заполненные поля; нет поля или языка — берётся основной (русский) текст. Добавлено в v1 необязательным
    """
    contacts: Contacts | None = None
    """
    MAIL-SIG-1: контакты своей компании из её карточки — для подписи и колонтитула письма. Добавлено в v1 необязательным; нет поля — контакты не заданы (подпись без них). Пустая строка — не задано.
    """


class LetterheadUpdatedV1(BaseModel):
    """
    Тип uz.railtech.erp.letterhead.updated.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP — владелец реквизитов своей компании (ADR-0015 п. 5, ADR-0020 п. 5): админ сохранил «Компания и бланки» (реквизиты или логотип документов) — ERP публикует снимок бланка целиком, EDS держит проекцию для писем на бланке (P4 волны 18a). Только своя компания ERP (core.tenant.own_company_id). Логотип — байтами (PNG, JPEG или WebP, не больше 512 КиБ, как Logo в rt-docs): ERP уменьшает картинку до размера бланка; SVG, GIF и слишком большой файл — logo = null и logo_omitted с причиной. Каждое событие — полный снимок: более старое (по time конверта) проекцию не перезаписывает. Подписчики: EDS (бланк писем) и CRM (проекция для подписи и колонтитула исходящих писем; MAIL-SIG-1). Контакты компании (`contacts`) — единственный источник названия, телефона, почты, сайта и страны для подписи письма, текстов бота и приветствий: копий в настройках CRM нет (поля названия, телефона, сайта и адреса из настроек CRM удалены).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Своя компания в ERP
    """
    actor: Actor | None = None
    letterhead: Letterhead


class LineNo(RootModel[int]):
    root: Annotated[int, Field(ge=1)]


class Link(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: Annotated[int, Field(ge=1)]
    """
    Связь «человек — организация» в ERP
    """
    erp_company_id: Annotated[int, Field(ge=1)]
    crm_contact_id: Annotated[int | None, Field(ge=1)]
    """
    Контакт CRM, сопоставленный со связью (`CrmContactMapping`); null — сопоставления нет
    """
    name: Annotated[str | None, Field(max_length=255)] = None
    """
    Имя в этой связи (PTY-16, срез 3): у человека с несколькими связями значения связей различаются; поля нет — издатель старее изменения
    """
    email: Annotated[str | None, Field(max_length=254)] = None
    """
    E-mail этой связи; null — нет
    """
    phone: Annotated[str | None, Field(max_length=50)] = None
    """
    Телефон этой связи, как введён; null — нет
    """
    position: Annotated[str | None, Field(max_length=255)]
    """
    Должность в этой организации, текстом (справочник должностей — для сотрудников, не для людей контрагента)
    """
    edited: list[EditedEnum] | None = None
    """
    Поля этой связи, которые человек изменил той правкой, что породила снимок: только их CRM переносит поверх своих непустых значений (пустое значение — стёрто намеренно). Нет поля — правки человеком не было
    """
    archived: bool
    """
    Связь в архиве (контакт удалён в CRM): запись остаётся как след
    """


class Logo(BaseModel):
    """
    Логотип документов байтами; null — логотипа нет или он не подходит (logo_omitted)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    content_type: ContentType
    data_base64: Annotated[
        str,
        Field(
            json_schema_extra={"contentEncoding": "base64"},
            max_length=700000,
            min_length=4,
        ),
    ]
    sha256: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    size: Annotated[int, Field(ge=1, le=524288)]


class LogoOmitted(StrEnum):
    """
    Почему логотипа нет при загруженном файле: hidden — «Показывать логотип» выключено, unsupported — SVG/GIF или файл не читается, too_large — больше 512 КиБ после уменьшения
    """

    hidden = "hidden"
    unsupported = "unsupported"
    too_large = "too_large"


class MailRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.mail.requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Исходящую почту ансамбля отправляет только почтовый сервис CRM (W18A-P1, B-INB-6): ERP письмо сама не шлёт — она рендерит тему, текст и HTML своим шаблоном и публикует это событие в транзакции изменения; CRM доставляет его через SMTP из карточки «Почта» (журнал доставки, повторы, итог). Текст, HTML и ссылки на вложения лежат в content шифртекстом ключа пары «erp → crm» (одноразовые ссылки входа и приглашений не хранятся открыто ни в outbox, ни в inbox). Вложения — по ссылке на объект хранилища отправителя (подписанная ссылка на чтение с ограниченным сроком, ключи S3 у каждого сервиса свои), не байтами в событии. Повтор с тем же request_key второго письма не даёт. Итог доставки CRM публикует событиями uz.railtech.crm.mail.sent.v1 / mail.failed.v1, только если notify = true.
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
    Тело письма шифртекстом: Fernet с ключом urlsafe_b64(HMAC-SHA256(секрет пары «erp → crm», "rt-mail/v1/content")); открытый текст — JSON {text, html|null, links: [{url, expires_at}]}. Первым шифрует первый секрет пары, CRM пробует каждый действующий
    """


class NumberingUpdatedV1(BaseModel):
    """
    Тип uz.railtech.erp.numbering.updated.v1, источник rt://erp. Поле data конверта (envelope.v1.json). SET-01 (единая модель данных, DM-NUMBERING-1): ERP — единственное место записи настройки нумерации (обозначения и шаблоны номеров); EDS держит копию в `number_labels` (кэш для чтения: выдача номера работает при недоступной ERP). Событие несёт снимок настройки видов реестра EDS, заданных человеком, и публикуется в той же транзакции, что и сохранение настройки (PATCH схемы нумерации) или приём переноса из EDS (`eds.numbering.snapshot`). EDS применяет только присланные виды и не затирает остальные: пустой `registry` ничего не меняет, поэтому первая публикация ERP не заменяет обозначения, настроенные в EDS до переноса. Более старое событие копию не перезаписывает: сравнивается `written_at` (время записи настройки: сохранение в ERP или принятый снимок `apply` EDS), а если его нет — time конверта; так запоздавшее подтверждение прежней записи не откатывает более новую. Выданные номера событие не меняет. Счётчиков номеров в событии нет.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    registry: Registry
    """
    Настройка по видам номеров реестра EDS: только виды, у которых значение задано человеком (нет вида — значение не задано, действует умолчание кода EDS)
    """
    written_at: AwareDatetime | None = None
    """
    Время записи, которой установлена нынешняя настройка (`registry_updated_at` ERP: сохранение в ERP или принятый снимок `eds.numbering.snapshot` в режиме apply); нет — такой записи ещё не было, EDS сравнивает time конверта
    """


class NumberingUpdatedV1KindSetting(BaseModel):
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
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind5
    """
    Вид коммерческого документа
    """
    object_id: int
    """
    Идентификатор сущности в ERP
    """
    number: Annotated[str, Field(max_length=64, min_length=1)]
    """
    Регистрационный или системный номер документа (КП-*, ДОГ-*, СЧ-*, АКТ-*)
    """
    version: int | None = None
    """
    Редакция документа: у договора, счёта и акта — номер редакции, у КП — её версия; null — редакция не передана
    """
    amount_tiyins: Annotated[int, Field(ge=0)]
    """
    Сумма документа в минимальных единицах валюты (тийины/центы) для проверки лимита
    """
    currency: Currency
    title: Annotated[str, Field(max_length=300, min_length=1)]
    """
    Краткое наименование / тема документа
    """
    deal_id: int | None = None
    """
    Сделка, к которой относится документ
    """
    erp_company_id: int | None = None
    """
    Компания-эмитент в ERP
    """


class Object1(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind5
    """
    Вид коммерческого документа
    """
    object_id: int
    """
    Идентификатор сущности в ERP
    """
    number: Annotated[str, Field(max_length=64, min_length=1)]
    """
    Номер документа
    """
    version: int
    """
    Редакция отозванного запроса — та же, что в его signing.requested
    """


class PartnerClientRejectedV1(BaseModel):
    """
    Тип uz.railtech.erp.partner.client_rejected.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP не приняла ответ CRM uz.railtech.crm.partner.client_resolved.v1 со status = linked: клиент CRM crm_client_id в ERP уже сопоставлен другой компании (other_erp_company_id), либо эта компания уже сопоставлена другому клиенту CRM, а ERP ничего не перепривязывает; либо сотрудник бэк-офиса отклонил непроверенное сопоставление, созданное передачей клиента по совпадению ИНН. CRM снимает со своего клиента erp_company_id, записывает это в журнал аудита и уведомляет ответственного; сотрудник исправляет ИНН или рег. номер и приглашает партнёра ещё раз. Только идентификаторы.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания партнёра в ERP
    """
    crm_client_id: int
    """
    Клиент CRM, которого ERP не приняла
    """
    reason: Reason
    """
    Почему: клиент CRM уже сопоставлен в ERP другой компании (client_mapped_to_other_company) либо эта компания уже сопоставлена другому клиенту CRM (company_mapped_to_other_client); либо сотрудник бэк-офиса решил, что найденный по ИНН клиент CRM — другая компания (rejected_by_staff)
    """
    other_erp_company_id: int | None = None
    """
    Компания ERP, с которой клиент CRM уже сопоставлен (только при client_mapped_to_other_company)
    """
    actor: Actor


class PartnerClientRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.partner.client_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Сотрудник пригласил партнёра (изготовителя, поставщика) в кабинет, а компания ещё не сопоставлена клиенту CRM (PART-CRM, решение владельца 2026-11-04: «партнёр = клиент + «Мои товары»»). CRM — источник правды по клиентам и контактам: находит клиента по ИНН (иностранную компанию — по паре «страна + регистрационный номер») или по erp_company_id, иначе создаёт; находит контакты по e-mail, иначе создаёт; ставит сопоставление и отвечает событием uz.railtech.crm.partner.client_resolved.v1. Публикуется в транзакции первого приглашения и повторно при каждом следующем, пока сопоставления нет (CRM дедуплицирует по id события и по erp_company_id). Тот же запрос уходит и тогда, когда сотрудник внёс заявку из импорта на компанию без клиента CRM и по ней ещё ничего не запрошено (IMP-2E): заявка ждёт ответа и после него публикуется как request.created с источником erp. Кроме названия и реквизитов компании, а также имени, e-mail, телефона и языка контактов с e-mail, данных нет; секретов и ссылок входа нет.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания партнёра в ERP
    """
    company: PartnerClientRequestedV1PartnerCompany
    contacts: Annotated[
        list[PartnerClientRequestedV1PartnerContact], Field(max_length=50, min_length=1)
    ]
    """
    Активные контакты компании с адресом e-mail (по нему CRM ищет совпадение); приглашённый контакт — среди них
    """
    actor: Actor
    invited_by_crm_user_id: int | None = None
    """
    Сотрудник, пригласивший партнёра, — его идентификатор в CRM, если у него есть сопоставление. Если он активный сотрудник CRM, он становится ответственным менеджером нового клиента; иначе ответственного назначает CRM по своим правилам
    """
    reason: Reason1 | None = None
    """
    Повод запроса. `partner_invite` (по умолчанию, поле не передано) — сотрудник пригласил партнёра в кабинет; `request` — сотрудник внёс заявку из импорта на компанию без клиента CRM (IMP-2E): компания не партнёр, CRM не называет её партнёром ни в примечании клиента, ни в журнале, ни в уведомлениях менеджерам. Правила поиска и исходы те же
    """


class PartnerClientRequestedV1PartnerCompany(BaseModel):
    """
    Реквизиты компании партнёра. Резидент — inn; иностранная компания — registration_number и country (номера разных стран пересекаются, поэтому только парой)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    name: Annotated[str, Field(max_length=255, min_length=1)]
    inn: Annotated[str | None, Field(max_length=32)]
    """
    ИНН; null — компания иностранная или ИНН не указан
    """
    registration_number: Annotated[str | None, Field(max_length=64)]
    """
    Регистрационный номер в стране регистрации (нерезидент)
    """
    country: Annotated[str | None, Field(pattern="^[A-Z]{2}$")]
    """
    Страна регистрации, ISO 3166-1 alpha-2
    """
    address: Annotated[str | None, Field(max_length=1000)]
    website: Annotated[str | None, Field(max_length=255)]
    language: Language5
    """
    Язык документов компании в ERP
    """


class PartnerClientRequestedV1PartnerContact(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_contact_id: int
    full_name: Annotated[str, Field(max_length=255, min_length=1)]
    email: Annotated[EmailStr, Field(max_length=255)]
    phone: Annotated[str | None, Field(max_length=50)]
    language: Language6


class Payload(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_message_id: int
    """
    Строка ленты кабинета в ERP
    """
    client_message_id: Annotated[str, Field(pattern="^[A-Za-z0-9_-]{8,64}$")]
    """
    Ключ повтора, выданный Cabinet; уникален в пределах компании
    """
    author: Author
    company_name: Annotated[str, Field(max_length=255)]
    """
    Название компании — подпись беседы, если клиента в CRM ещё нет
    """
    text: Annotated[str, Field(max_length=4000, min_length=1)]
    context: Context | None = None
    """
    Метка документа, со страницы которого написали («Написать менеджеру»); нет — общее сообщение
    """
    posted_at: AwareDatetime
    """
    Время записи строки ленты в ERP
    """


class Person(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    name: Annotated[str, Field(max_length=255, min_length=1)]
    email: Annotated[str | None, Field(max_length=254)]
    """
    Нижний регистр; первый ключ тождества; null — нет
    """
    phone: Annotated[str | None, Field(max_length=50)]
    """
    Как введён; null — нет
    """
    phone_e164: Annotated[str | None, Field(pattern="^\\+[1-9][0-9]{7,14}$")]
    """
    Второй ключ тождества; null — телефона нет или он не приводится к E.164
    """
    language: Language6
    updated_at: AwareDatetime
    """
    Когда ERP изменила человека или его связи — порядок снимков
    """


class PersonUpsertedV1(BaseModel):
    """
    Тип uz.railtech.erp.person.upserted.v1, источник rt://erp. Поле data конверта (envelope.v1.json). PTY-16 (единая модель данных, срез 1 «расширить», решение владельца 2026-12-13): «человек» — отдельная запись ERP (ключ: e-mail в нижнем регистре, затем телефон E.164) от связи с организацией; одна запись на человека, связей с организациями — сколько угодно, в том числе ни одной. Событие — полный снимок человека и всех его связей (`parties.Contact`); публикуется в той же транзакции, что создание или правка человека либо его связи (новая организация, должность, архив, перенос на другого человека). Более старый снимок новый не перезаписывает: порядок — `person.updated_at`. Telegram в событие не входит: привязка принадлежит CRM (ADR-0023 п. 2). Подписчики — CRM (срез 2) и EDS (OBL-1: проекция имени и связей для реестра полномочий подписи, без e-mail и телефона): у контакта CRM хранится только ссылка на человека; снимки существующих людей выдаёт `manage.py publish_person_snapshots`, повторный снимок с тем же `updated_at` подписчик отбрасывает. Удаления человека нет: человек без связей остаётся записью.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_person_id: Annotated[int, Field(ge=1)]
    """
    Человек в ERP
    """
    actor: Actor | None = None
    person: Person
    links: list[Link]
    """
    Связи с организациями (строки `parties.Contact`); пусто — человек без организации
    """


class Place(StrEnum):
    """
    Раздел кабинета получателя, где завершить вход. Администратор: «Компания» → «Журнал безопасности» (company) или «Профиль» → «Безопасность» (profile). Основной контакт без прав администратора: «Компания» или «Профиль» → «Входы с новых устройств» (company_sign_ins, profile_sign_ins)
    """

    company = "company"
    profile = "profile"
    company_sign_ins = "company_sign_ins"
    profile_sign_ins = "profile_sign_ins"


class Process(StrEnum):
    """
    Процесс заявки (ERP-07): v3 — заявка Платформы (резолюция, визы, одобрение КП в EDS); legacy — заявка, начатая до Платформы. Необязательное; нет — legacy
    """

    legacy = "legacy"
    v3 = "v3"


class QuoteAcceptanceCodeRequested(BaseModel):
    """
    Клиент запросил код акцепта в Cabinet, контакт в Telegram: код доставляет бот CRM (Q-FIX22-1). ERP шлёт событие только контакту с crm_contact_id и telegram; иначе код уходит письмом ERP
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_quote_id: int
    version: Annotated[int, Field(ge=1)]
    erp_contact_id: int
    crm_contact_id: int
    code: Annotated[str, Field(pattern="^[0-9]{4,12}$")]
    """
    Одноразовый код — секрет: не хранить и не логировать в CRM
    """
    expires_at: AwareDatetime


class QuoteAcceptanceCodeRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.quote.acceptance_code_requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события quote.acceptance_code_requested из events.schema.json без version, event, occurred_at. Что делает CRM: бот CRM присылает код контакту в Telegram (Q-FIX22-1). payload.code — секрет: подписчик не пишет его в ленту, журнал, inbox-лог и логи.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: QuoteAcceptanceCodeRequested


class QuoteAcceptedV1(BaseModel):
    """
    Тип uz.railtech.erp.quote.accepted.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события quote.accepted из events.schema.json без version, event, occurred_at. Что делает CRM: лента; уведомление ответственному.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: QuoteOutcome


class QuoteOutcome(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_quote_id: int
    version: Annotated[int, Field(ge=1)]
    number: Annotated[str | None, Field(max_length=64, min_length=1)] = None
    """
    Номер КП (QT-ГГГГ-NNN), как его видит сотрудник; нет — КП без номера (старые события): CRM пишет id
    """
    reason: str | None = None
    erp_contact_id: int | None = None
    """
    Контакт клиента, который принял или отклонил КП (Q-FIX22-6); нет — действие не из Cabinet
    """
    crm_contact_id: int | None = None
    """
    Тот же контакт в CRM, если сопоставлен
    """
    recorded_by_staff: RecordedByStaff | None = None


class QuoteReadyForApproval(BaseModel):
    """
    Снимок КП для маршрута одобрения в EDS (EDS-03): суммы, маржа, визы, порог маржи резолюции
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_quote_id: int
    number: Annotated[str, Field(max_length=64, min_length=1)]
    """
    КП-ГГГГ/NNN
    """
    version: Annotated[int, Field(ge=1)]
    """
    Версия КП ERP (`Quote.version`, сквозная в заявке): повторная отправка после возврата или отзыва — версия +1; EDS открывает маршрут версии, решение по прежней версии ERP не применяет
    """
    client_name: Annotated[str | None, Field(max_length=255)] = None
    total: Amount
    """
    Сумма КП с НДС
    """
    currency: Currency
    cost: Amount | None = None
    """
    Себестоимость (видит только директор)
    """
    margin_amount: Amount | None = None
    margin_pct: Annotated[str, Field(pattern="^-?\\d{1,3}(\\.\\d{1,2})?$")]
    """
    Маржа сделки после всех расходов, % строкой (РАСЧ-3 (3)); может быть отрицательной
    """
    margin_basis: Literal["deal"] | None = None
    """
    База `margin_pct`/`cost`/`margin_amount`: `deal` — сделка после всех расходов (РАСЧ-3 (3)). Поля нет у снимков, выпущенных до РАСЧ-3 (3): там маржа и себестоимость — только по строкам КП; потребитель читает отсутствие как «строки»
    """
    min_margin_pct: Annotated[
        str | None, Field(pattern="^(100(\\.0{1,2})?|\\d{1,2}(\\.\\d{1,2})?)$")
    ]
    """
    Порог «маржа не ниже, %» из резолюции (letter.resolved) — снимок для показа; чек-лист EDS сверяет маржу с порогом своей резолюции (владелец поля — EDS). null — ограничения нет
    """
    required_zones: list[CalcZone]
    """
    Чьи визы нужны расчёту (по строкам КП и исполнителям резолюции)
    """
    visas: list[QuoteVisa]
    """
    Собранные визы: снабженец — goods, гл. инженер — services
    """
    due: date | None = None
    """
    Срок расчёта из резолюции
    """
    ready_at: AwareDatetime
    """
    Когда расчёт объявлен готовым
    """
    valid_until: date | None = None
    """
    Срок действия КП
    """
    eds_letter_id: UUID | None = None
    """
    Входящее письмо EDS, по резолюции которого считали (из letter.resolved)
    """


class QuoteReadyForApprovalV1(BaseModel):
    """
    Тип uz.railtech.erp.quote.ready_for_approval.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Расчёт готов (все визы собраны) — ERP просит EDS открыть маршрут одобрения КП (EDS-03, runbook волны 12 §2.4, §2.5). payload — снимок для показа в маршруте и для чек-листа (визы, маржа, срок); порог маржи чек-лист берёт из резолюции EDS (владелец поля — EDS), payload.min_margin_pct — только снимок для показа. EDS коммерческого содержания не хранит сверх снимка. Новая версия КП после возврата — новое событие с version + 1. Содержит себестоимость и маржу: подписчики v1 — только eds (и platform-bff как подсказка без хранения); CRM на этот тип не подписана (bus/subscriptions.yaml). crm_client_id может быть null — компания без клиента CRM.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int | None
    """
    Клиент в CRM; null — компания не сопоставлена
    """
    deal: DealRef
    actor: Actor
    payload: QuoteReadyForApproval


class QuoteRejectedV1(BaseModel):
    """
    Тип uz.railtech.erp.quote.rejected.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события quote.rejected из events.schema.json без version, event, occurred_at. Что делает CRM: лента.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: QuoteOutcome


class QuoteSent(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    erp_quote_id: int
    version: Annotated[int, Field(ge=1)]
    public_url: AnyUrl
    """
    Адрес КП в Кабинете (ADR-0030): личная ссылка получателя; без получателя — страница КП после входа
    """
    valid_until: date | None = None
    total: Amount | None = None
    currency: Currency | None = None
    channels: list[Channel] | None = None
    """
    Каналы, по которым КП ушло клиенту (ERP-11, W16-D1-2): автоотправка после одобрения директором — только доступные из выбранных директором. CRM пишет клиенту в Telegram, только если в списке есть telegram. Необязательное; нет — все каналы клиента, как прежде (отправка менеджером)
    """


class QuoteSentV1(BaseModel):
    """
    Тип uz.railtech.erp.quote.sent.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события quote.sent из events.schema.json без version, event, occurred_at. Что делает CRM: бот CRM: «КП готово» с кнопками.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: QuoteSent
    telegram_muted_user_ids: list[int] | None = None
    """
    Telegram-аккаунты контактов, отключивших эту группу уведомлений в кабинете: бот CRM им не пишет (FX-9). Нет поля — ограничений нет.
    """


class QuoteViewedV1(BaseModel):
    """
    Тип uz.railtech.erp.quote.viewed.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события quote.viewed из events.schema.json без version, event, occurred_at. Что делает CRM: лента.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: QuoteOutcome


class QuoteVisa(BaseModel):
    """
    Виза строки расчёта по зоне: кто и когда
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    zone: CalcZone
    by: QuoteVisaAuthor
    at: AwareDatetime


class QuoteVisaAuthor(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int | None
    """
    null — сотрудник ERP без связи с CRM
    """
    full_name: Annotated[str, Field(max_length=255, min_length=1)]


class Reason(StrEnum):
    """
    Почему: клиент CRM уже сопоставлен в ERP другой компании (client_mapped_to_other_company) либо эта компания уже сопоставлена другому клиенту CRM (company_mapped_to_other_client); либо сотрудник бэк-офиса решил, что найденный по ИНН клиент CRM — другая компания (rejected_by_staff)
    """

    client_mapped_to_other_company = "client_mapped_to_other_company"
    company_mapped_to_other_client = "company_mapped_to_other_client"
    rejected_by_staff = "rejected_by_staff"


class Reason1(StrEnum):
    """
    Повод запроса. `partner_invite` (по умолчанию, поле не передано) — сотрудник пригласил партнёра в кабинет; `request` — сотрудник внёс заявку из импорта на компанию без клиента CRM (IMP-2E): компания не партнёр, CRM не называет её партнёром ни в примечании клиента, ни в журнале, ни в уведомлениях менеджерам. Правила поиска и исходы те же
    """

    partner_invite = "partner_invite"
    request = "request"


class Record(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: ImportAppliedV1kind
    id: Annotated[str, Field(max_length=64, min_length=1)]
    """
    Идентификатор записи в ERP
    """
    label: Annotated[str, Field(max_length=200)]
    """
    Название для показа: товар и артикул, строка заявки
    """
    parent_ref: Annotated[str | None, Field(max_length=64)] = None
    """
    Где запись открывается: для `supplier_price` — идентификатор карточки каталога, для `request_line` — номер заявки (ЗВ-…); для `catalog_item` null
    """
    action: Action


class RecordedByStaff(BaseModel):
    """
    Решение внешней стороны записал сотрудник по подтверждению клиента — письмо, переписка, скан (A1 волны 18a, «Отметить за контрагента»); нет поля — решение принято онлайн (Cabinet, публичная ссылка)
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    staff_name: str
    """
    Кто записал: сотрудник своей компании
    """
    channel: Channel1
    """
    Как сторона сообщила решение
    """
    counterparty_person: str
    """
    Кто со стороны контрагента: ФИО и должность
    """
    occurred_on: date
    """
    Когда клиент сообщил решение, не позже даты записи
    """


class RecordedSigner(BaseModel):
    """
    SIGN-DEPUTY-3: our signature on this document is already recorded in ERP with this signer
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    name: str | None = None
    position: str | None = None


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
    letter_in: NumberingUpdatedV1KindSetting | None = None
    outgoing: NumberingUpdatedV1KindSetting | None = None
    memo: NumberingUpdatedV1KindSetting | None = None
    application: NumberingUpdatedV1KindSetting | None = None
    report: NumberingUpdatedV1KindSetting | None = None
    import_: Annotated[NumberingUpdatedV1KindSetting | None, Field(alias="import")] = (
        None
    )


class RemovedRecord(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: Kind4
    id: Annotated[str, Field(max_length=64, min_length=1)]


class RequestCreated(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    source: Source
    erp_request_id: int | None = None
    summary: str | None = None
    company_name: Annotated[str | None, Field(max_length=300, min_length=1)] = None
    """
    Название компании клиента (отправитель письма EDS по заявке). Необязательное, с 2026-10-26 (C1-G-7); нет — EDS показывает клиента по crm_client_id
    """
    company_inn: Annotated[str | None, Field(pattern="^\\d{9,14}$")] = None
    """
    ИНН компании клиента; публикуется, только если похож на ИНН (9–14 цифр). Необязательное (C1-G-7)
    """
    contact_name: Annotated[str | None, Field(max_length=255, min_length=1)] = None
    """
    Контактное лицо клиента по заявке (офлайн-контакт сделки, представитель клиента или основной контакт передачи из CRM). Необязательное (C1-G-7)
    """
    manager_crm_user_id: Annotated[int | None, Field(ge=1)] = None
    """
    Менеджер заявки — сотрудник CRM (crm_user_id): ответственный передачи из CRM, иначе ответственный сделки ERP с сопоставлением CRM. Нет — менеджер не назначен. Необязательное (C1-G-7)
    """
    request_number: Annotated[str | None, Field(pattern="^ЗВ-\\d{4}-\\d{3,}$")] = None
    """
    Устарело с 2026-11-13 (задача «Н»): ERP поле не заполняет — номер заявки в deal.number, его обозначение задаёт владелец. Было: номер заявки ЗВ-ГГГГ-NNN (Deal.number ERP, ERP-09; тот же, что deal.number при публикации). Необязательное, с 2026-10-28 (W16-D1-2); старое событие без него принимается
    """
    urgency: Urgency | None = None
    """
    Срочность заявки, выбранная менеджером в «Создать заявку» (W16-D1-2): urgent — письмо EDS по заявке срочное. Необязательное; нет — обычная
    """
    letter_file_id: UUID | None = None
    """
    Файл письма на имя директора, загруженный менеджером в EDS (`POST /files` eds.yaml) до создания заявки; EDS прикрепляет его к входящему письму по заявке, если файл загрузил менеджер заявки (manager_crm_user_id) и он ещё ни к чему не привязан. Необязательное (W16-D1-2)
    """
    crm_request_id: Annotated[int | None, Field(ge=1)] = None
    """
    Заявка на стороне CRM (зеркало сделки), по которой создана заявка ERP (`POST /clients/{crm_client_id}/requests` шва): CRM связывает событие с этой записью. Необязательное (W16-D1-2)
    """
    resolution_required: bool | None = None
    """
    РЕЗ-1: нужна ли резолюция директора по этой заявке (настройка компании «Резолюция перед расчётом»). false — ERP уже поставил задание расчёта ответственному, EDS письмо по заявке не регистрирует. Необязательное; нет — true (прежнее поведение)
    """
    process: Process | None = None
    """
    Процесс заявки (ERP-07): v3 — заявка Платформы (резолюция, визы, одобрение КП в EDS); legacy — заявка, начатая до Платформы. Необязательное; нет — legacy
    """


class RequestCreatedV1(BaseModel):
    """
    Тип uz.railtech.erp.request.created.v1, источник rt://erp. Поле data конверта (envelope.v1.json); прежнее тело события request.created из events.schema.json без version, event, occurred_at. Что делает CRM: лента лида в CRM; зеркало сделки open. Что делает EDS: регистрирует входящее письмо по заявке (EDS-01); отправитель — payload.company_name, company_inn и contact_name, менеджер — payload.manager_crm_user_id (необязательные, с 2026-10-26, C1-G-7; старое событие без них принимается).
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    erp_company_id: int
    """
    Компания клиента в ERP
    """
    crm_client_id: int
    """
    Клиент в CRM
    """
    deal: DealRef
    actor: Actor
    payload: RequestCreated


class RequestedBy(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int
    name: str
    position: str | None = None


class RequestedSigner(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    crm_user_id: int | None = None
    name: str | None = None
    position: str | None = None


class Resolution(StrEnum):
    """
    Только при status=accepted: строка принята не клиентом, а как итог претензии, которую закрыл сотрудник (КЛИЕНТ-ЗА-2); actor при этом остаётся client без имени, отличие — это поле
    """

    accepted = "accepted"
    replaced = "replaced"
    returned = "returned"
    price_reduced = "price_reduced"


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


class SigningRequestedV1(BaseModel):
    """
    Тип uz.railtech.erp.signing.requested.v1, источник rt://erp. Поле data конверта (envelope.v1.json). Запрос на регламентированное подписание официального коммерческого документа (КП, договор, счёт, акт) уполномоченным лицом по реестру SigningAuthority в EDS (SIGN-4, ADR-0024). Сумма передаётся в тийинах для проверки лимита полномочий. Подписчики v1: eds (проверка прав и выпуск решения), platform-bff.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    object: Object
    requested_by: RequestedBy
    requested_signer: RequestedSigner | None = None
    recorded_signer: RecordedSigner | None = None
    """
    SIGN-DEPUTY-3: our signature on this document is already recorded in ERP with this signer
    """
    actor: Actor


class SigningWithdrawnV1(BaseModel):
    """
    Тип uz.railtech.erp.signing.withdrawn.v1, источник rt://erp. Поле data конверта (envelope.v1.json). ERP сняла открытый запрос подписи по своей инициативе (принята редакция контрагента, договор вернули в работу, одобрены новые условия, внесён подписанный на бумаге оригинал): EDS закрывает маршрут «Подписать» только этого запроса. Запрос называет пара «объект и version» из signing.requested; подписанный маршрут не трогается. Подписчики v1: eds.
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    object: Object1
    requested_at: AwareDatetime
    """
    Когда ERP создала отозванный запрос
    """
    withdrawn_at: AwareDatetime
    """
    Когда запрос снят
    """
    reason: Annotated[str, Field(max_length=64, pattern="^[a-z_]+$")]
    """
    Открытый набор кодов: client_edition_accepted, new_edition, extra_terms_approved, paper_original
    """


class Source(StrEnum):
    crm = "crm"
    cabinet = "cabinet"
    erp = "erp"


class State(StrEnum):
    """
    `awaiting_review` — «Ждёт проверки»; `unreadable` — «Не прочитан» (с причиной)
    """

    awaiting_review = "awaiting_review"
    unreadable = "unreadable"


class Status(StrEnum):
    project = "project"
    client_agreed = "client_agreed"
    issued_at_operator = "issued_at_operator"
    signed = "signed"
    rejected = "rejected"
    cancelled = "cancelled"


class Status1(StrEnum):
    assembling = "assembling"
    in_transit = "in_transit"
    ready_to_ship = "ready_to_ship"
    shipped = "shipped"
    delivered = "delivered"


class Status2(StrEnum):
    accepted = "accepted"
    disputed = "disputed"


class ToItem(RootModel[EmailStr]):
    root: Annotated[EmailStr, Field(max_length=255)]


class Total(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    kind: ImportAppliedV1kind
    created: Annotated[int, Field(ge=0)]
    updated: Annotated[int, Field(ge=0)]


class Translations(BaseModel):
    """
    TPL-3 (план 2.7): бланк на узбекском и английском — только заполненные поля; нет поля или языка — берётся основной (русский) текст. Добавлено в v1 необязательным
    """

    model_config = ConfigDict(
        extra="ignore",
    )
    uz: Uz | None = None
    en: En | None = None


class Type(StrEnum):
    system = "system"
    staff = "staff"
    client = "client"


class Urgency(StrEnum):
    """
    Срочность заявки, выбранная менеджером в «Создать заявку» (W16-D1-2): urgent — письмо EDS по заявке срочное. Необязательное; нет — обычная
    """

    normal = "normal"
    urgent = "urgent"


class Uz(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
    )
    company_name: Annotated[str | None, Field(max_length=255)] = None
    legal_address: Annotated[str | None, Field(max_length=2000)] = None
    signatory_position: Annotated[str | None, Field(max_length=255)] = None
    footer_text: Annotated[str | None, Field(max_length=2000)] = None
