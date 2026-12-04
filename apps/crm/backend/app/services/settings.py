"""Настройки из таблицы `settings` с TTL-кэшем (SPEC §5.7, PLAN Фаза 2).

Значения по умолчанию — в схемах (`app/schemas/settings.py`); строка таблицы
переопределяет ключ целиком. Невалидное значение в БД не роняет бота: берётся
значение по умолчанию, ошибка пишется в лог.
"""

import time
from collections.abc import Callable
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.domain.platform_links import LinkBase
from app.domain.public_urls import is_schema_default
from app.models.leads import Setting
from app.schemas.settings import SETTINGS_MODELS, AppSettings, CompanySettings
from app.security import audit
from app.security.audit import Actor
from app.security.pii import DEFAULT_POLICY
from app.services import company_letterhead

logger = structlog.get_logger(__name__)

AI_KEY = "ai"
COMPANY_KEY = "company"


class UnknownSettingError(KeyError):
    """Ключ настроек не описан в SETTINGS_MODELS."""


class SettingsService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        ttl_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        crm_base_url_default: str | None = None,
        platform_url: str | None = None,
        cabinet_url_default: str | None = None,
    ) -> None:
        self._sessions = session_factory
        self._crm_base_url_default = crm_base_url_default
        self._cabinet_url_default = cabinet_url_default
        self._platform_url = platform_url
        self._ttl = ttl_s
        self._clock = clock
        self._cached: AppSettings | None = None
        self._stored: AppSettings | None = None
        self._loaded_at = 0.0

    async def get(self) -> AppSettings:
        return (await self._snapshot())[1]

    async def links(self) -> LinkBase:
        """Адреса для ссылок уведомлений: Платформа (окружение) и старая CRM («Компания»)."""
        return LinkBase(self._platform_url, (await self.get()).company.crm_base_url)

    async def _snapshot(self) -> tuple[AppSettings, AppSettings]:
        """(сохранённые значения, эффективные с подменой из окружения), кэш по TTL."""
        fresh = self._clock() - self._loaded_at < self._ttl
        if fresh and self._cached is not None and self._stored is not None:
            return self._stored, self._cached
        async with self._sessions() as session:
            rows = (await session.scalars(select(Setting))).all()
            letterhead = await company_letterhead.current(session)
        self._stored = _merge({row.key: row.value for row in rows})
        self._cached = _with_letterhead(
            _with_env_defaults(self._stored, self._crm_base_url_default, self._cabinet_url_default),
            letterhead,
        )
        self._loaded_at = self._clock()
        return self._stored, self._cached

    async def raw(self) -> dict[str, dict[str, Any]]:
        """Сохранённые значения всех ключей (для API и формы «Настройки»), без подмены из окружения.

        Адрес CRM из окружения подставляет только `get()` (потребители); форма его не видит, поэтому
        сохранение секции «Компания» не фиксирует выведенный адрес в БД.
        """
        current, _ = await self._snapshot()
        return {key: getattr(current, key).model_dump(mode="json") for key in SETTINGS_MODELS}

    async def update(
        self, key: str, value: dict[str, Any], user_id: int | None, actor: Actor | None = None
    ) -> BaseModel:
        """Сохранить ключ целиком (валидация схемой). С `actor` — запись в audit_log."""
        model = SETTINGS_MODELS.get(key)
        if model is None:
            raise UnknownSettingError(key)
        validated = model.model_validate(value)
        payload = validated.model_dump(mode="json")
        before = (await self.raw()).get(key) if actor is not None else None
        async with self._sessions() as session, session.begin():
            await self._upsert(session, key, payload, user_id)
            if actor is not None:
                await audit.record(
                    session, actor, "settings.update", "settings", key, before=before, after=payload
                )
            if key == AI_KEY:
                # PD-BIZ: EDS держит проекцию политики; событие — в транзакции сохранения.
                await bus_events.ai_policy_changed(
                    session, payload["pii_policy"], actor or Actor.system()
                )
            if key == COMPANY_KEY:
                # Н3a2: ERP держит проекцию названия и контактов (письма, документы, кабинет).
                await bus_events.company_profile_changed(session, payload, actor or Actor.system())
        self.invalidate()
        return validated

    async def merge_map(
        self, key: str, field: str, entries: dict[str, Any], user_id: int | None
    ) -> BaseModel:
        """Дописать записи в поле-словарь ключа настроек, не трогая остальные поля.

        Строка читается в транзакции с блокировкой (`FOR UPDATE`) и мимо кэша процесса: поля,
        которые другой запрос изменил после заполнения кэша (адрес ERP, срок приёма прежнего
        секрета), не откатываются. Нет строки — берутся значения по умолчанию схемы.
        """
        model = SETTINGS_MODELS.get(key)
        if model is None:
            raise UnknownSettingError(key)
        async with self._sessions() as session, session.begin():
            row = await session.scalar(select(Setting).where(Setting.key == key).with_for_update())
            current = dict(row.value) if row is not None else {}
            current[field] = {**(current.get(field) or {}), **entries}
            validated = model.model_validate(current)
            await self._upsert(session, key, validated.model_dump(mode="json"), user_id)
        self.invalidate()
        return validated

    async def update_in(
        self, session: AsyncSession, key: str, value: dict[str, Any], user_id: int | None
    ) -> BaseModel:
        """Сохранить ключ в транзакции вызывающего (вместе с секретами и аудитом).

        Кэш настроек вызывающий сбрасывает сам — `invalidate()` после коммита.
        """
        model = SETTINGS_MODELS.get(key)
        if model is None:
            raise UnknownSettingError(key)
        validated = model.model_validate(value)
        await self._upsert(session, key, validated.model_dump(mode="json"), user_id)
        return validated

    @staticmethod
    async def _upsert(
        session: AsyncSession, key: str, payload: dict[str, Any], user_id: int | None
    ) -> None:
        stmt = insert(Setting).values(key=key, value=payload, updated_by=user_id)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[Setting.key],
                set_={
                    "value": payload,
                    "updated_by": user_id,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
        )

    async def reset(self, key: str) -> bool:
        """Удалить сохранённое значение ключа — снова действуют значения по умолчанию из схемы.

        Нужно, когда новые тексты по умолчанию не видны: строка таблицы перекрывает ключ целиком.
        """
        if key not in SETTINGS_MODELS:
            raise UnknownSettingError(key)
        async with self._sessions() as session, session.begin():
            result = await session.execute(delete(Setting).where(Setting.key == key))
            if key == AI_KEY:
                await bus_events.ai_policy_changed(session, DEFAULT_POLICY, Actor.system())
            if key == COMPANY_KEY:
                default = CompanySettings().model_dump(mode="json")
                await bus_events.company_profile_changed(session, default, Actor.system())
        self.invalidate()
        return bool(getattr(result, "rowcount", 0))

    def invalidate(self) -> None:
        self._cached = None


def _with_letterhead(cfg: AppSettings, letterhead: dict[str, Any] | None) -> AppSettings:
    """Name, phone, site and address of the company come from the ERP letterhead (MAIL-SIG-1).

    ERP owns them; what is stored in `company` is only the fallback until the first snapshot
    arrives. Only filled values replace: an empty field in ERP does not blank a working fallback.
    """
    if not letterhead:
        return cfg
    blank = company_letterhead.blank_for(letterhead, "ru")
    update = {
        field: value
        for field, value in (
            ("name", blank.name),
            ("phone", blank.phone),
            ("site", blank.website),
            ("address", blank.legal_address),
        )
        if value.strip()
    }
    if not update:
        return cfg
    return cfg.model_copy(update={"company": cfg.company.model_copy(update=update)})


def _with_env_defaults(
    cfg: AppSettings, crm_base_url: str | None, cabinet_url: str | None = None
) -> AppSettings:
    """`company.crm_base_url` по умолчанию — публичный адрес CRM из окружения, а не `localhost`;
    пустой `company.cabinet_url` — адрес кабинета из окружения (D17G-3).

    Подменяется только заводское значение (ключа нет в БД, в адресе CRM `http://localhost`, адрес
    кабинета пуст); адрес, заданный админом, остаётся как есть. В БД ничего не пишется.
    """
    update: dict[str, str] = {}
    if crm_base_url and is_schema_default(cfg.company.crm_base_url):
        update["crm_base_url"] = crm_base_url
    if cabinet_url and not cfg.company.cabinet_url.strip():
        update["cabinet_url"] = cabinet_url
    if not update:
        return cfg
    company = cfg.company.model_copy(update=update)
    return cfg.model_copy(update={"company": company})


def _merge(rows: dict[str, dict[str, Any]]) -> AppSettings:
    values: dict[str, Any] = {}
    for key, model in SETTINGS_MODELS.items():
        if key not in rows:
            continue
        try:
            values[key] = model.model_validate(rows[key], context={"lenient": True})
        except ValidationError as exc:
            logger.error("settings_invalid_value_ignored", key=key, errors=exc.error_count())
    return AppSettings(**values)
