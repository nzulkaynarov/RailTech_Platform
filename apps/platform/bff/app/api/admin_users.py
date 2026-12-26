"""Admin · Оргструктура: сотрудники, выдача ролей, отключение, приглашение (контракт: tag `admin`).

BFF не решает: роли Платформы — данные CRM (`platform_role_ids`, R-1), CRM же вычисляет права в CRM
и ERP и ставит провижининг; инварианты «последний администратор / директор» и «лиды в работе» —
тоже CRM (409 -> `LAST_ADMIN`, `LAST_DIRECTOR`, `CONFLICT`). Пустой набор ролей BFF отклоняет сам
(422 `ROLES_REQUIRED`, 0.6.0) — это проверка формы запроса, а не решение. Доступ — раздел `admin`
каталога: чтение — список и карточки, полный — изменения.
"""

import contextlib
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.clients.crm_users import CrmUsers, roles_required
from app.deps import Authed, StepUpDep, require
from app.errors import PlatformError
from app.schemas_admin import (
    Employee,
    EmployeeInvite,
    EmployeeList,
    EmployeeStatus,
    EmployeeUpdate,
    TelegramCheckResult,
    WebLeadSignalState,
    to_employee,
)
from app.schemas_integrations import MailQueued
from app.schemas_profile import SecondFactorResetIn
from app.session import SessionData

router = APIRouter(tags=["admin"])

Reader = Annotated[Authed, Depends(require("admin", "read"))]
Writer = Annotated[Authed, Depends(require("admin", "full"))]
# Номер без ведущих нулей: «07» и «007» — не тот же адрес, что «7», и «это я» их не пропустит.
EmployeeId = Annotated[str, Path(pattern=r"^[1-9][0-9]*$")]


def _is_self(employee_id: str, authed: Authed) -> bool:
    """Сотрудник из адреса — сам работающий: сравнение числом, а не строкой."""
    return int(employee_id) == int(authed.data.user_id)


INVITE_CRM_UNAVAILABLE = "Сотрудник добавлен, но приглашение не отправлено. Повторите позже."
RESEND_CRM_UNAVAILABLE = "Приглашение не отправлено. Повторите позже."
INVITE_NOT_SENT = (
    "Сотрудник добавлен, но письмо не отправлено: "
    "проверьте подключение почты в Настройках · Подключениях."
)


def _expire_profile(data: SessionData) -> None:
    data.profile_checked_at = 0.0


def _users(authed: Authed) -> CrmUsers:
    return CrmUsers(authed.call)


async def _employee(authed: Authed, user: dict[str, Any]) -> Employee:
    """Сотрудник для ответа; имя заместителя — одним чтением его карточки."""
    who = user.get("deputy_user_id")
    names: dict[str, str] = {}
    if who:
        # Имя — подпись: без него экран возьмёт его из списка.
        with contextlib.suppress(PlatformError):
            deputy = await _users(authed).get(str(who))
            names[str(who)] = str(deputy.get("full_name") or "")
    return to_employee(user, names)


def _matches(employee: Employee, q: str) -> bool:
    needle = q.strip().casefold()
    haystack = f"{employee.name} {employee.email} {employee.position or ''}".casefold()
    return needle in haystack


@router.get(
    "/admin/users",
    response_model=EmployeeList,
    response_model_exclude_none=True,
    operation_id="listEmployees",
)
async def list_employees(
    authed: Reader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status_filter: Annotated[EmployeeStatus | None, Query(alias="status")] = None,
) -> EmployeeList:
    users = await _users(authed).list_all()
    names = {str(u["id"]): str(u.get("full_name") or "") for u in users}
    items = [to_employee(u, names) for u in users]
    if q and q.strip():
        items = [e for e in items if _matches(e, q)]
    if status_filter is not None:
        items = [e for e in items if e.status == status_filter]
    items.sort(key=lambda e: (e.name.casefold(), e.id))
    return EmployeeList(items=items)


@router.post(
    "/admin/users/invite",
    response_model=Employee,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
    operation_id="inviteEmployee",
)
async def invite_employee(
    body: EmployeeInvite, authed: Writer, step_up: StepUpDep = None
) -> Employee:
    """Создать пользователя в CRM с ролями Платформы и отправить приглашение по почте.
    Роль при создании — выдача роли: нужен свежий код второго фактора (`X-Step-Up-Token`, ДВ-4б)."""
    users = _users(authed)
    payload: dict[str, Any] = {
        "email": body.email.strip(),
        "full_name": body.name,
        "platform_role_ids": [int(i) for i in body.role_ids],
    }
    if body.position and body.position.strip():
        payload["position"] = body.position.strip()
    if body.position_code:
        payload["position_code"] = body.position_code
    user = await users.create(payload, step_up)
    try:
        await users.invite(str(user["id"]), step_up)
    except PlatformError as exc:
        # Пользователь уже создан; в письме одноразовая ссылка, пароля нет. Повтор —
        # `POST /admin/users/{id}/invite`; ошибка несёт id сотрудника.
        raise _not_sent(exc, str(user["id"]), INVITE_CRM_UNAVAILABLE) from exc
    return to_employee(user)


def _not_sent(exc: PlatformError, employee_id: str, unavailable: str) -> PlatformError:
    details = {"employee_id": employee_id, "invite": "not_sent", **(exc.body.details or {})}
    if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
        # CRM не ответила: про почту сказать нечего, коннектор «Почта» мог быть исправен.
        return PlatformError(
            "BACKEND_UNAVAILABLE",
            unavailable,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            source=exc.body.source,
            details=details,
        )
    if exc.status_code in (
        status.HTTP_404_NOT_FOUND,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_429_TOO_MANY_REQUESTS,
    ):
        return exc
    return PlatformError(
        "CONFLICT",
        INVITE_NOT_SENT,
        status_code=status.HTTP_409_CONFLICT,
        source=exc.body.source,
        details=details,
    )


@router.post(
    "/admin/users/{id}/invite",
    response_model=Employee,
    response_model_exclude_none=True,
    operation_id="resendInvite",
)
async def resend_invite(id: EmployeeId, authed: Writer, step_up: StepUpDep = None) -> Employee:
    """Отправить приглашение снова: письмо с одноразовой ссылкой «Задайте пароль» (72 часа),
    пароля в нём нет; новая ссылка гасит прежнюю. Без подключённой почты ничего не меняется,
    ответ — 409 `CONFLICT` с `details.invite = not_sent`;
    больше трёх ссылок в час на сотрудника — 429."""
    users = _users(authed)
    try:
        await users.invite(id, step_up)
    except PlatformError as exc:
        raise _not_sent(exc, id, RESEND_CRM_UNAVAILABLE) from exc
    return await _employee(authed, await users.get(id))


@router.post(
    "/admin/users/{id}/erp-sync",
    response_model=Employee,
    response_model_exclude_none=True,
    operation_id="retryEmployeeErpSync",
)
async def retry_employee_erp_sync(id: EmployeeId, authed: Writer) -> Employee:
    """Повторить выдачу доступа в ERP: CRM снимает прежнюю ошибку и ставит задачу; в ответе —
    карточка со статусом `pending`, итог придёт при следующем чтении."""
    return await _employee(authed, await _users(authed).erp_sync(id))


@router.post(
    "/admin/users/{id}/telegram-check",
    response_model=TelegramCheckResult,
    response_model_exclude_none=True,
    operation_id="checkEmployeeTelegram",
)
async def check_employee_telegram(id: EmployeeId, authed: Writer) -> TelegramCheckResult:
    """«Проверить ещё раз»: CRM шлёт сотруднику проверочное сообщение; ответ — доставлено или
    причина (метку «не доходит» ведёт CRM)."""
    return TelegramCheckResult.model_validate(await _users(authed).telegram_check(id))


@router.get(
    "/admin/telegram/web-lead-signal",
    response_model=WebLeadSignalState,
    operation_id="getWebLeadSignalState",
)
async def web_lead_signal_state(authed: Reader) -> WebLeadSignalState:
    """Доходит ли сигнал «Новый запрос с сайта» в Telegram хоть одному получателю."""
    return WebLeadSignalState.model_validate(await _users(authed).web_lead_signal())


SELF_RESET_MESSAGE = "Свой пароль здесь не сбросить: выберите «Сменить пароль» в меню аватара."


@router.post(
    "/admin/users/{id}/reset-password/email",
    response_model=MailQueued,
    operation_id="resetEmployeePasswordByEmail",
)
async def reset_employee_password_by_email(
    id: EmployeeId, authed: Writer, step_up: StepUpDep = None
) -> MailQueued:
    """Сбросить пароль сотрудника: CRM шлёт письмо с одноразовой ссылкой на час, сессии гаснут.

    Себе сбросить нельзя: CRM завершила бы собственную сессию администратора, а письмо ушло бы
    на его же адрес — для своего пароля есть «Сменить пароль». Запрос в CRM в этом случае не уходит.
    Пароля нет ни в письме, ни в ответе; больше трёх ссылок в час на сотрудника — 429."""
    if _is_self(id, authed):
        raise PlatformError(
            "CONFLICT",
            SELF_RESET_MESSAGE,
            status_code=status.HTTP_409_CONFLICT,
            details={"reason": "self_reset"},
        )
    queued = await _users(authed).reset_password_email(id, step_up)
    return MailQueued.model_validate(queued)


@router.get(
    "/admin/users/{id}",
    response_model=Employee,
    response_model_exclude_none=True,
    operation_id="getEmployee",
)
async def get_employee(id: EmployeeId, authed: Reader) -> Employee:
    return await _employee(authed, await _users(authed).get(id))


@router.patch(
    "/admin/users/{id}",
    response_model=Employee,
    response_model_exclude_none=True,
    operation_id="updateEmployee",
)
async def update_employee(
    id: EmployeeId, body: EmployeeUpdate, authed: Writer, step_up: StepUpDep = None
) -> Employee:
    """Роли (`platform_role_ids` в CRM, хотя бы одна), должность, отключение, передача лидов,
    замещение;
    инварианты — CRM. Выдача роли требует свежий код второго фактора (`X-Step-Up-Token`, ДВ-4б).

    Роли уходят полным набором id: BFF не читает и не дописывает роли кодами (иначе слетели бы
    роли без кода)."""
    payload: dict[str, Any] = {}
    if "role_ids" in body.model_fields_set:
        if not body.role_ids:
            raise roles_required()
        payload["platform_role_ids"] = [int(i) for i in body.role_ids]
    if "transfer_to_user_id" in body.model_fields_set and body.transfer_to_user_id is not None:
        payload["transfer_to_user_id"] = int(body.transfer_to_user_id)
    if "position" in body.model_fields_set:
        payload["position"] = (body.position or "").strip()
    if "position_code" in body.model_fields_set:
        payload["position_code"] = body.position_code or ""
    if "is_active" in body.model_fields_set:
        payload["is_active"] = body.is_active
    if "is_service" in body.model_fields_set:
        payload["is_service"] = body.is_service
    if "deputy" in body.model_fields_set:
        # Период и правила — как у профиля; решает CRM (себя нельзя, период не в прошлом).
        if body.deputy is None:
            payload["clear_deputy"] = True
        else:
            payload["deputy_user_id"] = int(body.deputy.deputy_id)
            payload["deputy_from"] = body.deputy.date_from
            payload["deputy_to"] = body.deputy.date_to
    employee = await _employee(authed, await _users(authed).update(id, payload, step_up))
    if _is_self(id, authed):
        # Свои роли изменены: следующий `/me` перечитывает профиль CRM, а не ждёт конца кэша (60 с).
        await authed.service.store.update(authed.sid, _expire_profile)
    return employee


@router.post(
    "/admin/users/{id}/second-factor/reset",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="resetEmployeeSecondFactor",
)
async def reset_employee_second_factor(
    id: EmployeeId, body: SecondFactorResetIn, authed: Writer, step_up: StepUpDep = None
) -> Response:
    """Сбросить второй фактор сотруднику (потерян телефон; ДВ-4б): причина — в журнале CRM, его
    сессии закрываются, при следующем входе он настраивает фактор заново. Себе нельзя (409)."""
    if _is_self(id, authed):
        raise PlatformError(
            "CONFLICT",
            "Свой фактор меняет другой администратор.",
            status_code=status.HTTP_409_CONFLICT,
            details={"reason": "second_factor_self_reset"},
        )
    await _users(authed).reset_second_factor(id, body.reason.strip(), step_up)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
