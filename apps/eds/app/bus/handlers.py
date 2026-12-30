"""Обработчики входящих событий (подписки EDS — `packages/contracts/bus/subscriptions.yaml`, строка `eds`).

Обработчик выполняется задачей очереди в одной транзакции со статусом записи inbox (`rt_bus.process_inbox`):
исключение откатывает изменения и ставит автоповтор. Повтор события ничего не меняет — ключ inbox `event id`
и правило «более старый снимок не применяется».

Документы проектов (D2-5): `erp.contract.status_changed`, `erp.invoice.*`, `erp.act.*` → проекция реестра
`project_documents` (без публикации событий, идемпотентно, более старое событие не перезаписывает новое).

Политика защиты данных для ИИ (PD-BIZ): `crm.ai_policy.changed` → проекция `docflow_settings.pii_policy`.

Домен (E3): `erp.request.created` → входящее письмо по заявке (идемпотентно по `erp_request_id`);
`erp.quote.ready_for_approval` → маршрут согласования КП (идемпотентно по КП и версии). Обработчики публикуют события
EDS через шину процесса в той же транзакции, что и изменение.
"""

import uuid
from collections.abc import Awaitable, Callable

import structlog
from rt_bus import Event, HandlerRegistry
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import numbering_events
from app.bus.erp_snapshots import (
    DealLost,
    ImportApplied,
    ImportCancelled,
    ImportParsed,
    ProjectDocumentEvent,
    QuoteReady,
    RequestCreated,
    SigningRequestedEvent,
    SigningWithdrawnEvent,
)
from app.bus.snapshots import AiPolicyChanged, UserDeactivated, UserEnvelope, parse_time
from app.models import Employee
from app.services import (
    commercial_signing,
    docflow_settings,
    employees,
    imports,
    letter_mail,
    letterhead,
    letters,
    mail_import,
    numbering,
    persons,
    project_documents,
    quotes,
    renders,
    test_companies,
    user_handover,
)
from app.services.crm_mail import MailReader
from app.services.storage import ObjectStorage

log = structlog.get_logger(__name__)

USER_CREATED = "uz.railtech.identity.user.created.v1"
USER_UPDATED = "uz.railtech.identity.user.updated.v1"
USER_DEACTIVATED = "uz.railtech.identity.user.deactivated.v1"
REQUEST_CREATED = "uz.railtech.erp.request.created.v1"
QUOTE_READY = "uz.railtech.erp.quote.ready_for_approval.v1"
DEAL_LOST = "uz.railtech.erp.deal.lost.v1"
LETTERHEAD_UPDATED = "uz.railtech.erp.letterhead.updated.v1"
NUMBERING_UPDATED = "uz.railtech.erp.numbering.updated.v1"
COMPANY_UPDATED = "uz.railtech.erp.company.updated.v1"
MAIL_SENT = "uz.railtech.crm.mail.sent.v1"
MAIL_FAILED = "uz.railtech.crm.mail.failed.v1"
AI_POLICY_CHANGED = "uz.railtech.crm.ai_policy.changed.v1"
SIGNING_REQUESTED = "uz.railtech.erp.signing.requested.v1"
SIGNING_WITHDRAWN = "uz.railtech.erp.signing.withdrawn.v1"
PERSON_UPSERTED = "uz.railtech.erp.person.upserted.v1"
IMPORT_PARSED = "uz.railtech.erp.import.parsed.v1"
IMPORT_APPLIED = "uz.railtech.erp.import.applied.v1"
IMPORT_CANCELLED = "uz.railtech.erp.import.cancelled.v1"
IMPORT_SUBMITTED = "uz.railtech.crm.import.submitted.v1"


async def on_user_snapshot(event: Event, session: AsyncSession) -> None:
    snapshot = UserEnvelope.model_validate(event.data).user
    applied = await employees.apply_snapshot(session, snapshot, event_id=uuid.UUID(event.id))
    log.info(
        "employee_projection",
        crm_user_id=snapshot.crm_user_id,
        event_type=event.type,
        applied=applied,
    )


async def on_user_deactivated(event: Event, session: AsyncSession, bus: AsyncBus | None = None) -> None:
    data = UserDeactivated.model_validate(event.data)
    current = await session.get(Employee, data.crm_user_id)
    # старее текущего состояния и сотрудник включён заново: передавать нечего (поздно пришедшее `deactivated`)
    stale = current is not None and current.is_active and parse_time(event.time) < current.updated_at
    applied = await employees.apply_deactivation(
        session, data.crm_user_id, at=parse_time(event.time), event_id=uuid.UUID(event.id)
    )
    handed = await user_handover.hand_over(session, data.crm_user_id, data.transfer_to_crm_user_id, bus, stale=stale)
    log.info(
        "employee_projection",
        crm_user_id=data.crm_user_id,
        event_type=event.type,
        applied=applied,
        handed_letters=handed.letters,
        handed_instructions=handed.instructions,
        handed_steps=handed.steps,
    )


async def on_project_document(event: Event, session: AsyncSession, bus: AsyncBus | None = None) -> None:
    data = ProjectDocumentEvent.model_validate(event.data)
    row = await project_documents.apply(session, event.type, data, moment=parse_time(event.time))
    if row is not None:
        # План 0.7 (FR-30): подписанный, принятый или отменённый документ уходит из «Ждут вашей подписи»
        await commercial_signing.withdraw_finished(
            session, row.kind, row.erp_id, row.status, moment=parse_time(event.time), bus=bus
        )
    log.info(
        "project_document",
        event_type=event.type,
        number=row.number if row else None,
        applied=row is not None,
        event_id=event.id,
    )


async def on_deal_lost(event: Event, session: AsyncSession, bus: AsyncBus | None = None) -> None:
    """Заявка закрыта в ERP (ЛХ-2): круг КП снимается; факт «закрыта» запоминается, письмам резолюция не нужна."""
    data = DealLost.model_validate(event.data)
    withdrawn = await quotes.close_for_lost_deal(
        session, data.deal.erp_deal_id, lost_at=parse_time(event.time), bus=bus
    )
    log.info("quote_routes_withdrawn", deal=data.deal.number, routes=withdrawn, event_id=event.id)
    lost_at = parse_time(event.time)
    await letters.mark_deal_closed(session, erp_deal_id=data.deal.erp_deal_id, lost_at=lost_at)
    if bus is not None:
        settled = await letters.settle_closed_requests(session, bus, erp_deal_id=data.deal.erp_deal_id)
        log.info("letter_resolution_withdrawn", deal=data.deal.number, letters=settled, event_id=event.id)


async def on_letterhead(event: Event, session: AsyncSession) -> None:
    """Бланк своей компании из ERP (P4): проекция; более старый снимок не применяется."""
    data = letterhead.LetterheadUpdated.model_validate(event.data)
    applied = await letterhead.apply(session, data, moment=parse_time(event.time))
    if applied:
        await renders.refresh_previews(session)  # the queue is filled by the sweep
    log.info("letterhead_projection", erp_company_id=data.erp_company_id, applied=applied, event_id=event.id)


async def on_person_upserted(event: Event, session: AsyncSession) -> None:
    """Человек из ERP (PTY-16): проекция для реестра полномочий подписи; более старый снимок не применяется."""
    data = persons.PersonUpserted.model_validate(event.data)
    applied = await persons.apply_snapshot(session, data)
    log.info("person_projection", erp_person_id=data.erp_person_id, applied=applied, event_id=event.id)


async def on_numbering_updated(event: Event, session: AsyncSession) -> None:
    """SET-01: настройка нумерации реестра из ERP (единственный источник) — копия `number_labels`; присланные виды
    записываются, остальные не трогаются, более старое событие строку не перезаписывает."""
    data = numbering_events.NumberingUpdated.model_validate(event.data)
    # Подтверждение ERP публикуется «сейчас»: сравнивать с сохранением здесь нужно время записи, а не публикации.
    kinds = await numbering.apply_erp_registry(
        session,
        {k: v.model_dump(exclude_none=True) for k, v in data.registry.items()},
        data.written_at or parse_time(event.time),
    )
    log.info("numbering_projection", kinds=[k.value for k in kinds], event_id=event.id)


async def on_company_updated(event: Event, session: AsyncSession) -> None:
    """ТЕСТ-1: отметка «Тестовая» компании ERP — проекция; более старый снимок и снимок без поля не применяются."""
    data = test_companies.CompanyUpdated.model_validate(event.data)
    applied = await test_companies.apply(session, data)
    log.info("company_mark_projection", erp_company_id=data.erp_company_id, applied=applied, event_id=event.id)


def mail_result_handler(get_bus: Callable[[], AsyncBus] | None) -> Callable[[Event, AsyncSession], Awaitable[None]]:
    """Итог письма адресату от почтового сервиса CRM (P4, B-W18AP1-1): строка журнала отправки; чужие итоги — мимо.
    «Не ушло» — ещё и уведомление автору и делопроизводителям (EDS-REPLY-1; шина процесса — через `get_bus`)."""

    async def on_mail_result(event: Event, session: AsyncSession) -> None:
        data = letter_mail.MailResult.model_validate(event.data)
        applied = await letter_mail.apply_result(
            session, data, sent=event.type == MAIL_SENT, bus=get_bus() if get_bus is not None else None
        )
        log.info("mail_result", event_type=event.type, request_key=data.request_key, applied=applied, event_id=event.id)

    return on_mail_result


async def on_ai_policy(event: Event, session: AsyncSession) -> None:
    """Политика защиты данных для ИИ из CRM (PD-BIZ): проекция; более старое событие не применяется."""
    data = AiPolicyChanged.model_validate(event.data)
    applied = await docflow_settings.apply_policy(
        session, data.pii_policy, changed_at=data.changed_at, actor_id=data.crm_user_id
    )
    log.info("ai_policy_projection", pii_policy=data.pii_policy, applied=applied, event_id=event.id)


async def on_import_parsed(event: Event, session: AsyncSession) -> None:
    """Итог чтения файла импорта в ERP (ИМП-1б): состояние и проекция типа реестра; повтор ничего не меняет."""
    data = ImportParsed.model_validate(event.data)
    applied = await imports.apply_parsed(
        session,
        data.import_id,
        state=data.state,
        proposed_type_code=data.proposed_type_code,
        reason=data.reason,
        author_ref=data.author_ref,
    )
    log.info("import_parsed", import_id=str(data.import_id), state=data.state, applied=applied, event_id=event.id)


async def on_import_applied(event: Event, session: AsyncSession) -> None:
    """ERP применила принятое (ИМП-1б-2): ссылки «Создано», тип и «Завершён»; повтор вторых ссылок не даёт."""
    data = ImportApplied.model_validate(event.data)
    applied = await imports.apply_applied(
        session,
        data.import_id,
        author_ref=data.author_ref,
        type_code=data.type_code,
        records=[(r.kind, r.id, r.label, r.parent_ref) for r in data.records],
        totals={t.kind: t.created + t.updated for t in data.totals},
    )
    log.info(
        "import_applied", import_id=str(data.import_id), records=len(data.records), applied=applied, event_id=event.id
    )


async def on_import_cancelled(event: Event, session: AsyncSession) -> None:
    """Отмена в ERP: «Отменён», ссылки на удалённое сняты, кто и когда — в журнале; повтор ничего не меняет."""
    data = ImportCancelled.model_validate(event.data)
    applied = await imports.apply_cancelled(
        session,
        data.import_id,
        author_ref=data.author_ref,
        cancelled_by=data.cancelled_by,
        cancelled_at=data.cancelled_at,
        removed=[(row.kind, row.id) for row in data.removed_records],
    )
    log.info("import_cancelled", import_id=str(data.import_id), applied=applied, event_id=event.id)


def build_registry(
    get_bus: Callable[[], AsyncBus] | None = None,
    *,
    storage: ObjectStorage | None = None,
    mail_reader: MailReader | None = None,
) -> HandlerRegistry:
    """Реестр обработчиков EDS; свой, а не общий `default_registry` — тесты и процессы не делят состояние.

    `get_bus` отдаёт шину процесса для обработчиков, публикующих события; без неё регистрируется только проекция
    сотрудников. `storage` и `mail_reader` нужны приёмнику `crm.import.submitted` (письмо из почты → импорт, ИМП-4).
    """
    registry = HandlerRegistry()
    registry.add(USER_CREATED, on_user_snapshot)
    registry.add(USER_UPDATED, on_user_snapshot)

    async def user_deactivated(event: Event, session: AsyncSession) -> None:
        await on_user_deactivated(event, session, get_bus() if get_bus is not None else None)

    registry.add(USER_DEACTIVATED, user_deactivated)

    async def project_document(event: Event, session: AsyncSession) -> None:
        await on_project_document(event, session, get_bus() if get_bus is not None else None)

    async def deal_lost(event: Event, session: AsyncSession) -> None:
        await on_deal_lost(event, session, get_bus() if get_bus is not None else None)

    for event_type in project_documents.EVENT_STATUS:
        registry.add(event_type, project_document)
    registry.add(LETTERHEAD_UPDATED, on_letterhead)
    registry.add(COMPANY_UPDATED, on_company_updated)
    registry.add(NUMBERING_UPDATED, on_numbering_updated)
    registry.add(PERSON_UPSERTED, on_person_upserted)
    registry.add(DEAL_LOST, deal_lost)
    on_mail_result = mail_result_handler(get_bus)
    registry.add(MAIL_SENT, on_mail_result)
    registry.add(MAIL_FAILED, on_mail_result)
    registry.add(AI_POLICY_CHANGED, on_ai_policy)
    registry.add(IMPORT_PARSED, on_import_parsed)
    registry.add(IMPORT_APPLIED, on_import_applied)
    registry.add(IMPORT_CANCELLED, on_import_cancelled)
    if get_bus is not None:

        async def request_created(event: Event, session: AsyncSession) -> None:
            data = RequestCreated.model_validate(event.data)
            payload = data.payload
            if not payload.resolution_required:  # РЕЗ-1: расчёт поставлен в ERP по настройке компании, письма нет
                log.info("letter_for_request_skipped", erp_request_id=payload.erp_request_id, event_id=event.id)
                return
            letter = await letters.register_from_request(
                session,
                get_bus(),
                moment=parse_time(event.time),
                erp_company_id=data.erp_company_id,
                crm_client_id=data.crm_client_id,
                erp_deal_id=data.deal.erp_deal_id,
                deal_number=data.deal.number,
                title=data.deal.title,
                erp_request_id=payload.erp_request_id,
                summary=payload.summary,
                parties=letters.RequestParties(
                    company_name=payload.company_name,
                    company_inn=payload.company_inn,
                    contact_name=payload.contact_name,
                    manager_crm_user_id=payload.manager_crm_user_id,
                ),
                urgent=payload.urgency == "urgent",
                letter_file_id=payload.letter_file_id,
            )
            log.info("letter_for_request", number=letter.number, event_id=event.id)

        async def quote_ready(event: Event, session: AsyncSession) -> None:
            route = await quotes.open_for_quote(session, get_bus(), QuoteReady.model_validate(event.data))
            log.info("quote_route", route=str(route.id) if route else None, event_id=event.id)

        async def signing_requested(event: Event, session: AsyncSession) -> None:
            data = SigningRequestedEvent.model_validate(event.data)
            decided = await commercial_signing.handle_signing_request(
                session, get_bus(), data, event_time=parse_time(event.time)
            )
            log.info(
                "commercial_signing_decision",
                kind=data.object.kind,
                number=data.object.number,
                decision=decided.get("decision"),
                event_id=event.id,
            )

        async def signing_withdrawn(event: Event, session: AsyncSession) -> None:
            data = SigningWithdrawnEvent.model_validate(event.data)
            closed = await commercial_signing.withdraw_request(session, data, bus=get_bus())
            log.info("commercial_signing_withdrawal", number=data.object.number, routes=closed, event_id=event.id)

        if storage is not None and mail_reader is not None:
            reader, store = mail_reader, storage

            async def import_submitted(event: Event, session: AsyncSession) -> None:
                created = await mail_import.register_from_mail(session, get_bus(), store, reader, event.data)
                log.info("mail_import", created=created, event_id=event.id)

            registry.add(IMPORT_SUBMITTED, import_submitted)

        registry.add(REQUEST_CREATED, request_created)
        registry.add(QUOTE_READY, quote_ready)
        registry.add(SIGNING_REQUESTED, signing_requested)
        registry.add(SIGNING_WITHDRAWN, signing_withdrawn)
    return registry
