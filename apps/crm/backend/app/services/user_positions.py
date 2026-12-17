"""Очередь «не из справочника» и привязка должностей (DM-POSITIONS-1, правило `raw_and_queue`).

Сводка — тексты должностей сотрудников без кода и число людей с каждым. Привязка одним действием
ставит код всем с этим текстом (без учёта регистра и крайних пробелов); права — как у обычной
правки карточки: «не выше своего уровня» проверяется по каждому сотруднику, недоступных не
привязываем и называем числом (без тихого пропуска).
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.bus import snapshots
from app.domain.errors import ForbiddenError, Reason, ValidationFailedError
from app.domain.staff_positions import find, norm_text, unlisted
from app.models.auth import User
from app.repositories import platform_roles as prepo
from app.security import audit
from app.security.audit import Actor
from app.services.erp_enqueue import ErpSyncEnqueue, enqueue_sync
from app.services.staff_positions import StaffPositionSource
from app.services.user_platform import enforce_target_limit


@dataclass(frozen=True, slots=True)
class UnlistedPosition:
    text: str
    count: int


@dataclass(frozen=True, slots=True)
class BindResult:
    bound: int
    skipped: int  # выше уровня правящего: не привязаны


def _people(users: list[User], text: str) -> list[User]:
    wanted = norm_text(text)
    return [u for u in users if not u.position_code and norm_text(u.position) == wanted]


class UserPositionService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        positions: StaffPositionSource,
        erp_sync: ErpSyncEnqueue | None = None,
    ) -> None:
        self._sessions = sessions
        self._positions = positions
        self._erp_sync = erp_sync

    async def _users(self, session: AsyncSession) -> list[User]:
        stmt = select(User).where(User.is_service.is_(False)).order_by(User.id)
        return list((await session.execute(stmt)).scalars())

    async def unlisted(self) -> list[UnlistedPosition]:
        """Тексты должностей без кода: «текст → число сотрудников»."""
        async with self._sessions() as session:
            users = await self._users(session)
        rows = unlisted(u.position for u in users if not u.position_code)
        return [UnlistedPosition(text, count) for text, count in rows]

    async def bind(self, actor: Actor, text: str, code: str) -> BindResult:
        """Привязать всех с этим текстом к должности `code` из справочника."""
        wanted = code.strip()
        found = find(wanted, await self._positions.get())
        if found is None:  # справочник могли только что дополнить: один раз читаем ERP заново
            found = find(wanted, await self._positions.refresh())
        if found is None or not found.is_active:
            raise ValidationFailedError(
                "position is not in the dictionary",
                field="code",
                reason=Reason.POSITION_UNKNOWN,
            )
        bound = skipped = 0
        to_sync: list[int] = []
        async with self._sessions() as session, session.begin():
            users = _people(await self._users(session), text)
            for user in users:
                try:
                    await enforce_target_limit(session, actor, user.id)
                except ForbiddenError:
                    skipped += 1
                    continue
                held = await prepo.set_links_of_user(session, user.id)
                personal = await prepo.roles_of_user(session, user.id)
                fields_before = snapshots.user_fields(user, held, personal)
                before = {"position": user.position, "position_code": user.position_code}
                user.position, user.position_code = found.name_ru, found.code
                await session.flush()
                after = {"position": user.position, "position_code": user.position_code}
                await audit.record(
                    session,
                    actor,
                    "user.position_link",
                    "user",
                    user.id,
                    before=before,
                    after=after,
                )
                changed = snapshots.changed_user_fields(
                    fields_before, snapshots.user_fields(user, held, personal)
                )
                if changed:
                    await bus_events.user_updated(session, user, actor, changed)
                if user.is_active and "erp" in (user.platform_access or []):
                    to_sync.append(user.id)  # ERP печатает должность по коду (SIGN-POS)
                bound += 1
        for user_id in to_sync:
            await enqueue_sync(self._sessions, self._erp_sync, "provision", user_id)
        return BindResult(bound=bound, skipped=skipped)
