"""Приложение BFF Платформы: маршруты /api/v1 (контракт — openapi/platform-bff.yaml)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis
from rt_bus.fastapi import bus_router

from app import __version__
from app.api import (
    about,
    admin_audit,
    admin_bot,
    admin_bus,
    admin_company,
    admin_integrations,
    admin_legal,
    admin_passwords,
    admin_positions,
    admin_roles,
    admin_users,
    admin_zones,
    auth,
    calendar,
    capabilities,
    chats,
    company_articles,
    consoles,
    contract_templates,
    crm_clients,
    crm_counterparties,
    crm_kb,
    crm_lead_actions,
    crm_leads,
    crm_messages,
    crm_requests,
    crm_telegram_groups,
    dashboard,
    dictionaries,
    eds_approvals,
    eds_bank_changes,
    eds_documents,
    eds_imports,
    eds_letter_intake,
    eds_letters,
    eds_payments,
    eds_projects,
    eds_resolution_templates,
    eds_signing,
    eds_templates,
    erp_calc,
    erp_catalog,
    erp_docs,
    erp_images,
    erp_import_review,
    erp_partner_applications,
    erp_stock,
    erp_supplier_access,
    events,
    health,
    inbound_mail,
    mail_sent,
    mail_signature,
    mail_types,
    me,
    me_notifications,
    me_profile,
    me_second_factor,
    notifications,
    people_contacts,
    people_leads,
    people_pictures,
    search,
    setup,
    templates_catalog,
    tickets,
    unowned,
)
from app.bus import create_receiver
from app.client_ip import ClientIpMiddleware
from app.clients import CrmClient, EdsClient, ErpClient
from app.clients.base import TIMEOUT_SECONDS
from app.config import Settings, get_settings
from app.errors import install_error_handlers
from app.feeds.lang import LanguageMiddleware
from app.hub import EventHub
from app.kept import DropSetupStatus, PublicAnswers
from app.logging import configure_logging
from app.request_id import RequestIdMiddleware
from app.write_state import TrackWrites

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    # Подсказки шины → SSE (B5): Redis берётся при каждом обращении (`app.state.redis`).
    hub = EventHub(lambda: app.state.redis)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        redis = Redis.from_url(
            cfg.redis_url,
            socket_connect_timeout=TIMEOUT_SECONDS,
            socket_timeout=TIMEOUT_SECONDS,
        )
        crm = CrmClient(cfg.crm_url, cfg.crm_timeout_seconds)
        erp = ErpClient(cfg.erp_url, cfg.erp_refresh_cookie)
        eds = EdsClient(cfg.eds_url)
        app.state.redis, app.state.crm, app.state.erp = redis, crm, erp
        app.state.eds = eds
        app.state.settings = cfg
        app.state.hub = hub
        app.state.public = PublicAnswers()
        try:
            yield
        finally:
            await hub.aclose()
            await crm.aclose()
            await erp.aclose()
            await eds.aclose()
            await redis.aclose()

    # Документация API — контракт в packages/contracts; /docs и схема FastAPI не публикуются.
    app = FastAPI(
        title="RailTech Platform BFF",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(consoles.NoStoreConsoleAuth)
    app.add_middleware(DropSetupStatus)
    app.add_middleware(TrackWrites)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(LanguageMiddleware)
    app.add_middleware(ClientIpMiddleware, networks=cfg.trusted_proxy_networks)
    install_error_handlers(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(about.router, prefix=API_PREFIX)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(me.router, prefix=API_PREFIX)
    app.include_router(me_notifications.router, prefix=API_PREFIX)
    app.include_router(me_second_factor.router, prefix=API_PREFIX)
    app.include_router(tickets.router, prefix=API_PREFIX)
    app.include_router(company_articles.router, prefix=API_PREFIX)
    app.include_router(me_profile.router, prefix=API_PREFIX)
    app.include_router(admin_users.router, prefix=API_PREFIX)
    app.include_router(admin_positions.router, prefix=API_PREFIX)
    app.include_router(admin_passwords.router, prefix=API_PREFIX)
    app.include_router(setup.router, prefix=API_PREFIX)
    app.include_router(admin_roles.router, prefix=API_PREFIX)
    app.include_router(admin_zones.router, prefix=API_PREFIX)
    app.include_router(unowned.router, prefix=API_PREFIX)
    app.include_router(capabilities.router, prefix=API_PREFIX)
    app.include_router(admin_audit.router, prefix=API_PREFIX)
    app.include_router(admin_integrations.router, prefix=API_PREFIX)
    app.include_router(consoles.router, prefix=API_PREFIX)
    app.include_router(admin_company.router, prefix=API_PREFIX)
    app.include_router(contract_templates.router, prefix=API_PREFIX)
    app.include_router(admin_legal.router, prefix=API_PREFIX)
    app.include_router(admin_bus.router, prefix=API_PREFIX)
    app.include_router(admin_bot.router, prefix=API_PREFIX)
    app.include_router(crm_kb.router, prefix=API_PREFIX)
    app.include_router(crm_messages.router, prefix=API_PREFIX)
    app.include_router(crm_lead_actions.router, prefix=API_PREFIX)
    app.include_router(chats.router, prefix=API_PREFIX)
    app.include_router(crm_leads.router, prefix=API_PREFIX)
    app.include_router(crm_clients.router, prefix=API_PREFIX)
    app.include_router(crm_counterparties.router, prefix=API_PREFIX)
    app.include_router(crm_telegram_groups.router, prefix=API_PREFIX)
    app.include_router(crm_requests.router, prefix=API_PREFIX)
    app.include_router(eds_documents.router, prefix=API_PREFIX)
    app.include_router(eds_letters.router, prefix=API_PREFIX)
    app.include_router(eds_letter_intake.router, prefix=API_PREFIX)
    app.include_router(eds_resolution_templates.router, prefix=API_PREFIX)
    app.include_router(eds_imports.router, prefix=API_PREFIX)
    app.include_router(eds_signing.router, prefix=API_PREFIX)
    app.include_router(dictionaries.router, prefix=API_PREFIX)
    # раньше inbound_mail: `/inbound-mail/handover-targets` не совпадёт с `/inbound-mail/{id}`
    app.include_router(mail_types.router, prefix=API_PREFIX)
    app.include_router(inbound_mail.router, prefix=API_PREFIX)
    app.include_router(inbound_mail.admin_router, prefix=API_PREFIX)
    app.include_router(eds_approvals.router, prefix=API_PREFIX)
    app.include_router(eds_projects.router, prefix=API_PREFIX)
    app.include_router(erp_catalog.router, prefix=API_PREFIX)
    app.include_router(erp_partner_applications.router, prefix=API_PREFIX)
    app.include_router(erp_supplier_access.router, prefix=API_PREFIX)
    app.include_router(people_contacts.router, prefix=API_PREFIX)
    app.include_router(people_leads.router, prefix=API_PREFIX)
    app.include_router(people_pictures.router, prefix=API_PREFIX)
    app.include_router(erp_docs.router, prefix=API_PREFIX)
    app.include_router(erp_images.router, prefix=API_PREFIX)
    app.include_router(erp_import_review.router, prefix=API_PREFIX)
    app.include_router(eds_bank_changes.router, prefix=API_PREFIX)
    app.include_router(eds_payments.router, prefix=API_PREFIX)
    app.include_router(erp_calc.router, prefix=API_PREFIX)
    app.include_router(erp_stock.router, prefix=API_PREFIX)
    app.include_router(calendar.router, prefix=API_PREFIX)
    app.include_router(dashboard.router, prefix=API_PREFIX)
    app.include_router(notifications.router, prefix=API_PREFIX)
    app.include_router(search.router, prefix=API_PREFIX)
    app.include_router(templates_catalog.router, prefix=API_PREFIX)
    app.include_router(mail_sent.router, prefix=API_PREFIX)
    app.include_router(mail_signature.router, prefix=API_PREFIX)
    app.include_router(eds_templates.router, prefix=API_PREFIX)
    app.include_router(events.router, prefix=API_PREFIX)
    # Приёмник шины rt_bus: POST /bus/v1/events (подпись пары издатель → platform-bff).
    app.include_router(bus_router(create_receiver(hub)))
    return app


app = create_app()
