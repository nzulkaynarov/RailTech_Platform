"""Первый запуск: администратор без сессии, чек-лист и своя компания (tag `setup`, 0.10.0).

BFF не решает: код первого запуска, пароль и «администратор уже есть» проверяет CRM, право на
создание компании — ERP. Здесь — вызовы, свод состояния шагов и открытие сессии Платформы под
созданным администратором теми же cookie, что при входе.
"""

from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request, Response, status

from app.api import setup_wizard
from app.client_ip import UNKNOWN
from app.clients import crm_setup
from app.clients.operator_brand import fetch_operator_logo
from app.cookies import set_session_cookies
from app.deps import (
    Authed,
    AuthServiceDep,
    LoginLimiterDep,
    PublicDep,
    SettingsDep,
    require,
)
from app.errors import PlatformError
from app.schemas import SessionOut, build_session
from app.schemas_setup import (
    SetupAdminIn,
    SetupCabinet,
    SetupCabinetCheck,
    SetupCabinetCheckIn,
    SetupCabinetIn,
    SetupChecklist,
    SetupCompanyCreated,
    SetupCompanyIn,
    SetupState,
)

router = APIRouter(tags=["setup"])
log = structlog.get_logger()

Admin = Annotated[Authed, Depends(require("admin", "full"))]

# Неверный или заблокированный код — перебор: попытка остаётся в лимите входа. Остальные отказы
# (слабый пароль, администратор уже есть, сбой CRM) лимит не расходуют.
_COUNTED = frozenset({"SETUP_CODE_INVALID", "SETUP_LOCKED"})


@router.get("/setup/state", response_model=SetupState, operation_id="getSetupState")
async def get_setup_state(request: Request, response: Response, public: PublicDep) -> SetupState:
    state = await public.setup_state.get(lambda: crm_setup.fetch_state(request.app.state.crm))
    response.headers["Cache-Control"] = "no-store"
    return SetupState(
        needs_admin=state.needs_setup, company_name=(state.company_name or "").strip() or None
    )


@router.get(
    "/setup/logo",
    response_class=Response,
    status_code=status.HTTP_200_OK,
    operation_id="getOperatorLogo",
)
async def get_operator_logo(settings: SettingsDep, public: PublicDep) -> Response:
    """Логотип своей компании для экрана входа и рейла (ДВ-3), без сессии.

    Нет логотипа — 204 без тела (не ошибка: Платформа спрашивает логотип на каждой странице,
    а 404 засоряет консоль), Платформа рисует буквы названия.
    """
    file = await public.logo.get(lambda: fetch_operator_logo(settings.erp_url))
    if file is None:
        return Response(
            status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "public, max-age=60"}
        )
    return Response(
        content=file.content,
        media_type=file.headers["content-type"].split(";")[0].strip(),
        headers={
            "Cache-Control": "public, max-age=600",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )


@router.post("/setup/admin", response_model=SessionOut, operation_id="createFirstAdmin")
async def create_first_admin(
    body: SetupAdminIn,
    request: Request,
    response: Response,
    service: AuthServiceDep,
    limiter: LoginLimiterDep,
    settings: SettingsDep,
    public: PublicDep,
) -> SessionOut:
    email = body.email.strip()
    ip: str = request.state.client_ip
    client_ip = None if ip == UNKNOWN else ip
    attempt = await limiter.check(ip, email)
    payload = {
        "code": body.code.get_secret_value(),
        "email": email,
        "full_name": body.name,
        "password": body.password.get_secret_value(),
    }
    refresh: str | None = None
    opened: tuple[str, Any] | None = None
    try:
        refresh = await crm_setup.create_admin(service.crm, payload, client_ip)
    except PlatformError as exc:
        late = (exc.body.details or {}).get("reason") == crm_setup.SETUP_DONE_LATE_REASON
        log.warning("setup_admin_failed", code=exc.body.code, status=exc.status_code, late=late)
        if not late:
            if exc.body.code not in _COUNTED:
                await limiter.refund(attempt)
            raise
        # Администратор создан, ответ CRM опоздал: входим теми же данными; не подошли (создал
        # кто-то другой) — «первый запуск выполнен, войдите».
        try:
            opened = await service.login_without_factor(
                email, body.password.get_secret_value(), client_ip
            )
        except PlatformError:
            # Неверный пароль после позднего ответа — обычная неудачная попытка: лимит расходуется.
            raise exc from None
    except Exception:
        await limiter.refund(attempt)
        raise
    finally:
        public.setup_state.drop()  # создан администратор или нет — спросим CRM заново
    # CRM после создания вошла сама и выдала refresh-токен; сессию Платформы открывает обычный
    # вход (роли, доступ к ERP), поэтому токен CRM не нужен и не должен висеть.
    if opened is None:
        if refresh:
            await service.crm.logout(refresh)
        try:
            opened = await service.login_without_factor(
                email, body.password.get_secret_value(), client_ip
            )
        except BaseException:
            await limiter.refund(attempt)
            raise
    sid, data = opened
    await limiter.succeeded(attempt)
    log.info("setup_admin_created", user_id=data.user_id)
    set_session_cookies(
        response,
        sid=sid,
        csrf=data.csrf,
        max_age=settings.session_ttl_hours * 3600,
        secure=settings.cookie_secure,
    )
    return build_session(data)


@router.get(
    "/setup/checklist",
    response_model=SetupChecklist,
    # у человека без должности ключа `position` нет вовсе (схема `RefusalPerson`)
    response_model_exclude_unset=True,
    operation_id="getSetupChecklist",
)
async def get_setup_checklist(
    authed: Admin, response: Response, public: PublicDep
) -> SetupChecklist:
    response.headers["Cache-Control"] = "no-store"
    facts = await crm_setup.build_checklist(authed.call, public.erp_setup_status)
    return SetupChecklist(
        steps=facts.steps,
        done=sum(1 for s in facts.steps if s.state == "done"),
        total=len(facts.steps),
        company=facts.company,
        company_blocker=facts.company_blocker,
        wizard=await setup_wizard.build_wizard(authed, facts),
    )


@router.post(
    "/setup/company",
    response_model=SetupCompanyCreated,
    status_code=status.HTTP_201_CREATED,
    operation_id="createOwnCompany",
)
async def create_own_company(body: SetupCompanyIn, authed: Admin) -> SetupCompanyCreated:
    payload: dict[str, Any] = {"name": body.name}
    for field in ("inn", "legal_address", "phone", "email"):
        value = getattr(body, field)
        if value is not None and value.strip():
            payload[field] = value.strip()
    created = await crm_setup.create_company(authed.call, payload)
    return SetupCompanyCreated(id=created.id, name=created.name)


# --- адрес кабинета клиента (D17G-3): мастер «Первый запуск» и «Подключения» ---------------------


@router.get("/setup/cabinet", response_model=SetupCabinet, operation_id="getSetupCabinet")
async def get_setup_cabinet(authed: Admin, response: Response) -> SetupCabinet:
    response.headers["Cache-Control"] = "no-store"
    return await crm_setup.get_cabinet(authed.call)


@router.put("/setup/cabinet", response_model=SetupCabinet, operation_id="saveSetupCabinet")
async def save_setup_cabinet(body: SetupCabinetIn, authed: Admin) -> SetupCabinet:
    return await crm_setup.save_cabinet(authed.call, body.url)


@router.post(
    "/setup/cabinet/check", response_model=SetupCabinetCheck, operation_id="checkSetupCabinet"
)
async def check_setup_cabinet(body: SetupCabinetCheckIn, authed: Admin) -> SetupCabinetCheck:
    return await crm_setup.check_cabinet(authed.call, body.url)
