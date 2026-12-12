"""Кто из отправителей личных сообщений боту — действующий сотрудник (TG-STAFF-DM-1).

Бот один для клиентов и сотрудников. Сотрудник с привязанным Telegram (`users.tg_user_id`,
`is_active`; служебные учётные записи — тоже сотрудники) не попадает в клиентский разговор.
Отключённый или отвязавший Telegram снова обычный отправитель.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import User


@dataclass(frozen=True, slots=True)
class StaffSender:
    user_id: int
    language: str


class StaffSenders:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def find(self, tg_user_id: int) -> StaffSender | None:
        async with self._sessions() as session:
            row = (
                await session.execute(
                    select(User.id, User.language).where(
                        User.tg_user_id == tg_user_id, User.is_active.is_(True)
                    )
                )
            ).first()
        return None if row is None else StaffSender(row.id, row.language)
