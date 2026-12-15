"""Запись личной строки прав сотрудника (ADR-0033 п. 2, 6, 7; ACCESS-PERSON-WRITE).

Принимает матрицу разделов и поля целиком (дельту к ней считает BFF по каталогу возможностей) и
пишет её в личную строку (`platform_roles.kind='personal'`) одной транзакцией: строка, правила
casbin `pr:<id>`, роль CRM и доступ к системам по новой матрице, журнал `user.access.update`,
`identity.user.updated` (если изменились опубликованные права). После коммита — один провижининг
ERP. Набор, которым строка была заполнена, не сбрасывается: живой связи нет. Строки нет — она
заводится в той же транзакции (`repo.ensure_personal`, ACCESS-PERSON-ROW); запись с версией 0 её
не сверяет. Заведение строки — само изменение прав: у строки базовые роли CRM, роли ERP и доступ
к системам перестают действовать, поэтому код второго фактора спрашивается всегда, журнал и
событие пишутся даже при той же матрице, а «до» в журнале — прежние роли, а не выведенная матрица.
Что матрицей не выразить (`admin` CRM, роли ERP) — 409 `access_not_derivable`, строки нет.

Порядок отказов: правило выдачи (403 `grant_exceeds_own`) → устаревшая версия (409) → запреты
«последнего» (409 `last_admin` / `last_director`) → свежий второй фактор, если запись что-то
повышает (403 `step_up_required`). Заведомо запрещённое — отказом, без запроса кода.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.bus import snapshots
from app.domain.errors import (
    AccessNotDerivableError,
    AccessVersionConflictError,
    LastAdminError,
    NotFoundError,
    ValidationFailedError,
)
from app.domain.platform_roles import (
    BaseRolesNotExpressibleError,
    RoleGrant,
    check_spec,
    crm_policies,
    derive_access,
)
from app.models.auth import User
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as repo
from app.repositories import users as users_repo
from app.security import audit
from app.security.audit import Actor
from app.services.erp_enqueue import ErpSyncEnqueue, enqueue_sync
from app.services.user_platform import (
    HolderAfter,
    above,
    enforce_spec_limit,
    enforce_target_limit,
    guard_holders,
)

StepUp = Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class AccessWritten:
    """Личная строка после записи."""

    user_id: int
    access: dict[str, str]
    restricted_fields: list[str]
    version: int
    applied_set_id: int | None
    is_platform_owner: bool


def checked_matrix(
    access: Mapping[str, str], fields: Sequence[str]
) -> tuple[dict[str, str], list[str]]:
    """Матрица и поля в каноническом виде; неизвестный раздел, уровень или поле — 422."""
    try:
        return check_spec(access, fields)
    except ValueError as exc:
        text = str(exc)
        raise ValidationFailedError(
            text, field="restricted_fields" if "field" in text else "access"
        ) from exc


class UserAccessService:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], erp_sync: ErpSyncEnqueue | None = None
    ) -> None:
        self._sessions = sessions
        self._erp_sync = erp_sync

    async def write(
        self,
        actor: Actor,
        user_id: int,
        *,
        access: Mapping[str, str],
        restricted_fields: Sequence[str],
        version: int | None,
        step_up: StepUp,
    ) -> AccessWritten:
        """Записать матрицу сотрудника; `step_up` вызывается, только если запись что-то повышает."""
        new_access, new_fields = checked_matrix(access, restricted_fields)
        async with self._sessions() as session, session.begin():
            await users_repo.lock_admin_set(session)
            await repo.lock_system_roles(session)
            user = await users_repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            await enforce_target_limit(session, actor, user_id)
            await enforce_spec_limit(session, actor, new_access, new_fields)
            roles_before = await users_repo.roles_of(session, user_id)
            # Снимок «до» — раньше, чем появится строка: она сама меняет действующие права.
            published_before = await _published(session, user)
            prior = _prior_rights(user, roles_before)
            try:
                personal, created = await repo.ensure_personal(
                    session,
                    user_id,
                    actor.user_id,
                    roles_before,
                    list(user.erp_role_codes or []),
                    list(user.platform_access or ["crm"]),
                )
            except BaseRolesNotExpressibleError as exc:
                raise AccessNotDerivableError(
                    _NOT_DERIVABLE[exc.reason], reason=exc.reason
                ) from exc
            # Строки не было при чтении — клиент шлёт версию 0 (или не шлёт): сверять нечего. Иначе
            # версия обязана совпасть; строка, появившаяся после чтения (или пропавшая), — конфликт.
            expected = 0 if created else personal.version
            if (version or 0) != expected:
                raise AccessVersionConflictError(
                    "the access was changed by someone else: reload it",
                    current=0 if created else personal.version,
                )
            old = (dict(personal.access), list(personal.restricted_fields))
            new = (new_access, new_fields)
            await guard_holders(
                session,
                [
                    HolderAfter(
                        user.id, user.is_active, user.is_service, user.is_platform_owner, new
                    )
                ],
            )
            # Заведение строки — само изменение прав: у строки базовые роли CRM, роли ERP и доступ к
            # системам перестают действовать, а `_apply_derived` их переписывает. Поэтому второй
            # фактор спрашивается всегда, и короткого пути «ничего не меняется» нет.
            if created or above(old, new):
                await step_up()
            if old == new and not created:
                return _written(user, personal)  # ничего не меняется: ни версии, ни журнала
            personal.access, personal.restricted_fields = new_access, new_fields
            personal.version += 1
            personal.updated_by = actor.user_id
            await session.flush()
            await repo.replace_policies(session, personal.id, crm_policies(new_access))
            await _apply_derived(session, actor, user, personal, roles_before, created=created)
            await audit.record(
                session,
                actor,
                "user.access.update",
                "user",
                user_id,
                before=prior
                if created
                else {"access": old[0], "restricted_fields": old[1], "version": version},
                after={
                    "access": new[0],
                    "restricted_fields": new[1],
                    "version": personal.version,
                    **({"personal_row": "created"} if created else {}),
                },
            )
            await _publish(session, actor, user, published_before, force=created)
            written = _written(user, personal)
            sync = user.is_active and "erp" in (user.platform_access or [])
        if sync:
            await enqueue_sync(self._sessions, self._erp_sync, "provision", user_id)
        return written


_NOT_DERIVABLE = {
    "admin": "administrator rights are changed by a set of roles",
    "erp_roles": "the chosen ERP roles are changed by a set of roles",
}


def _prior_rights(user: User, roles: list[str]) -> dict[str, object]:
    """Что у человека было до личной строки: базовые роли CRM, роли ERP и доступ к системам — а не
    матрица, выведенная из них (журнал `user.access.update` при заведении строки)."""
    return {
        "personal_row": None,
        "base_roles": sorted(roles),
        "erp_role_codes": sorted(user.erp_role_codes or []),
        "platform_access": sorted(user.platform_access or []),
    }


def _written(user: User, personal: PlatformRole) -> AccessWritten:
    return AccessWritten(
        user_id=user.id,
        access=dict(personal.access),
        restricted_fields=list(personal.restricted_fields),
        version=personal.version,
        applied_set_id=user.applied_set_id,
        is_platform_owner=bool(user.is_platform_owner),
    )


async def _apply_derived(
    session: AsyncSession,
    actor: Actor,
    user: User,
    personal: PlatformRole,
    roles_before: list[str],
    *,
    created: bool = False,
) -> None:
    """Роль CRM (для старого фронта) и доступ к системам — по новой матрице, как при выдаче роли;
    администраторов CRM остаётся ≥ 1. Заведя строку, системы не прибавляют сами: ERP — только если
    он уже был или в матрице есть раздел ERP (учётную запись ERP и провижининг выдаёт матрица
    владельца, а не заведение строки)."""
    derived = derive_access(
        [RoleGrant(dict(personal.access), tuple(personal.restricted_fields), None)]
    )
    if created:
        wants_erp = any(key.startswith("erp.") for key in personal.access)
        held = set(user.platform_access or [])
        user.platform_access = sorted(held | {"crm"} | ({"erp"} if wants_erp else set()))
    else:
        user.platform_access = sorted(set(derived.platform_access) | {"crm"})
    user.erp_role_codes = []
    if roles_before != [derived.crm_role]:
        if (
            "admin" in roles_before
            and not user.is_service
            and user.is_active
            and await users_repo.count_active_admins(session, excluding=user.id) == 0
        ):
            raise LastAdminError("the last active admin cannot lose the admin role")
        await users_repo.set_roles(session, user.id, [derived.crm_role], actor.user_id)
        if derived.crm_role != "admin":
            user.ui_mode = "manager"
    await session.flush()


async def _published(session: AsyncSession, user: User) -> dict[str, object]:
    return snapshots.user_fields(
        user,
        await repo.set_links_of_user(session, user.id),
        await repo.roles_of_user(session, user.id),
    )


async def _publish(
    session: AsyncSession,
    actor: Actor,
    user: User,
    before: dict[str, object],
    *,
    force: bool = False,
) -> None:
    """`identity.user.updated` с изменившимися полями снимка (права EDS, разделы, системы); не
    изменились — события нет, кроме заведения строки (`force`): права теперь считаются по ней.
    Та же транзакция (outbox)."""
    after = await _published(session, user)
    changed = snapshots.changed_user_fields(before, after)
    if force and not changed:
        changed = ["permissions"]
    if changed:
        await bus_events.user_updated(session, user, actor, changed)
