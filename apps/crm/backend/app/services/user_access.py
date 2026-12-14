"""Запись личной строки прав сотрудника (ADR-0033 п. 2, 6, 7; ACCESS-PERSON-WRITE).

Принимает матрицу разделов и поля целиком (дельту к ней считает BFF по каталогу возможностей) и
пишет её в личную строку (`platform_roles.kind='personal'`) одной транзакцией: строка, правила
casbin `pr:<id>`, роль CRM и доступ к системам по новой матрице, журнал `user.access.update`,
`identity.user.updated` (если изменились опубликованные права). После коммита — один провижининг
ERP. Набор, которым строка была заполнена, не сбрасывается: живой связи нет.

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
    AccessNotMaterializedError,
    AccessVersionConflictError,
    LastAdminError,
    LastDirectorError,
    NotFoundError,
    ValidationFailedError,
)
from app.domain.platform_roles import RoleGrant, check_spec, crm_policies, derive_access, exceeding
from app.domain.platform_roles_generated import ROLE_ACCESS, ROLE_RESTRICTED_FIELDS
from app.models.auth import User
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as repo
from app.repositories import users as users_repo
from app.security import audit
from app.security.audit import Actor
from app.services.erp_enqueue import ErpSyncEnqueue, enqueue_sync
from app.services.user_platform import (
    DIRECTOR_CODE,
    enforce_spec_limit,
    enforce_target_limit,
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


Matrix = tuple[Mapping[str, str], Sequence[str]]


def above(have: Matrix, want: Matrix) -> bool:
    """В `want` что-то выше, чем в `have`: раздел старше или поле добавлено."""
    sections, fields = exceeding(have[0], have[1], want[0], want[1])
    return bool(sections or fields)


async def _other_holders(session: AsyncSession, user: User, matrix: Matrix, *, owners: bool) -> int:
    """Сколько ДРУГИХ активных людей действительно держат `matrix`: их действующая личная строка
    не ниже матрицы роли (связь с набором и пометка после ручной записи ничего не значат). Без
    личной строки (старые записи) — по прежнему признаку: пометка владельца или набор директора."""
    director = (await repo.by_codes(session, [DIRECTOR_CODE]))[:1]
    in_set = set(await repo.user_ids_of_role(session, director[0].id)) if director else set()
    count = 0
    for other, personal in await repo.active_people_with_personal(session, excluding=user.id):
        if owners and not other.is_platform_owner:
            continue
        if personal is None:
            count += other.is_platform_owner if owners else other.id in in_set
        elif not above((personal.access, personal.restricted_fields), matrix):
            count += 1
    return count


async def guard_last_holders(session: AsyncSession, user: User, old: Matrix, new: Matrix) -> None:
    """Нельзя понизить последнего активного владельца платформы и последнего активного директора
    ниже матрицы их роли: тогда у компании никого, кто ведёт сотрудников или решает за директора
    (ADR-0033 п. 7: прежние отказы `last_admin` и `last_director`). Держатель — тот, чья ДЕЙСТВУЮЩАЯ
    личная строка не ниже матрицы роли; служебные и неактивные не в счёт. Счёт идёт под замками
    записи."""
    if not user.is_active or user.is_service:
        return
    owner_matrix = (ROLE_ACCESS["ADMIN"], ROLE_RESTRICTED_FIELDS["ADMIN"])
    if (
        user.is_platform_owner
        and above(new, owner_matrix)
        and await _other_holders(session, user, owner_matrix, owners=True) == 0
    ):
        raise LastAdminError("the last active platform owner cannot lose the ownership rights")
    director_matrix = (ROLE_ACCESS[DIRECTOR_CODE], ROLE_RESTRICTED_FIELDS[DIRECTOR_CODE])
    if (
        not above(old, director_matrix)
        and above(new, director_matrix)
        and await _other_holders(session, user, director_matrix, owners=False) == 0
    ):
        raise LastDirectorError("the last active director cannot lose the director rights")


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
        version: int,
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
            personal = await _personal_of(session, user_id)
            if personal.version != version:
                raise AccessVersionConflictError(
                    "the access was changed by someone else: reload it", current=personal.version
                )
            old = (dict(personal.access), list(personal.restricted_fields))
            new = (new_access, new_fields)
            await guard_last_holders(session, user, old, new)
            if above(old, new):
                await step_up()
            if old == new:
                return _written(user, personal)  # ничего не меняется: ни версии, ни журнала
            published_before = await _published(session, user)
            roles_before = await users_repo.roles_of(session, user_id)
            personal.access, personal.restricted_fields = new_access, new_fields
            personal.version += 1
            personal.updated_by = actor.user_id
            await session.flush()
            await repo.replace_policies(session, personal.id, crm_policies(new_access))
            await _apply_derived(session, actor, user, personal, roles_before)
            await audit.record(
                session,
                actor,
                "user.access.update",
                "user",
                user_id,
                before={"access": old[0], "restricted_fields": old[1], "version": version},
                after={"access": new[0], "restricted_fields": new[1], "version": personal.version},
            )
            await _publish(session, actor, user, published_before)
            written = _written(user, personal)
            sync = user.is_active and "erp" in (user.platform_access or [])
        if sync:
            await enqueue_sync(self._sessions, self._erp_sync, "provision", user_id)
        return written


def _written(user: User, personal: PlatformRole) -> AccessWritten:
    return AccessWritten(
        user_id=user.id,
        access=dict(personal.access),
        restricted_fields=list(personal.restricted_fields),
        version=personal.version,
        applied_set_id=user.applied_set_id,
        is_platform_owner=bool(user.is_platform_owner),
    )


async def _personal_of(session: AsyncSession, user_id: int) -> PlatformRole:
    ids = await repo.personal_ids_of_user(session, user_id)
    personal = await repo.get(session, ids[0], for_update=True) if ids else None
    if personal is None:
        raise AccessNotMaterializedError("the employee has no personal access row")
    return personal


async def _apply_derived(
    session: AsyncSession,
    actor: Actor,
    user: User,
    personal: PlatformRole,
    roles_before: list[str],
) -> None:
    """Роль CRM (для старого фронта) и доступ к системам — по новой матрице, как при выдаче роли;
    администраторов CRM остаётся ≥ 1."""
    derived = derive_access(
        [RoleGrant(dict(personal.access), tuple(personal.restricted_fields), None)]
    )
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
        user, await repo.sets_of_user(session, user.id), await repo.roles_of_user(session, user.id)
    )


async def _publish(
    session: AsyncSession, actor: Actor, user: User, before: dict[str, object]
) -> None:
    """`identity.user.updated` с изменившимися полями снимка (права EDS, разделы, системы); не
    изменились — события нет. Та же транзакция (outbox)."""
    after = await _published(session, user)
    changed = snapshots.changed_user_fields(before, after)
    if changed:
        await bus_events.user_updated(session, user, actor, changed)
