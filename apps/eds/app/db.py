"""Подключение к PostgreSQL: async-движок SQLAlchemy и фабрика сессий."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(settings.sqlalchemy_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def advisory_xact_lock(session: AsyncSession, key: str) -> None:
    """Serialise transactions that share `key`, rows or no rows yet; released on commit or rollback."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


async def ping(engine: AsyncEngine) -> None:
    """Проверка доступности БД; бросает исключение при ошибке."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
