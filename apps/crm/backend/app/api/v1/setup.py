"""Мастер первого запуска и чек-лист «Настройка CRM» (scope-аудит §3 п. 9, §4)."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, cast

import structlog
from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import ContainerDep, client_ip, get_rbac, require
from app.api.health import get_readiness
from app.api.v1.auth import respond_with_session
from app.api.v1.system_status import collect_components
from app.domain.errors import AuthError, ValidationFailedError
from app.schemas.auth import TokenResponse
from app.schemas.setup import (
    CabinetCheckIn,
    CabinetCheckOut,
    CabinetUrlIn,
    CabinetUrlOut,
    ChecklistItem,
    ChecklistKey,
    SetupAdminRequest,
    SetupChecklist,
    SetupState,
)
from app.security.principal import Principal
from app.security.rbac import Rbac
from app.services import setup_checklist as checks
from app.services.auth import ClientInfo, Session
from app.services.readiness import ReadinessService

router = APIRouter(prefix="/api/v1/setup", tags=["setup"])
logger = structlog.get_logger(__name__)


async def _connector_set(resolve: Callable[[], Awaitable[Any]], name: str) -> bool:
    """Коннектор задан? Сбой чтения настроек не валит чек-лист: шаг «не готов», причина в логе."""
    try:
        return (await resolve()).connection is not None
    except Exception as exc:  # noqa: BLE001 — шаг чек-листа не должен ронять весь ответ
        logger.warning(
            "setup_checklist_connector_unavailable", connector=name, error=type(exc).__name__
        )
        return False


@router.get("/state", response_model=SetupState)
async def get_setup_state(container: ContainerDep) -> SetupState:
    """Публично: нужен ли мастер первого запуска (в CRM ещё нет активного администратора)
    и название компании для заголовка и экрана входа Платформы (задача «Н3»)."""
    service = container.setup_service
    needs = await service.needs_setup()
    if needs:
        await service.ensure_code()
    cfg = await container.settings_service.get()
    return SetupState(needs_setup=needs, company_name=cfg.operator.name.strip())


@router.post("/admin", response_model=TokenResponse)
async def create_first_admin(
    body: SetupAdminRequest,
    request: Request,
    response: Response,
    container: ContainerDep,
    rbac: Annotated[Rbac, Depends(get_rbac)],
) -> TokenResponse:
    """Публично, один раз: код из логов api (`setup_code_issued`) → первый админ и вход.

    Неверный код — 422 `setup_code_invalid`, истёкший — `setup_code_expired`, перебор —
    `setup_locked` (15 мин); админ уже есть — 409 `setup_done`. Ответ — как у `/auth/login`.
    """
    ip = client_ip(request)
    await container.setup_service.create_admin(
        body.code, body.email, body.full_name, body.password, ip
    )
    await rbac.safe_reload()  # правила личной строки нового администратора (`pr:<id>`)
    client = ClientInfo(ip=ip, user_agent=request.headers.get("user-agent"))
    session = await container.auth_service.login(body.email, body.password, client)
    if not isinstance(session, Session):  # у только что созданного администратора фактора нет
        raise AuthError("second factor is not expected for a new admin")
    return respond_with_session(response, session, container.settings)


@router.get("/checklist", response_model=SetupChecklist)
async def get_setup_checklist(
    principal: Annotated[Principal, Depends(require("settings", "write"))],
    container: ContainerDep,
    readiness: Annotated[ReadinessService, Depends(get_readiness)],
) -> SetupChecklist:
    """Чек-лист настройки для админа: что сделано и куда идти. Без платных вызовов моделей.

    Бот и модели — из тех же проверок, что «Состояние системы» (бот = принимает сообщения).
    Ключи `erp`, `mail`, `first_employee` (W13C-F1) — шаги чек-листа Платформы: коннектор ERP
    задан, задан SMTP, есть ещё один активный сотрудник.
    """
    cfg = await container.settings_service.get()
    components = await collect_components(container, readiness, datetime.now(UTC), probe_erp=False)
    models_ok, bot_running = checks.health_facts(components)
    erp_connected = await _connector_set(lambda: container.erp_connector.resolution(), "erp")
    mail_configured = await _connector_set(lambda: container.smtp_connector.resolution(), "smtp")
    async with container.session_factory() as session:
        saved = await checks.saved_settings(session)
        facts = checks.SetupFacts(
            company_saved="company" in saved,
            business_hours_saved="business_hours" in saved,
            models_ok=models_ok,
            bot_running=bot_running,
            channel_set=cfg.notifications.channel_id is not None,
            kb_indexed=await checks.kb_indexed(session),
            teammate_with_telegram=await checks.teammate_with_telegram(session, principal.user_id),
            lead_message_exists=await checks.lead_message_exists(session),
            erp_connected=erp_connected,
            mail_configured=mail_configured,
            colleague_exists=await checks.colleague_exists(session, principal.user_id),
            models_checked=checks.models_checked(components),
        )
    unchecked = checks.unchecked_keys(facts)
    items = [
        ChecklistItem(
            key=cast(ChecklistKey, key),
            done=done and key not in unchecked,
            link=checks.LINKS[key],
            unchecked=key in unchecked,
        )
        for key, done in checks.checklist(facts)
    ]
    return SetupChecklist(items=items, done=sum(i.done for i in items), total=len(items))


SettingsWriter = Annotated[Principal, Depends(require("settings", "write"))]


def _cabinet_out(address: Any) -> CabinetUrlOut:
    return CabinetUrlOut(url=address.url, source=address.source, env_url=address.env_url)


@router.get("/cabinet", response_model=CabinetUrlOut)
async def get_cabinet_url(_: SettingsWriter, container: ContainerDep) -> CabinetUrlOut:
    """Адрес кабинета клиента для мастера «Первый запуск» и «Подключений» (D17G-3)."""
    return _cabinet_out(await container.cabinet_url_service.address())


@router.put("/cabinet", response_model=CabinetUrlOut)
async def put_cabinet_url(
    body: CabinetUrlIn, who: SettingsWriter, container: ContainerDep
) -> CabinetUrlOut:
    """Сохранить адрес кабинета (меняется только `company.cabinet_url`); пусто — адрес из окружения.

    Не `http(s)://…` — 422 `validation_failed` с полем `url`."""
    try:
        address = await container.cabinet_url_service.save(body.url, who.user_id, who.actor)
    except ValueError as exc:
        raise ValidationFailedError(
            "нужен адрес вида https://cabinet.example.com", field="url"
        ) from exc
    return _cabinet_out(address)


@router.post("/cabinet/check", response_model=CabinetCheckOut)
async def check_cabinet_url(
    body: CabinetCheckIn, _: SettingsWriter, container: ContainerDep
) -> CabinetCheckOut:
    """Открывается ли кабинет: `GET <адрес>/health` с сервера CRM (5 с). Ответ кабинета наружу не
    отдаётся."""
    found = await container.cabinet_url_service.check(body.url)
    return CabinetCheckOut(result=found.result, url=found.url, status_code=found.status_code)
