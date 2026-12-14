"""Профиль текущего пользователя и матрица прав для фронта (SPEC §10.3)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app.api.avatar_upload import read_avatar
from app.api.deps import ContainerDep, PrincipalDep, get_rbac
from app.api.v1.users import to_out
from app.container import Container
from app.domain.errors import PasswordChangeRequiredError, ValidationFailedError
from app.schemas.auth import (
    CalendarLinkOut,
    CoveredOut,
    DeputyCandidate,
    DeputyIn,
    MeOut,
    MePatch,
    PermissionsResponse,
    PlatformRoleGrantRef,
    SecondFactorCodeRequest,
    SecondFactorEnabledResponse,
    SecondFactorSetupRequest,
    SecondFactorSetupResponse,
    SecondFactorStatusResponse,
    StepUpResponse,
    TelegramLinkOut,
)
from app.schemas.leads import ActionResult
from app.security.principal import Principal
from app.security.rbac import Rbac
from app.services.staff_notifier import StaffNotifier
from app.services.user_platform import ADMIN_CODE
from app.services.user_views import UserView

router = APIRouter(prefix="/api/v1/me", tags=["me"])


async def _settled(principal: PrincipalDep) -> Principal:
    """Профильные действия — после смены временного пароля."""
    if principal.must_change_password:
        raise PasswordChangeRequiredError("change the temporary password first")
    return principal


Settled = Annotated[Principal, Depends(_settled)]


async def _me_out(view: UserView, container: Container) -> MeOut:
    base = to_out(view, view.language).model_dump(exclude={"platform_role_refs"})
    # Права человека — его личная строка (ADR-0033 п. 2), не наборы: BFF режет поля и пускает
    # по этим матрицам. Наборы остаются именами; матрица строки лежит на первой записи.
    personal = view.personal_access
    refs = [
        PlatformRoleGrantRef(
            id=r.id,
            name=r.name,
            system=r.system,
            code=r.code,
            access=(dict(personal.access) if i == 0 else {}) if personal else dict(r.access),
            restricted_fields=(
                (list(personal.restricted_fields) if i == 0 else [])
                if personal
                else list(r.restricted_fields)
            ),
            grants_owner=r.system and r.code == ADMIN_CODE,
        )
        for i, r in enumerate(view.platform_role_refs)
    ]
    if personal is not None and not refs:
        refs = [
            PlatformRoleGrantRef(
                id=0,
                name="",
                system=False,
                code=None,
                access=dict(personal.access),
                restricted_fields=list(personal.restricted_fields),
                grants_owner=False,
            )
        ]
    return MeOut(
        **base,
        platform_role_refs=refs,
        deputy_name=await container.staff_deputy.deputy_name(view.deputy_user_id),
        handles_leads=view.handles_leads,
        whats_new_shown=view.whats_new_shown,
        whats_new_read=view.whats_new_read,
    )


@router.get("", response_model=MeOut)
async def me(principal: PrincipalDep, container: ContainerDep) -> MeOut:
    return await _me_out(await container.user_service.get(principal.user_id), container)


@router.patch("", response_model=MeOut)
async def update_me(body: MePatch, principal: Settled, container: ContainerDep) -> MeOut:
    """Атомарно: всё тело проверяется до первого изменения, иначе 422 и ничего не сохранено."""
    svc = container.user_service
    profile = {
        k: getattr(body, k)
        for k in ("full_name", "phone", "timezone", "email_signature")
        if getattr(body, k) is not None
    }
    if body.ui_mode == "admin" and "admin" not in principal.roles:
        raise ValidationFailedError("admin mode requires the admin role", field="ui_mode")
    if profile:
        container.staff_profile.validate(**profile)
    view = await svc.get(principal.user_id)
    if body.ui_mode is not None:
        view = await svc.set_ui_mode(principal.actor, principal.user_id, body.ui_mode)
    if body.language is not None:
        view = await svc.set_language(principal.actor, principal.user_id, body.language)
    if any(
        v is not None
        for v in (body.notify_system, body.notify_leads, body.notify_decisions, body.notify_tasks)
    ):
        view = await svc.set_notify(
            principal.actor,
            principal.user_id,
            system=body.notify_system,
            leads=body.notify_leads,
            decisions=body.notify_decisions,
            tasks=body.notify_tasks,
        )
    if body.show_test is not None:
        view = await svc.set_show_test(principal.actor, principal.user_id, body.show_test)
    if body.onboarding_done:
        view = await svc.set_onboarding_done(principal.actor, principal.user_id)
    if body.whats_new_shown is not None or body.whats_new_read is not None:
        view = await svc.set_whats_new(
            principal.user_id, shown=body.whats_new_shown, read=body.whats_new_read
        )
    if profile:
        # Только свой профиль: `user_id` — из токена, должность и роли в тело не принимаются.
        view = await container.staff_profile.update(principal.actor, principal.user_id, **profile)
    return await _me_out(view, container)


@router.put(
    "/avatar",
    response_model=MeOut,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["avatar"],
                        "properties": {"avatar": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def put_avatar(request: Request, principal: Settled, container: ContainerDep) -> MeOut:
    """Фото профиля (клиент уже обрезал по кругу): PNG/JPEG/WebP до 1 МБ, тип — по содержимому.

    Тело читается потоком с отсечкой: больше 1 МБ + запас на multipart — 413 `payload_too_large`."""
    data, content_type = await read_avatar(request)
    view = await container.staff_profile.set_avatar(
        principal.actor, principal.user_id, data, content_type
    )
    return await _me_out(view, container)


@router.delete("/avatar", response_model=MeOut)
async def delete_avatar(principal: Settled, container: ContainerDep) -> MeOut:
    view = await container.staff_profile.remove_avatar(principal.actor, principal.user_id)
    return await _me_out(view, container)


@router.post("/telegram-link", response_model=TelegramLinkOut)
async def telegram_link(principal: Settled, container: ContainerDep) -> TelegramLinkOut:
    """Ссылка `t.me/<бот>?start=staff_<код>` на 10 минут; прежняя ссылка перестаёт работать."""
    ticket = await container.staff_telegram_link.begin(principal.user_id)
    return TelegramLinkOut(url=ticket.url, expires_at=ticket.expires_at)


@router.delete("/telegram-link", response_model=MeOut)
async def telegram_unlink(principal: Settled, container: ContainerDep) -> MeOut:
    await container.staff_telegram_link.unlink(principal.actor, principal.user_id)
    return await _me_out(await container.user_service.get(principal.user_id), container)


@router.get("/deputy-candidates", response_model=list[DeputyCandidate])
async def deputy_candidates(principal: Settled, container: ContainerDep) -> list[DeputyCandidate]:
    items = await container.staff_deputy.candidates(principal.user_id)
    return [DeputyCandidate(id=c.id, full_name=c.full_name, position=c.position) for c in items]


@router.put("/deputy", response_model=MeOut)
async def put_deputy(body: DeputyIn, principal: Settled, container: ContainerDep) -> MeOut:
    await container.staff_deputy.set(
        principal.actor, principal.user_id, body.deputy_user_id, body.date_from, body.date_to
    )
    return await _me_out(await container.user_service.get(principal.user_id), container)


@router.delete("/deputy", response_model=MeOut)
async def delete_deputy(principal: Settled, container: ContainerDep) -> MeOut:
    await container.staff_deputy.clear(principal.actor, principal.user_id)
    return await _me_out(await container.user_service.get(principal.user_id), container)


@router.get("/covering", response_model=list[CoveredOut])
async def covering(principal: Settled, container: ContainerDep) -> list[CoveredOut]:
    """За кого этот сотрудник сегодня заместитель: BFF добавляет их очередь в «Мою очередь»."""
    items = await container.staff_deputy.covering(principal.user_id)
    return [
        CoveredOut(
            user_id=c.user_id, full_name=c.full_name, date_from=c.date_from, date_to=c.date_to
        )
        for c in items
    ]


@router.post("/test-notification", response_model=ActionResult)
async def test_notification(principal: PrincipalDep, container: ContainerDep) -> ActionResult:
    """«Проверить доставку»: личное сообщение от бота себе; отказ Telegram → 409 с его текстом."""
    notifier = StaffNotifier(container.session_factory, await container.telegram_bot())
    await notifier.test_message(principal.user_id)
    return ActionResult()


@router.get("/permissions", response_model=PermissionsResponse)
async def permissions(
    principal: PrincipalDep, rbac: Annotated[Rbac, Depends(get_rbac)]
) -> PermissionsResponse:
    """Только для скрытия UI; истина — проверки на каждом эндпоинте."""
    matrix = rbac.permissions(principal.rbac_roles, principal.platform_role_ids)
    if principal.must_change_password:
        matrix = {r: dict.fromkeys(actions, False) for r, actions in matrix.items()}
    return PermissionsResponse(roles=list(principal.roles), permissions=matrix)


# --- второй фактор (ДВ-4) ---------------------------------------------------------------------


@router.get("/second-factor", response_model=SecondFactorStatusResponse)
async def second_factor_status(
    principal: Settled, container: ContainerDep
) -> SecondFactorStatusResponse:
    found = await container.second_factor_service.status(principal.user_id)
    return SecondFactorStatusResponse(
        enabled=found.enabled,
        enabled_at=found.enabled_at,
        backup_codes_left=found.backup_codes_left,
        required=found.required,
    )


@router.post("/second-factor/setup", response_model=SecondFactorSetupResponse)
async def second_factor_setup(
    principal: Settled, container: ContainerDep, body: SecondFactorSetupRequest | None = None
) -> SecondFactorSetupResponse:
    """Секрет для приложения-аутентификатора (и адрес для QR); включает фактор `enable` с кодом."""
    setup = await container.second_factor_service.setup(
        principal.actor, principal.user_id, body.issuer if body else ""
    )
    return SecondFactorSetupResponse(secret=setup.secret, otpauth_uri=setup.otpauth_uri)


@router.post("/second-factor/enable", response_model=SecondFactorEnabledResponse)
async def second_factor_enable(
    body: SecondFactorCodeRequest, principal: Settled, container: ContainerDep
) -> SecondFactorEnabledResponse:
    """Код из приложения включает фактор; резервные коды — в ответе, один раз."""
    codes = await container.second_factor_service.enable(
        principal.actor, principal.user_id, body.code
    )
    return SecondFactorEnabledResponse(backup_codes=codes)


@router.post("/second-factor/disable", status_code=204)
async def second_factor_disable(
    body: SecondFactorCodeRequest, principal: Settled, container: ContainerDep
) -> None:
    """Выключить — кодом из приложения или резервным; код в теле и есть «свежий код» (ДВ-4б).
    Держателю разделов с деньгами и доступом отключить нельзя: 409 `second_factor_required`."""
    await container.second_factor_service.disable(principal.actor, principal.user_id, body.code)


@router.post("/calendar-link", response_model=CalendarLinkOut)
async def calendar_link_issue(principal: Settled, container: ContainerDep) -> CalendarLinkOut:
    """Выдать (или заменить) секретный токен личного календаря: виден один раз, прежний
    перестаёт действовать. Ссылку из токена собирает Платформа."""
    issued = await container.calendar_link_service.issue(principal.actor, principal.user_id)
    return CalendarLinkOut(token=issued.token, issued_at=issued.issued_at)


@router.post("/second-factor/step-up", response_model=StepUpResponse)
async def second_factor_step_up(
    body: SecondFactorCodeRequest, principal: Settled, container: ContainerDep
) -> StepUpResponse:
    """«Свежий код» (ДВ-4б): верный код приложения или резервный — токен на 5 минут. Его фронт
    шлёт заголовком `X-Step-Up-Token` на чувствительных действиях (выдача роли, подтверждение
    новых банковских реквизитов). Фактор не настроен — 403 `step_up_required`,
    `reason = second_factor_not_enrolled`."""
    issued = await container.second_factor_service.step_up(
        principal.actor, principal.user_id, body.code
    )
    return StepUpResponse(token=issued.token, expires_in=issued.expires_in)


@router.post("/second-factor/step-up/check", status_code=204)
async def second_factor_step_up_check(
    principal: Settled,
    container: ContainerDep,
    x_step_up_token: Annotated[str | None, Header()] = None,
) -> None:
    """Проверка токена «свежего кода» для BFF перед действием в другой системе (подтверждение
    банковских реквизитов в ERP): 204 или 403 `step_up_required`."""
    await container.second_factor_service.require_step_up(principal.user_id, x_step_up_token)
