"""Пользователи CRM (SPEC §5.1, §10.1): создание с временным паролем, роли, деактивация.

Инвариант: всегда есть хотя бы один активный admin — нарушение → `LastAdminError` (409).
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.bus import snapshots
from app.domain.erp_roles import normalize_erp_roles
from app.domain.erp_sync import AccessState, SyncAction, access_audit_action, sync_action
from app.domain.errors import (
    ConflictError,
    LastAdminError,
    NotFoundError,
    Reason,
    ValidationFailedError,
)
from app.domain.lead_access import loses_work_role
from app.domain.mail_delivery import employee_notice_prefix
from app.domain.platform_roles import RoleGrant, derive_access, merge_access
from app.domain.platform_roles_generated import ROLE_ACCESS, ROLE_RESTRICTED_FIELDS
from app.domain.staff_positions import StaffPosition, norm_text
from app.domain.staff_positions import find as find_position
from app.models.auth import PasswordResetToken, RefreshToken, User
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as prepo
from app.repositories import users as repo
from app.security import audit, reauth
from app.security.audit import Actor
from app.security.passwords import (
    WeakPasswordError,
    hash_password,
    temporary_password,
    validate_new_password,
    verify_password,
)
from app.services import staff_notifications
from app.services.erp_enqueue import ErpSyncEnqueue, enqueue_sync
from app.services.staff_positions import StaffPositionSource, copy_in, with_position_names
from app.services.user_handover import hand_over_work
from app.services.user_parts import check_roles, normalize_email
from app.services.user_platform import (
    ADMIN_CODE,
    HolderAfter,
    Matrix,
    above,
    can_manage,
    checked_position,
    enforce_grant_limit,
    enforce_target_limit,
    grants_of,
    guard_holders,
    guard_patch_holder,
    patch_state,
    resolve_patch,
    resolve_requested,
    standing_from,
    standing_of,
)
from app.services.user_views import (
    UserPatch,
    UserView,
    access_state_of,
    audit_of,
    view_of,
)

__all__ = [
    "ErpSyncEnqueue",
    "UserPatch",
    "UserService",
    "UserView",
    "close_sessions",
    "revoke_tokens",
]

logger = structlog.get_logger(__name__)


class UserService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        lockout: reauth.LockoutPolicy | None = None,
        erp_sync: ErpSyncEnqueue | None = None,
        on_telegram_released: Callable[[int, int], Awaitable[None]] | None = None,
        positions: StaffPositionSource | None = None,
    ) -> None:
        self._sessions = sessions
        self._positions = positions
        self._lockout = lockout or reauth.LockoutPolicy()
        self._erp_sync = erp_sync
        self._on_telegram_released = on_telegram_released

    async def list_all(self, actor: Actor | None = None) -> list[UserView]:
        """Все сотрудники; с `actor` — и признак «могу менять» по каждому: уровень читающего
        считается один раз, уровни сотрудников — из уже прочитанных наборов (без запросов на
        каждого)."""
        async with self._sessions() as session:
            users = await repo.list_users(session)
            roles = await repo.roles_by_user(session)
            platform = await prepo.set_links_by_user(session)
            personal = await prepo.roles_by_user(session)
            pending = await repo.erp_sync_pending_ids(session)
            catalog = await copy_in(session)
            me = (
                await standing_of(session, actor.user_id)
                if actor is not None and actor.type == "user" and actor.user_id is not None
                else None
            )
        views = [
            with_position_names(
                view_of(
                    u,
                    roles.get(u.id, []),
                    platform.get(u.id, []),
                    erp_pending=u.id in pending,
                    personal=next(iter(personal.get(u.id, [])), None),
                ),
                catalog,
            )
            for u in users
        ]
        if me is None or actor is None or actor.user_id is None:
            return views
        by_id = {u.id: u for u in users}
        actor_id = actor.user_id
        return [
            replace(
                v,
                can_manage=can_manage(
                    me,
                    actor_id,
                    v.id,
                    standing_from(
                        is_owner=by_id[v.id].is_platform_owner,
                        sets=platform.get(v.id, []),
                        base_roles=roles.get(v.id, []),
                        personal=next(iter(personal.get(v.id, [])), None),
                    ),
                ),
            )
            for v in views
        ]

    async def get(self, user_id: int, actor: Actor | None = None) -> UserView:
        async with self._sessions() as session:
            user = await repo.get(session, user_id)
            if user is None:
                raise NotFoundError("user not found")
            view = await _loaded_view(session, user)
            if actor is None or actor.type != "user" or actor.user_id is None:
                return view
            me = await standing_of(session, actor.user_id)
            target = await standing_of(session, user_id)
            return replace(view, can_manage=can_manage(me, actor.user_id, user_id, target))

    async def create(
        self,
        actor: Actor,
        email: str,
        full_name: str,
        roles: Sequence[str],
        *,
        platform_role_ids: Sequence[int] | None = None,
        position: str | None = None,
        position_code: str | None = None,
    ) -> tuple[UserView, str]:
        """Новый пользователь и временный пароль (показывается один раз).

        Непустые роли Платформы вычисляют роль CRM и доступ к ERP; `roles` тогда игнорируются,
        а выдача доступа ставит провижининг в очередь.
        """
        password = temporary_password()
        chosen = await self._choose_position(position_code, None)
        async with self._sessions() as session, session.begin():
            platform = await resolve_requested(session, platform_role_ids)
            await enforce_grant_limit(
                session,
                actor,
                requested=platform,
                base_roles=None if platform else roles,
            )
            derived = derive_access(grants_of(platform)) if platform else None
            roles = [derived.crm_role] if derived else list(roles)
            check_roles(roles)
            user = User(
                email=normalize_email(email),
                full_name=full_name.strip(),
                password_hash=hash_password(password),
                must_change_password=True,
                ui_mode="admin" if "admin" in roles else "manager",
                position=chosen.name_ru if chosen else checked_position(position),
                position_code=chosen.code if chosen else None,
            )
            if derived:
                user.platform_access = list(derived.platform_access)
                user.erp_role_codes = list(derived.erp_role_codes)
            session.add(user)
            try:
                await session.flush()
            except IntegrityError as exc:
                raise ConflictError(
                    "email already registered", reason=Reason.EMAIL_TAKEN, field="email"
                ) from exc
            await repo.set_roles(session, user.id, roles, actor.user_id)
            if platform:
                await prepo.set_user_roles(
                    session, user.id, [r.id for r in platform], actor.user_id
                )
            view = view_of(
                user,
                sorted(roles),
                platform or [],
                erp_pending=bool(derived and "erp" in derived.platform_access),
                personal=next(iter(await prepo.roles_of_user(session, user.id)), None),
            )
            await audit.record(session, actor, "user.create", "user", user.id, after=audit_of(view))
            await bus_events.user_created(session, user, actor)
            if derived:
                await _audit_access(session, actor, user.id, _NEW_USER_STATE, access_state_of(view))
        if derived:
            await self._sync_erp("provision", view.id)
        return view, password

    async def _choose_position(self, code: str | None, current: str | None) -> StaffPosition | None:
        """Код должности по справочнику ERP (при недоступном ERP — по копии); неизвестный — 422."""
        if not code or not code.strip():
            return None
        if self._positions is None:
            raise ValidationFailedError(
                "position is not in the dictionary",
                field="position_code",
                reason=Reason.POSITION_UNKNOWN,
            )
        found = find_position(code, await self._positions.get())
        if found is None:  # справочник могли только что дополнить: один раз читаем ERP заново
            found = find_position(code, await self._positions.refresh())
        if found is None or (not found.is_active and (current or "") != found.code):
            raise ValidationFailedError(
                "position is not in the dictionary",
                field="position_code",
                reason=Reason.POSITION_UNKNOWN,
            )
        return found

    async def ensure_manageable(self, actor: Actor, user_id: int) -> None:
        """Невладелец не трогает сотрудника выше своего (приглашение, сброс пароля и фактора)."""
        async with self._sessions() as session:
            await enforce_target_limit(session, actor, user_id)

    async def update(
        self,
        actor: Actor,
        user_id: int,
        patch: UserPatch,
        step_up: Callable[[], Awaitable[None]] | None = None,
    ) -> UserView:
        """Изменить сотрудника. `step_up` зовётся внутри транзакции, после блокировок и проверки
        права, если правка выдаёт роль или поднимает личную строку (второй фактор, ДВ-4б)."""
        if patch.roles is not None:
            check_roles(patch.roles)
        position = None if patch.position is None else (checked_position(patch.position) or "")
        patch = replace(patch, position=position)
        if patch.position_code:
            async with self._sessions() as session:
                current = await repo.get(session, user_id)
            chosen = await self._choose_position(
                patch.position_code, current.position_code if current else None
            )
            patch = replace(patch, position=chosen.name_ru if chosen else patch.position)
        async with self._sessions() as session, session.begin():
            await repo.lock_admin_set(session)
            await prepo.lock_system_roles(session)
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            roles = await repo.roles_of(session, user_id)
            held = await prepo.set_links_of_user(session, user_id)
            before = view_of(user, roles, held)
            fields_before = snapshots.user_fields(
                user, held, await prepo.roles_of_user(session, user_id)
            )
            erp_before = access_state_of(before)
            requested = await resolve_requested(session, patch.platform_role_ids)
            await enforce_target_limit(session, actor, user_id)
            await enforce_grant_limit(
                session,
                actor,
                requested=requested,
                base_roles=patch.roles if requested is None else None,
                sets_less_access=(
                    requested is None
                    and not held
                    and (patch.platform_access is not None or patch.erp_role_codes is not None)
                ),
            )
            matrix, owner_after = await patch_state(session, user, requested)
            await guard_patch_holder(session, user, patch, matrix, owner_after)
            reenables = patch.is_active is True and not user.is_active
            if step_up is not None and (reenables or await _adds_roles(session, user_id, patch)):
                await step_up()
            patch = resolve_patch(matrix, patch)
            if patch.roles is not None:
                check_roles(patch.roles)
            new_roles = None if patch.roles is None else sorted(set(patch.roles))
            roles_changed = new_roles is not None and new_roles != roles
            loses_admin = (
                "admin" in roles
                and not user.is_service
                and (
                    (new_roles is not None and "admin" not in new_roles)
                    or patch.is_active is False
                    or patch.is_service is True
                )
            )
            if loses_admin and await repo.count_active_admins(session, excluding=user_id) == 0:
                raise LastAdminError("the last active admin cannot lose the admin role")
            tg_before, was_active = user.tg_user_id, user.is_active
            _apply(user, patch)
            released_tg = (
                tg_before
                if tg_before is not None
                and ((was_active and not user.is_active) or user.tg_user_id != tg_before)
                else None
            )
            if requested is not None:
                await prepo.set_user_roles(
                    session, user_id, [r.id for r in requested], actor.user_id
                )
            if new_roles is not None and roles_changed:
                await repo.set_roles(session, user_id, new_roles, actor.user_id)
                roles = new_roles
                if "admin" not in roles:
                    user.ui_mode = "manager"
            stops_work = roles_changed and loses_work_role(before.roles, roles)
            receiver: int | None = None
            # передача — только при переходе «действующий → отключён»: повтор ничего не пишет
            if (patch.is_active is False and was_active) or stops_work:
                receiver = await hand_over_work(
                    session,
                    actor,
                    user_id,
                    patch.transfer_to_user_id,
                    refuse_unfit_receiver=patch.is_active is not False,
                )
            if patch.is_active is False:
                await revoke_tokens(session, user_id)
                await burn_link_tokens(session, user_id)
                # Секретная ссылка календаря отзывается вместе с входом (BFF удаляет свою копию по
                # событию `identity.user.deactivated`).
                user.calendar_token_hash = None
                user.calendar_token_at = None
            try:
                await session.flush()
            except IntegrityError as exc:
                raise ConflictError(
                    "telegram already linked", reason=Reason.TELEGRAM_TAKEN, field="tg_user_id"
                ) from exc
            effective = held if requested is None else requested
            after = view_of(user, roles, effective)
            changed = snapshots.changed_user_fields(
                fields_before,
                snapshots.user_fields(user, effective, await prepo.roles_of_user(session, user_id)),
            )
            await audit.record(
                session,
                actor,
                "user.update",
                "user",
                user_id,
                before=audit_of(before),
                after=audit_of(after),
            )
            erp_after = access_state_of(after)
            await _audit_access(session, actor, user_id, erp_before, erp_after)
            await _publish_change(session, actor, user, before, after, changed, receiver)
            action = sync_action(erp_before, erp_after)
        await self._sync_erp(action, user_id, receiver)
        if released_tg is not None and self._on_telegram_released is not None:
            await self._on_telegram_released(user_id, released_tg)
        # Status comes from the fact and the real queue, not from the pre-commit snapshot.
        return await self.get(user_id)

    async def _sync_erp(
        self, action: SyncAction | None, user_id: int, transfer_to: int | None = None
    ) -> None:
        await enqueue_sync(self._sessions, self._erp_sync, action, user_id, transfer_to)

    async def erp_resync(self, actor: Actor, user_id: int) -> UserView:
        """Повторить синхронизацию с ERP (СЦ-8): выдача активному с доступом, иначе отзыв сессий.
        Прежняя ошибка снимается — итог перепишет задача (или постановка в очередь, если упадёт)."""
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            action: SyncAction = (
                "provision"
                if user.is_active and "erp" in (user.platform_access or [])
                else "revoke"
            )
            await repo.set_erp_sync_error(session, user_id, None)
            await audit.record(
                session, actor, "user.erp_resync", "user", user_id, after={"action": action}
            )
        await self._sync_erp(action, user_id)
        return await self.get(user_id)

    async def reset_password(self, actor: Actor, user_id: int) -> str:
        password = temporary_password()
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            user.password_hash = hash_password(password)
            user.must_change_password = True
            user.failed_logins = 0
            user.locked_until = None
            await close_sessions(session, user_id)
            await burn_link_tokens(session, user_id)
            # SEND-TRUE-1: the password is handed over on screen, the refused letter is moot
            await staff_notifications.resolve_in(
                session, notice_keys=[employee_notice_prefix(user_id)]
            )
            await audit.record(session, actor, "user.reset_password", "user", user_id)
        return password

    async def change_password(self, actor: Actor, user_id: int, current: str, new: str) -> datetime:
        """Новый пароль; возвращает момент смены (прежние сессии закрыты: `close_sessions`)."""
        # Lockout как у входа (аудит P0-4): счётчик коммитится, ошибка — после транзакции.
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            failure = reauth.check(
                user, current, datetime.now(UTC), self._lockout, field="current_password"
            )
        if failure is not None:
            raise failure
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            if verify_password(user.password_hash, new):
                raise ValidationFailedError(
                    "new password must differ",
                    reason=Reason.SAME_PASSWORD,
                    field="new_password",
                )
            try:
                validate_new_password(new, email=user.email)
            except WeakPasswordError as exc:
                raise ValidationFailedError(
                    str(exc), reason=Reason.WEAK_PASSWORD, field="new_password"
                ) from exc
            user.password_hash = hash_password(new)
            user.must_change_password = False
            user.failed_logins = 0
            changed = await close_sessions(session, user_id)
            await burn_link_tokens(session, user_id)
            await audit.record(session, actor, "user.change_password", "user", user_id)
        return changed

    async def set_ui_mode(self, actor: Actor, user_id: int, mode: str) -> UserView:
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            roles = await repo.roles_of(session, user_id)
            if mode == "admin" and "admin" not in roles:
                raise ValidationFailedError("admin mode requires the admin role", field="ui_mode")
            user.ui_mode = mode
            return await _loaded_view(session, user, roles)

    async def set_show_test(self, actor: Actor, user_id: int, show: bool) -> UserView:
        """ТЕСТ-2: «Показывать тестовые» — сотрудник включает и выключает себе сам, в журнал."""
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            changed = False
            if user.show_test != show:
                before = {"show_test": user.show_test}
                user.show_test = show
                await audit.record(
                    session, actor, "user.update", "user", user_id,
                    before=before, after={"show_test": show},
                )  # fmt: skip
                changed = True
            view = await _loaded_view(session, user)
            has_erp = "erp" in (user.platform_access or [])
        if changed and has_erp:
            await self._sync_erp(
                "provision", user_id
            )  # ERP узнаёт флаг: по нему шлёт записи тестовых компаний
        return view

    async def set_language(self, actor: Actor, user_id: int, language: str) -> UserView:
        """Язык интерфейса (CRM-01b): сотрудник меняет сам себе, значение проверено схемой."""
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            if user.language != language:
                before = {"language": user.language}
                user.language = language
                await audit.record(
                    session, actor, "user.update", "user", user_id,
                    before=before, after={"language": language},
                )  # fmt: skip
                await bus_events.user_updated(session, user, actor, ["language"])
            return await _loaded_view(session, user)

    async def set_notify(
        self,
        actor: Actor,
        user_id: int,
        *,
        system: bool | None,
        leads: bool | None,
        decisions: bool | None = None,
        tasks: bool | None = None,
    ) -> UserView:
        """Подписки на личные уведомления от бота (Q-010) — меняет только сам пользователь."""
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")

            def flags() -> dict[str, bool]:
                return {
                    "notify_system": user.notify_system,
                    "notify_leads": user.notify_leads,
                    "notify_decisions": user.notify_decisions,
                    "notify_tasks": user.notify_tasks,
                }

            before = flags()
            if system is not None:
                user.notify_system = system
            if leads is not None:
                user.notify_leads = leads
            if decisions is not None:
                user.notify_decisions = decisions
            if tasks is not None:
                user.notify_tasks = tasks
            after = flags()
            if after != before:
                await audit.record(
                    session, actor, "user.notify", "user", user_id, before=before, after=after
                )
            return await _loaded_view(session, user)

    async def set_onboarding_done(self, actor: Actor, user_id: int) -> UserView:
        """«Пропустить» / «Больше не показывать» в туре первого входа (W15-H7): сам, один раз."""
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            if user.onboarding_done_at is None:
                user.onboarding_done_at = datetime.now(UTC)
                await audit.record(session, actor, "user.onboarding_done", "user", user_id)
            return await _loaded_view(session, user)

    async def set_whats_new(
        self, user_id: int, *, shown: str | None = None, read: str | None = None
    ) -> UserView:
        """«Что нового» (W-REL): отметки только растут.

        Даты записей `ГГГГ-ММ-ДД` сравниваются строкой.

        Без аудита: это отметка «прочитано» сотрудника о самом себе, как прочтение колокольчика.
        """
        async with self._sessions() as session, session.begin():
            user = await repo.get(session, user_id, for_update=True)
            if user is None:
                raise NotFoundError("user not found")
            if shown is not None and (user.whats_new_shown or "") < shown:
                user.whats_new_shown = shown
            if read is not None and (user.whats_new_read or "") < read:
                user.whats_new_read = read
                # Открыл «Что нового» — окно о той же записи больше не нужно.
                if (user.whats_new_shown or "") < read:
                    user.whats_new_shown = read
            return await _loaded_view(session, user)

    async def bootstrap_admin(self, email: str, full_name: str, password: str | None) -> str:
        """Первый админ или восстановление (CLI `create-admin`). Возвращает пароль (временный,
        если не задан).

        Админ — сотрудник Платформы с ролью ADMIN (CRM-01b): к уже имеющимся ролям Платформы она
        добавляется, доступ `crm+erp`, после коммита ставится провижининг ERP (как в `/setup`).
        """
        actor = Actor.system()
        secret = password or temporary_password()
        if password:
            _check_password(password, email)
        async with self._sessions() as session, session.begin():
            user_id = await _upsert_admin(
                session, email, full_name, secret, password is None, platform_admin=True
            )
            await audit.record(session, actor, "user.bootstrap_admin", "user", user_id)
        await self._sync_erp("provision", user_id)
        return secret

    async def create_first_admin(
        self, email: str, full_name: str, password: str, actor: Actor
    ) -> int:
        """Админ из мастера первого запуска: только пока нет ни одного активного админа.

        Блокировка роли admin сериализует параллельные попытки; вторая получит 409.
        """
        _check_password(password, email)
        async with self._sessions() as session, session.begin():
            await repo.lock_admin_set(session)
            if await repo.count_active_admins(session, include_service=True) > 0:
                raise ConflictError("admin already exists", reason=Reason.SETUP_DONE)
            try:
                user_id = await _upsert_admin(
                    session, email, full_name.strip(), password, False, platform_admin=True
                )
            except IntegrityError as exc:
                raise ConflictError("admin already exists", reason=Reason.SETUP_DONE) from exc
            await audit.record(
                session, actor, "setup.admin_created", "user", user_id, after={"email": email}
            )
        # Первый админ — сотрудник Платформы с ролью ADMIN (CRM-01): доступ к ERP выдан сразу.
        await self._sync_erp("provision", user_id)
        return user_id


def _check_password(password: str, email: str) -> None:
    try:
        validate_new_password(password, email=email)
    except WeakPasswordError as exc:
        raise ValidationFailedError(
            str(exc), reason=Reason.WEAK_PASSWORD, field="password"
        ) from exc


async def _adds_roles(session: AsyncSession, user_id: int, patch: UserPatch) -> bool:
    """Выдаёт ли правка роль, которой у сотрудника нет (платформенную или базовую CRM), или
    поднимает его личную строку (те же наборы переписывают её матрицей наборов): выдача требует
    свежий код второго фактора; снятие и прочие правки — нет."""
    if patch.platform_role_ids is not None:
        held_ids = set(await prepo.set_link_ids_of_user(session, user_id))
        if set(patch.platform_role_ids) - held_ids:
            return True
        personal = next(iter(await prepo.roles_of_user(session, user_id)), None)
        wanted = await prepo.by_ids(session, sorted(set(patch.platform_role_ids)))
        if personal is None or not wanted:
            return False
        have = (personal.access, personal.restricted_fields)
        return above(have, prepo.sets_matrix(wanted))
    if patch.roles is not None:
        return bool(set(patch.roles) - set(await repo.roles_of(session, user_id)))
    return False


async def _raised_to_admin(
    session: AsyncSession, user_id: int, held: Sequence[PlatformRole]
) -> Matrix:
    """Матрица администратора: текущая личная строка, поднятая до ADMIN по каждому разделу (максимум
    из строки и ADMIN); нет строки — наборы вместе с ADMIN."""
    admin = (ROLE_ACCESS[ADMIN_CODE], ROLE_RESTRICTED_FIELDS[ADMIN_CODE])
    personal = next(iter(await prepo.roles_of_user(session, user_id)), None)
    if personal is None:
        return prepo.sets_matrix(held)
    grants = [
        RoleGrant(dict(personal.access), tuple(personal.restricted_fields), None),
        RoleGrant(dict(admin[0]), tuple(admin[1]), ADMIN_CODE),
    ]
    fields = list(dict.fromkeys([*personal.restricted_fields, *admin[1]]))
    return merge_access(grants), fields


async def _upsert_admin(
    session: AsyncSession,
    email: str,
    full_name: str,
    secret: str,
    temporary: bool,
    *,
    platform_admin: bool = False,
) -> int:
    await repo.lock_admin_set(session)
    await prepo.lock_system_roles(session)
    user = await repo.by_email(session, email, for_update=True)
    created = user is None
    if user is None:
        user = User(email=normalize_email(email), full_name=full_name, password_hash="")
        session.add(user)
        await session.flush()
    held = await prepo.set_links_of_user(session, user.id)
    fields_before = (
        None
        if created
        else snapshots.user_fields(user, held, await prepo.roles_of_user(session, user.id))
    )
    user.password_hash = hash_password(secret)
    user.must_change_password = temporary
    user.is_active = True
    user.ui_mode = "admin"
    user.failed_logins, user.locked_until = 0, None
    if platform_admin or held:
        # Роли Платформы ведут роль CRM и доступ к ERP: к ним добавляется системная роль ADMIN.
        admin_role = next(iter(await prepo.by_codes(session, [ADMIN_CODE])), None)
        if admin_role is None:
            raise NotFoundError("system role ADMIN is missing: apply migrations")
        held = [*held, admin_role] if admin_role.id not in {r.id for r in held} else held
        # Строку не переписывают копией «наборы + ADMIN»: её только поднимают до ADMIN по каждому
        # разделу (ручное повышение остаётся, ручное понижение до ADMIN не ниже).
        matrix = await _raised_to_admin(session, user.id, held)
        await guard_holders(
            session, [HolderAfter(user.id, True, bool(user.is_service), True, matrix)]
        )
        derived = derive_access([RoleGrant(dict(matrix[0]), tuple(matrix[1]), None)])
        await prepo.set_user_roles(session, user.id, [r.id for r in held], None)
        await prepo.write_personal_matrix(session, user.id, matrix, None)
        user.platform_access = list(derived.platform_access)
        user.erp_role_codes = list(derived.erp_role_codes)
        await repo.set_roles(session, user.id, [derived.crm_role], None)
        await _publish_admin(session, user, held, fields_before)
        return user.id
    roles = set(await repo.roles_of(session, user.id)) | {"admin"}
    await repo.set_roles(session, user.id, sorted(roles), None)
    await _publish_admin(session, user, held, fields_before)
    return user.id


async def _publish_admin(
    session: AsyncSession,
    user: User,
    held: Sequence[PlatformRole],
    fields_before: dict[str, Any] | None,
) -> None:
    """Первый администратор или восстановление (CLI, мастер): событие — в той же транзакции.

    `fields_before` — срез полей снимка до изменения; `None` — сотрудник создан сейчас."""
    system = Actor.system()
    if fields_before is None:
        await bus_events.user_created(session, user, system)
        return
    changed = snapshots.changed_user_fields(
        fields_before,
        snapshots.user_fields(user, held, await prepo.roles_of_user(session, user.id)),
    )
    await bus_events.user_updated(session, user, system, changed)


async def _publish_change(
    session: AsyncSession,
    actor: Actor,
    user: User,
    before: UserView,
    after: UserView,
    changed: Sequence[str],
    transfer_to: int | None = None,
) -> None:
    """Изменение сотрудника на шину: отключение — `deactivated` (с принявшим его объекты, RESP-3b),
    прочее — снимок `updated`.

    `changed_fields` — все изменившиеся поля снимка (роли, системы, роли ERP, права EDS, ...):
    EDS проверяет право по проекции на момент запроса (sso-token.md)."""
    if before.is_active and not after.is_active:
        await bus_events.user_deactivated(session, user.id, actor, transfer_to_user_id=transfer_to)
    elif changed or audit_of(before) != audit_of(after):
        await bus_events.user_updated(session, user, actor, changed)


def _apply(user: User, patch: UserPatch) -> None:
    if patch.full_name is not None:
        user.full_name = patch.full_name.strip()
    if patch.is_active is not None:
        user.is_active = patch.is_active
    if patch.clear_tg_user_id:
        user.tg_user_id = None
        user.tg_username = None
        user.tg_linked_at = None
    elif patch.tg_user_id is not None:
        if patch.tg_user_id != user.tg_user_id:
            user.tg_username = None  # ник относился к прежнему аккаунту
            user.tg_linked_at = None  # привязал администратор
        user.tg_user_id = patch.tg_user_id
    if patch.platform_access is not None:
        user.platform_access = sorted(set(patch.platform_access) | {"crm"})
    if patch.erp_role_codes is not None:
        user.erp_role_codes = normalize_erp_roles(patch.erp_role_codes)
    if patch.position is not None:
        if patch.position_code is None and norm_text(patch.position) != norm_text(user.position):
            user.position_code = (
                None  # свободный текст вместо выбранной должности: код больше не верен
            )
        user.position = patch.position or None
    if patch.position_code is not None:
        user.position_code = patch.position_code.strip() or None
    if patch.language is not None:
        user.language = patch.language
    if patch.is_service is not None:
        user.is_service = patch.is_service


async def close_sessions(session: AsyncSession, user_id: int) -> datetime:
    """Смена или сброс пароля: refresh отозваны, выпущенные раньше токены больше не принимаются.

    Время — по часам приложения, как `iat` access-токенов и `created_at` новых refresh-токенов
    (часы БД с ними не сравниваются). Возвращает момент смены: сессия, которую нужно сохранить
    (смена пароля самим сотрудником), выпускается заново ровно на него."""
    changed = datetime.now(UTC)
    await revoke_tokens(session, user_id)
    await session.execute(
        update(User).where(User.id == user_id).values(password_changed_at=changed)
    )
    return changed


async def burn_link_tokens(session: AsyncSession, user_id: int) -> None:
    """Unused set-password links die with the old password or the account."""
    await session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
        .values(used_at=datetime.now(UTC))
    )


async def revoke_tokens(session: AsyncSession, user_id: int) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


async def _loaded_view(
    session: AsyncSession, user: User, roles: list[str] | None = None
) -> UserView:
    """Срез пользователя с его ролями CRM и Платформы и признаком задачи ERP в очереди."""
    view = view_of(
        user,
        roles if roles is not None else await repo.roles_of(session, user.id),
        await prepo.set_links_of_user(session, user.id),
        erp_pending=user.id in await repo.erp_sync_pending_ids(session, user.id),
        personal=next(iter(await prepo.roles_of_user(session, user.id)), None),
    )
    return with_position_names(view, await copy_in(session)) if user.position_code else view


_NEW_USER_STATE = AccessState(platform_access=("crm",), is_active=True, roles=(), full_name="")


async def _audit_access(
    session: AsyncSession, actor: Actor, user_id: int, before: AccessState, after: AccessState
) -> None:
    """Аудит выдачи и снятия доступа к ERP (`platform_access.granted|revoked`)."""
    action = access_audit_action(before, after)
    if action is not None:
        await audit.record(
            session,
            actor,
            action,
            "user",
            user_id,
            before={"platform_access": list(before.platform_access)},
            after={"platform_access": list(after.platform_access)},
        )
