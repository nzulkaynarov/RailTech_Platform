"""FastAPI app factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import structlog
from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import FastAPI
from rt_bus.fastapi import bus_router

from app import db
from app.api import errors, health
from app.api.cors import WebLeadCorsMiddleware
from app.api.v1 import (
    admin,
    ai_spend,
    auth,
    bus,
    chats,
    client_contacts,
    client_requests,
    clients,
    company_articles,
    deals,
    export,
    external_services,
    inbound_mail,
    integrations,
    kb,
    lead_attachments,
    lead_intake,
    leads,
    mail_sent,
    mail_service,
    mail_signature,
    mail_types,
    me,
    models_admin,
    platform_roles,
    reply_templates,
    responsibility_zones,
    sandbox,
    setup,
    spend,
    staff,
    staff_notifications,
    staff_tickets,
    stream,
    system,
    system_status,
    team,
    telegram_groups,
    unowned,
    users,
)
from app.api.v1 import settings as settings_api
from app.bus import runtime as bus_runtime
from app.config import Settings, get_settings
from app.container import Container
from app.integrations import litellm, s3
from app.log import BusCorrelationMiddleware, configure_logging, is_valid_request_id
from app.schemas.errors import ErrorOut
from app.services.readiness import ReadinessService
from app.tasks.lifespan import queue_lifespan
from app.test_scope import TestScopeMiddleware


async def _issue_setup_code(container: Container) -> None:
    """Первый запуск: код мастера в лог один раз; БД недоступна — код выдаст `/setup/state`."""
    try:
        await container.setup_service.ensure_code()
    except Exception as exc:  # noqa: BLE001 — старт api не должен падать из-за мастера
        structlog.get_logger(__name__).warning("setup_code_deferred", error=repr(exc))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = Container(settings)
        engine = container.engine
        async with (
            httpx.AsyncClient(timeout=settings.ready_check_timeout_s) as http,
            queue_lifespan(settings),
        ):
            # Бота в этом процессе нет: Telegram принимает `crm-bot` (`python -m app bot`, S0-4).
            app.state.container = container
            bus_runtime.install(container)
            await _issue_setup_code(container)
            app.state.engine = engine
            app.state.http = http
            app.state.readiness = ReadinessService(
                probes={
                    "database": lambda: db.ping(engine),
                    "s3": lambda: s3.ping(http, settings.s3_endpoint),
                    "litellm": lambda: litellm.ping(http, settings.litellm_base_url),
                },
                timeout_s=settings.ready_check_timeout_s,
            )
            yield
            broker = getattr(app.state, "broker", None)
            if broker is not None:
                await broker.stop()
            await container.drain_bus()  # пробуждения шины идут в очередь: она ещё открыта
        bus_runtime.install(None)
        await container.aclose()

    app = FastAPI(
        title="RailTech CRM API",
        # 0.22.0 (снос старых фронтов): убраны обмен SSO-токена ERP на сессию CRM
        # (POST /auth/sso/exchange), `redirect_url` в ответе POST /auth/sso/token и флаг
        # `sso_enabled` в /me — ими пользовались только старые SPA CRM и ERP.
        # 0.21.0 (PART-CRM): новый подкод Reason `erp_partner_verification` (передача клиента
        # удержана: компания партнёра кабинета требует сверки) — oasdiff считает новое значение
        # enum ответа ломающим; плюс добавляющее: `partner_requests` в карточке клиента и
        # `POST /clients/{id}/partner-requests/{id}/confirm|decline`.
        # 0.20.0 (MAIL-TYPES): типы входящих писем — справочник `/dictionaries`, правила
        # отправителя, итог `price`, новые подкоды Reason (`mail_type_*`, `mail_rule_exists`,
        # `mail_no_handover_target`) — oasdiff считает новое значение enum ответа ломающим.
        # 0.19.0 (W18A-P2-3): общий ящик как обращение — статусы `in_work | registering | done` с
        # итогом, `view` вместо `status` в списке, «в работе», цепочки, адресаты To/Cc — новые
        # значения enum ответа и смена параметра списка oasdiff считает ломающими.
        # 0.18.0 (W18A-P2-2): статус письма `spam` («Подозрительные»), папки опроса и загрузка
        # писем за период — новое значение enum ответа oasdiff считает ломающим.
        # 0.17.0 (OPS-YADISK): внешняя копия на Яндекс Диске — provider, login, folder_path,
        # app_password в /integrations/offsite; новые подкоды Reason (offsite_login_invalid,
        # offsite_app_password_invalid) — oasdiff считает добавленное значение enum ломающим.
        # 0.14.0 (OPS-GDRIVE-2): внешняя копия бэкапов в интерфейсе — /integrations/offsite, новые
        # подкоды Reason (offsite_*): oasdiff считает добавленное значение перечисления ломающим.
        # D1-8: GET /team?section=&level=, MessageOut без storage_key — добавляющие, версия прежняя.
        # 0.16.0 (W18A-P5): статьи компании /company-articles и /me/company-articles; новые
        # подкоды `article_*` в `Reason` (oasdiff считает новое значение enum ответа ломающим).
        # 0.13.0 (W15-H8b): WAL, Redis и шина в «Состоянии»; смена пароля выдаёт сессии
        # новую пару (POST /auth/change-password — 200 с токенами, было 204).
        # 0.12.0 (W16-D1-2): «Создать заявку» из лида и клиента, `platform_status` и фильтры
        # лидов (CRM-02, CRM-03); 0.11.0 (W15-H7): обращения /me/tickets и /staff-tickets,
        # колокольчик /me/notifications, флаг тура users.onboarding_done; 0.10.0 (D1-9):
        # приглашение в кабинет и подтверждение запроса; 0.9.0 (D1-1): записка передачи,
        # ответы; 0.8.0 (W15-H6): профиль; 0.6.0 — W15-H3.
        # 0.35.0 (LEAD-CLOSE-2): новое значение `platform_status = handed_partner`
        # («Передан партнёру») — oasdiff считает новое значение enum ответа ломающим.
        # 0.36.0 (DM-POSITIONS-1): новый подкод `details.reason = position_unknown`
        # (должность не из справочника) — новое значение enum ответа, ломающее для oasdiff.
        # 0.37.0 (CONV-1): новый подкод `details.reason = reply_channel_changed` (канал ответа,
        # показанный экраном, уже другой) — новое значение enum ответа, ломающее для oasdiff.
        # 0.38.0 (RESP-1 + OUT-A1): `LeadMyAccess` (что можно с лидом), `LeadOut.take_notice` и
        # `can_take` — новые поля ответа; новые подкоды отказа (`take_first`, `not_lead_owner`).
        # 0.39.0 (SEC-CRM-4): `LeadOut.unconfirmed_company` — названная, не подтверждённая компания.
        # 0.40.0 (MAIL-MISSED-LIST-1): подкод отказа `invite_in_progress`.
        version="0.40.0",
        lifespan=lifespan,
        # operationId = имя функции роута → читаемые имена в клиенте orval.
        generate_unique_id_function=lambda route: route.name,
        # Ошибки — единый формат `ErrorOut` (app/api/errors.py) вместо HTTPValidationError.
        responses={422: {"model": ErrorOut, "description": "Ошибка валидации"}},
    )
    # Порядок: добавленный раньше — глубже. Корреляция шины читает id, который ставит
    # `CorrelationIdMiddleware`, поэтому лежит под ним.
    app.add_middleware(TestScopeMiddleware)  # ТЕСТ-2: `?test=all` -> контекст запроса
    app.add_middleware(BusCorrelationMiddleware)
    app.add_middleware(
        CorrelationIdMiddleware, header_name="X-Request-ID", validator=is_valid_request_id
    )
    if settings.cabinet_origins:
        # Только форма «Запрос» со страницы входа Cabinet; остальной API — same-origin (M3-CRM-05).
        app.add_middleware(WebLeadCorsMiddleware, origins=settings.cabinet_origins)
    app.include_router(health.router)
    # Приёмник шины rt_bus (CONTRACTS §9): только внутренняя сеть, Caddy `/bus/*` не публикует.
    app.include_router(bus_router(lambda: app.state.container.bus))
    errors.install(app)
    routers = (
        auth,
        me,
        staff,
        staff_notifications,
        staff_tickets,
        company_articles,
        users,
        platform_roles,
        responsibility_zones,
        unowned,
        # Раньше `leads`: `/leads/web*` не должен перехватываться `/leads/{lead_id}`.
        lead_intake,
        leads,
        lead_attachments,
        chats,
        team,
        stream,
        kb,
        settings_api,
        admin,
        clients,
        client_contacts,
        client_requests,
        deals,
        setup,
        system,
        spend,
        ai_spend,
        external_services,
        models_admin,
        integrations,
        telegram_groups,
        mail_sent,
        mail_signature,
        mail_service,
        mail_types,  # раньше inbound_mail: `/inbound-mail/handover-targets` не `{mail_id}`
        inbound_mail,
        bus,
        system_status,
        sandbox,
        reply_templates,
        export,
    )
    for module in routers:
        router = module.router
        app.include_router(router)
    app.include_router(staff_tickets.mine_router)
    app.include_router(staff.team_router)
    app.include_router(company_articles.mine_router)
    return app
