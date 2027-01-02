"""Пользователи (admin): создание с временным паролем, роли, деактивация, сброс пароля."""

from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import ContainerDep, get_rbac, require
from app.api.v1.integrations import queued_out
from app.domain.staff_access_notice import NoticeKind
from app.domain.staff_notify import TG_REASONS
from app.domain.staff_positions import display as display_position
from app.schemas.auth import (
    AccessMailOut,
    PasswordReset,
    PlatformRoleRef,
    PositionNames,
    SecondFactorResetRequest,
    TelegramCheckOut,
    TelegramSignalState,
    TgRefusalReason,
    UserCreate,
    UserCreated,
    UserOut,
    UserUpdate,
)
from app.schemas.integrations import EmailQueuedOut
from app.schemas.platform_roles import AccessLevel
from app.schemas.staff_positions import PositionLinkIn, PositionLinkOut, UnlistedPositionOut
from app.schemas.user_access import PersonalAccessOut, UserAccessIn, UserAccessOut
from app.security import audit
from app.security.principal import Principal
from app.security.rbac import Rbac
from app.services import mail_delivery
from app.services.staff_access_notice import StaffAccessNotice
from app.services.staff_notifier import StaffNotifier
from app.services.user_views import UserPatch, UserView

router = APIRouter(prefix="/api/v1/users", tags=["users"])

StepUpHeader = Annotated[
    str | None, Header()
]  # `X-Step-Up-Token`: свежий код второго фактора (ДВ-4б)

Reader = Annotated[Principal, Depends(require("users", "read"))]
Writer = Annotated[Principal, Depends(require("users", "write"))]


async def _hands_out_sign_in(
    user_id: int,
    who: Writer,
    container: ContainerDep,
    x_step_up_token: StepUpHeader = None,
) -> Principal:
    """Действие выдаёт чужое средство входа: сперва правило уровня («не выше своего»), затем свежий
    код второго фактора (`X-Step-Up-Token`), как у правки прав."""
    await container.user_service.ensure_manageable(who.actor, user_id)
    await container.second_factor_service.require_step_up(who.user_id, x_step_up_token)
    return who


ProvenWriter = Annotated[Principal, Depends(_hands_out_sign_in)]


async def _tell(
    container: ContainerDep,
    who: Principal,
    user_id: int,
    kind: NoticeKind,
    deputy: int | None = None,
) -> None:
    """Уведомление самому сотруднику; сбой доставки не отменяет уже сделанное."""
    notice = StaffAccessNotice(
        container.session_factory, container.mail_service, container.telegram_bot
    )
    await notice.send(who.user_id, user_id, kind, deputy_id=deputy)


def _reason(code: str | None) -> TgRefusalReason | None:
    """Код причины отказа Telegram из базы -> значение контракта (неизвестный код — `other`)."""
    if code is None:
        return None
    return cast(TgRefusalReason, code) if code in TG_REASONS else "other"


async def _reader_language(container: ContainerDep, who: Principal) -> str:
    return (await container.user_service.get(who.user_id)).language


def to_out(view: UserView, lang: str | None = None) -> UserOut:
    """`lang` — язык читающего: выбранная должность отдаётся её названием на этом языке."""
    return UserOut(
        id=view.id,
        email=view.email,
        full_name=view.full_name,
        roles=view.roles,
        is_active=view.is_active,
        tg_user_id=view.tg_user_id,
        must_change_password=view.must_change_password,
        ui_mode=view.ui_mode,
        notify_system=view.notify_system,
        notify_leads=view.notify_leads,
        notify_decisions=view.notify_decisions,
        notify_tasks=view.notify_tasks,
        tg_dm_failed_at=view.tg_dm_failed_at,
        tg_dm_failed_reason=_reason(view.tg_dm_failed_reason),
        platform_access=view.platform_access,
        erp_role_codes=view.erp_role_codes,
        platform_role_ids=view.platform_role_ids,
        platform_role_refs=[
            PlatformRoleRef(
                id=r.id,
                name=r.name,
                system=r.system,
                code=r.code,
            )
            for r in view.platform_role_refs
        ],
        is_platform_owner=view.is_platform_owner,
        applied_set_id=view.applied_set_id,
        position=display_position(view.position, view.position_names, lang),
        position_code=view.position_code,
        position_names=PositionNames(**view.position_names) if view.position_names else None,
        is_service=view.is_service,
        language=view.language,
        erp_sync=view.erp_sync,
        erp_sync_error=view.erp_sync_error,
        phone=view.phone,
        timezone=view.timezone,
        show_test=view.show_test,
        tg_username=view.tg_username,
        avatar_version=view.avatar_version,
        deputy_user_id=view.deputy_user_id,
        deputy_from=view.deputy_from,
        deputy_to=view.deputy_to,
        onboarding_done=view.onboarding_done,
        can_manage=view.can_manage,
        personal_access=(
            None
            if view.personal_access is None
            else PersonalAccessOut(
                access=cast(dict[str, AccessLevel], view.personal_access.access),
                restricted_fields=view.personal_access.restricted_fields,
                version=view.personal_access.version,
            )
        ),
        derived_access=(
            None
            if view.derived_access is None
            else PersonalAccessOut(
                access=cast(dict[str, AccessLevel], view.derived_access.access),
                restricted_fields=view.derived_access.restricted_fields,
                version=view.derived_access.version,
            )
        ),
        derived_access_refusal=cast(
            Literal["admin", "erp_roles"] | None, view.derived_access_refusal
        ),
        derived_adds=cast(
            list[Literal["files_upload", "people_read", "documents_read", "kb_read"]],
            view.derived_adds,
        ),
    )


@router.get("", response_model=list[UserOut])
async def list_users(who: Reader, container: ContainerDep) -> list[UserOut]:
    views = await container.user_service.list_all(who.actor)
    lang = next((v.language for v in views if v.id == who.user_id), "ru")
    return await _with_access_mail(container, [to_out(v, lang) for v in views])


async def _with_access_mail(container: ContainerDep, users: list[UserOut]) -> list[UserOut]:
    """SEND-TRUE-1: the state of the sign-in link letter an employee still waits for."""
    async with container.session_factory() as session:
        letters = await mail_delivery.access_letters(session, [u.id for u in users])
    for user in users:
        letter = letters.get(user.id)
        if letter is not None:
            user.access_mail = AccessMailOut.model_validate(
                {
                    "kind": letter.kind,
                    "state": letter.delivery.state,
                    "reason": letter.delivery.reason,
                    "link_expired": letter.link_expired,
                }
            )
    return users


@router.get("/positions/unlisted", response_model=list[UnlistedPositionOut])
async def unlisted_positions(_: Reader, container: ContainerDep) -> list[UnlistedPositionOut]:
    """Очередь «не из справочника» (DM-POSITIONS-1): тексты должностей без кода и число сотрудников.

    Для экрана «Справочники → Должности»: данных о сотрудниках в ERP нет, очередь собирает BFF."""
    rows = await container.user_positions.unlisted()
    return [UnlistedPositionOut(text=r.text, count=r.count) for r in rows]


@router.post("/positions/link", response_model=PositionLinkOut)
async def link_positions(
    body: PositionLinkIn, who: Writer, container: ContainerDep
) -> PositionLinkOut:
    """Привязать всех сотрудников с этим текстом к должности из справочника.

    Права и правило «не выше своего уровня» — как у правки карточки: выше уровня правящего
    не привязываем, их число — в `skipped`. Неизвестный код — 422 `position_unknown`."""
    result = await container.user_positions.bind(who.actor, body.text, body.code)
    return PositionLinkOut(bound=result.bound, skipped=result.skipped)


@router.get("/telegram-signal", response_model=TelegramSignalState)
async def telegram_signal(_: Reader, container: ContainerDep) -> TelegramSignalState:
    """Куда идёт сигнал о новом запросе с сайта: одному ответственному. `no_responsible` — ни в
    «Первом контакте», ни в «Продажах» нет человека, который может принять запрос (сигнал получает
    владелец платформы), `responsible_invited` — потому что названный там сотрудник ещё не вошёл;
    `web_lead_reaches_nobody` — получателя нет вовсе или у него нет
    работающего Telegram (письмо и колокольчик при этом сигнал доносят)."""
    state = await StaffNotifier(
        container.session_factory, await container.telegram_bot()
    ).web_lead_signal_state()
    return TelegramSignalState(
        web_lead_reaches_nobody=state.reaches_nobody,
        recipients=state.recipients,
        in_telegram=state.in_telegram,
        no_responsible=state.no_responsible,
        responsible_invited=state.responsible_invited,
    )


@router.post("", response_model=UserCreated, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate,
    who: Writer,
    container: ContainerDep,
    rbac: Annotated[Rbac, Depends(get_rbac)],
    x_step_up_token: StepUpHeader = None,
) -> UserCreated:
    """Новый сотрудник. Роль при создании — выдача роли: нужен свежий код (`X-Step-Up-Token`);
    роль выше своего уровня — 403 `grant_exceeds_own` (ADR-0033 п. 6)."""
    if body.platform_role_ids or body.roles:
        await container.second_factor_service.require_step_up(who.user_id, x_step_up_token)
    view, password = await container.user_service.create(
        who.actor,
        body.email,
        body.full_name,
        body.roles or [],
        platform_role_ids=body.platform_role_ids,
        position=body.position,
        position_code=body.position_code,
    )
    if body.platform_role_ids:
        await rbac.safe_reload()  # правила личной строки (`pr:<id>`) новые
    return UserCreated(
        user=to_out(view, await _reader_language(container, who)), temporary_password=password
    )


@router.get("/{user_id}", response_model=UserOut)
async def get_user(user_id: int, who: Reader, container: ContainerDep) -> UserOut:
    lang = await _reader_language(container, who)
    out = to_out(await container.user_service.get(user_id, who.actor), lang)
    return (await _with_access_mail(container, [out]))[0]


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    body: UserUpdate,
    who: Writer,
    container: ContainerDep,
    rbac: Annotated[Rbac, Depends(get_rbac)],
    x_step_up_token: StepUpHeader = None,
) -> UserOut:
    """Изменить пользователя. Роли Платформы — полный набор `platform_role_ids`; пустой набор —
    422 `roles_required` (R3-D-1: закрыть доступ — `is_active = false`); снять последнего
    администратора или директора — 409 `last_admin` / `last_director`. Выдать выше своего уровня по
    любому разделу или править сотрудника выше своего (невладелец) нельзя — 403 `grant_exceeds_own`
    с `details.sections` / `details.fields` (ADR-0033 п. 6). Выдача роли (появилась роль,
    которой не было) требует свежий код второго фактора в `X-Step-Up-Token` (ДВ-4б), иначе 403
    `step_up_required`."""
    patch = UserPatch(
        full_name=body.full_name,
        roles=list(body.roles) if body.roles is not None else None,
        is_active=body.is_active,
        tg_user_id=body.tg_user_id,
        clear_tg_user_id=body.clear_tg_user_id,
        transfer_to_user_id=body.transfer_to_user_id,
        platform_access=body.platform_access,
        erp_role_codes=body.erp_role_codes,
        platform_role_ids=body.platform_role_ids,
        position=body.position,
        position_code=body.position_code,
        language=body.language,
        is_service=body.is_service,
    )

    async def step_up() -> None:
        await container.second_factor_service.require_step_up(who.user_id, x_step_up_token)

    # Замещение — те же правила и журнал (`user.deputy_set` / `user.deputy_cleared`), что у профиля,
    # но от имени администратора: сотрудник болен или не вошёл, а его задачи стоят. Заместитель
    # действует от имени сотрудника: чужую карточку выше своего уровня невладелец не правит, и
    # проверка идёт до любой записи (замещение пишется отдельной транзакцией).
    sets_deputy = bool(body.deputy_user_id is not None and body.deputy_from and body.deputy_to)
    if body.clear_deputy or sets_deputy:
        await container.user_service.ensure_manageable(who.actor, user_id)
    if sets_deputy and user_id != who.user_id:
        await step_up()  # заместитель действует от имени сотрудника
    reenables = body.is_active is True and not (await container.user_service.get(user_id)).is_active
    out: UserOut | None = None
    if patch != UserPatch():
        lang = await _reader_language(container, who)
        out = to_out(
            await container.user_service.update(who.actor, user_id, patch, step_up=step_up), lang
        )
        if patch.platform_role_ids is not None:
            await rbac.safe_reload()  # правила личной строки перезаписаны (как у роли)
    if reenables:
        await _tell(container, who, user_id, "enabled")
    if body.clear_deputy:
        await container.staff_deputy.clear(who.actor, user_id)
    elif sets_deputy and body.deputy_user_id and body.deputy_from and body.deputy_to:
        await container.staff_deputy.set(
            who.actor, user_id, body.deputy_user_id, body.deputy_from, body.deputy_to
        )
        await _tell(container, who, user_id, "deputy", body.deputy_user_id)
    if out is None or body.clear_deputy or sets_deputy:
        out = to_out(
            await container.user_service.get(user_id), await _reader_language(container, who)
        )
    return out


@router.put("/{user_id}/access", response_model=UserAccessOut)
async def set_user_access(
    user_id: int,
    body: UserAccessIn,
    who: Writer,
    container: ContainerDep,
    rbac: Annotated[Rbac, Depends(get_rbac)],
    x_step_up_token: StepUpHeader = None,
) -> UserAccessOut:
    """Записать личную строку прав сотрудника: матрица разделов и поля целиком (ADR-0033 п. 2, 6).

    Выдача — по правилу «не выше своего уровня»: владелец платформы выдаёт любое, держатель
    «вести сотрудников» — только разделы и поля, которые у него самого на уровне не ниже,
    невладелец не правит владельца и человека выше себя — 403 `grant_exceeds_own`. Любое
    повышение требует свежий код второго фактора в `X-Step-Up-Token` (иначе 403
    `step_up_required`), понижение — нет; заведение строки — само изменение прав (у строки базовые
    роли CRM права не дают), второй фактор нужен всегда. Устаревшая версия — 409
    `access_version_conflict`;
    оставить компанию без владельца платформы или директора — 409 `last_admin` /
    `last_director`. Нет личной строки — запись заводит её в той же транзакции из ролей
    сотрудника (набор, без набора — базовые роли CRM) и применяет матрицу со всеми проверками;
    клиент в этом случае присылает `version` 0 (или не присылает). Права, которые матрица не
    вмещает (базовая роль `admin` CRM, выбранные роли ERP), строкой не отнимаются: 409
    `access_not_derivable`, `details.reason` — `admin` или `erp_roles`, права меняют набором
    ролей. Набор, которым строка была заполнена, не сбрасывается."""

    async def step_up() -> None:
        await container.second_factor_service.require_step_up(who.user_id, x_step_up_token)

    written = await container.user_access_service.write(
        who.actor,
        user_id,
        access=body.access,
        restricted_fields=body.restricted_fields,
        version=body.version,
        step_up=step_up,
    )
    await rbac.safe_reload()  # правила личной строки (`pr:<id>`) перезаписаны
    return UserAccessOut(
        user_id=written.user_id,
        access=cast(dict[str, AccessLevel], written.access),
        restricted_fields=written.restricted_fields,
        version=written.version,
        applied_set_id=written.applied_set_id,
        is_platform_owner=written.is_platform_owner,
    )


@router.post("/{user_id}/telegram-check", response_model=TelegramCheckOut)
async def telegram_check(user_id: int, who: Writer, container: ContainerDep) -> TelegramCheckOut:
    """«Проверить ещё раз»: проверочное сообщение сотруднику; результат — доставлено или причина.
    Отказ ставит метку «Telegram: не доходит» с причиной, доставка её снимает."""
    await container.user_service.get(user_id)  # нет такого — 404
    notifier = StaffNotifier(container.session_factory, await container.telegram_bot())
    result = await notifier.check_delivery(user_id)
    async with container.session_factory() as session, session.begin():
        await audit.record(
            session,
            who.actor,
            "user.telegram_check",
            "user",
            user_id,
            after={"delivered": result.delivered, "reason": result.reason},
        )
    return TelegramCheckOut.model_validate(
        {"delivered": result.delivered, "reason": result.reason, "checked_at": result.checked_at}
    )


@router.post("/{user_id}/erp-sync", response_model=UserOut)
async def erp_sync(user_id: int, who: Writer, container: ContainerDep) -> UserOut:
    """Повторить синхронизацию доступа с ERP (СЦ-8): активному с доступом — выдача, иначе отзыв
    сессий. Задача идёт в очередь; итог — в `erp_sync` (`pending` → `ok` | `error`)."""
    return to_out(await container.user_service.erp_resync(who.actor, user_id))


@router.post("/{user_id}/reset-password", response_model=PasswordReset)
async def reset_password(user_id: int, who: ProvenWriter, container: ContainerDep) -> PasswordReset:
    """Временный пароль на экране. Свежий код (`X-Step-Up-Token`), иначе 403 `step_up_required`."""
    password = await container.user_service.reset_password(who.actor, user_id)
    await _tell(container, who, user_id, "temporary_password")
    return PasswordReset(temporary_password=password)


@router.post("/{user_id}/invite", response_model=EmailQueuedOut)
async def invite_user(user_id: int, who: ProvenWriter, container: ContainerDep) -> EmailQueuedOut:
    """Пригласить по почте (ДВ-7): письмо с одноразовой ссылкой «Задайте пароль» (72 ч), без пароля.

    Прежний пароль и сессии закрываются, статус — «Приглашён». Без коннектора — 409
    `smtp_not_configured`, ничего не меняется (выдайте временный пароль на экране); без
    `SECRETS_KEY` — 409 `secrets_key_missing`; больше 3 ссылок в час на сотрудника — 429.
    Итог доставки — в журнале писем. Нужен свежий код (`X-Step-Up-Token`).
    """
    queued = await container.user_invites.invite(who.actor, user_id)
    await _tell(container, who, user_id, "invite")
    return queued_out(queued)


@router.post("/{user_id}/reset-password/email", response_model=EmailQueuedOut)
async def reset_password_by_email(
    user_id: int, who: ProvenWriter, container: ContainerDep
) -> EmailQueuedOut:
    """Сбросить пароль по почте (ДВ-7): письмо с одноразовой ссылкой на 1 час, пароля в письме нет.

    Прежний пароль закрывается, сессии завершаются. Без коннектора — 409 `smtp_not_configured`,
    пароль не меняется; больше 3 ссылок в час на сотрудника — 429. Нужен свежий код.
    """
    queued = await container.user_invites.reset_password_email(who.actor, user_id)
    await _tell(container, who, user_id, "reset_link")
    return queued_out(queued)


@router.post("/{user_id}/second-factor/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_second_factor(
    user_id: int, body: SecondFactorResetRequest, who: ProvenWriter, container: ContainerDep
) -> Response:
    """Сбросить второй фактор сотруднику (потерян телефон; ДВ-4б): причина — в журнал, его сессии
    закрываются, при следующем входе он настраивает фактор заново. Себе — 409
    `second_factor_self_reset`; фактор не включён — 422 `second_factor_not_enabled`. Нужен свежий
    код самого администратора."""
    await container.second_factor_service.reset(who.actor, user_id, body.reason)
    await _tell(container, who, user_id, "second_factor")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
