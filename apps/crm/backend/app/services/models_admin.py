"""Смена провайдера, модели и ключа роли из CRM (ADR-0020) — обёртка над API моделей LiteLLM.

Правило ключа: сохранённый ключ действует только для провайдера и адреса API, с которыми его
ввели. Без ввода ключа меняется лишь имя модели (прежняя deployment правится на месте, `PATCH`,
ключ из шлюза не читается); другой провайдер или другой адрес требуют ключ заново (AI-KEY-ONE-1).

Ключ провайдера уходит только в LiteLLM (шифруется там `LITELLM_SALT_KEY`); в нашу БД, аудит и
логи попадают лишь последние 4 символа. Замена = создать новую deployment алиаса, затем удалить
старые: запись с тем же алиасом в LiteLLM — вторая deployment группы, не замена (проверено).
"""

import asyncio
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from typing import Any, Final

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import (
    ConflictError,
    NotFoundError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.integrations.litellm import EMBED_ALIAS
from app.integrations.litellm_admin import (
    DefaultModel,
    Deployment,
    LiteLLMAdmin,
    LiteLLMAdminError,
)
from app.repositories import users as users_repo
from app.security import audit, reauth
from app.security.principal import Principal
from app.security.secrets_store import last4
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)

PROVIDERS: Final = ("anthropic", "gemini", "openai")
DIALOG_ALIAS: Final = "dialog-model"
# Параметры роли, не зависящие от провайдера: переносятся из значений по умолчанию.
CARRY_PARAMS: Final = ("timeout", "stream_timeout", "reasoning_effort")
_MODEL_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_BASE_RE: Final = re.compile(r"^https?://[^\s]{1,250}$")


@dataclass(frozen=True, slots=True)
class ModelChange:
    provider: str
    model: str
    api_key: str | None = None
    api_base: str | None = None


@dataclass(frozen=True, slots=True)
class ChangeOutcome:
    alias: str
    provider: str
    model: str
    key_source: str  # "crm" | "env"
    reindex_required: bool
    quality_check_recommended: bool


def normalize_model(provider: str, model: str) -> str:
    """Имя модели без префикса провайдера — единственное место, где разбирается ввод поля «Модель».

    Принимает `claude-x` и `anthropic/claude-x` (ведущий `<провайдер>/` выбранного провайдера
    снимается). Префикс другого провайдера и мусор — `ValidationFailedError(field="model")`.
    """
    name = model.strip()
    head, sep, rest = name.partition("/")
    if sep and head.lower() == provider:
        name = rest
        head = name.partition("/")[0]
    if head.lower() in PROVIDERS and "/" in name:
        # `openai/gpt-x` при выбранном `anthropic` или `anthropic/anthropic/x`.
        raise ValidationFailedError("model id has a provider prefix", field="model")
    if not _MODEL_RE.match(name):
        raise ValidationFailedError("model id is invalid", field="model")
    return name


def validate(change: ModelChange) -> ModelChange:
    """Проверить ввод и вернуть его в канонической форме (имя модели без префикса провайдера)."""
    if change.provider not in PROVIDERS:
        raise ValidationFailedError("unknown provider", field="provider")
    model = normalize_model(change.provider, change.model)
    if change.api_base is not None and not _BASE_RE.match(change.api_base):
        raise ValidationFailedError("api base is invalid", field="api_base")
    if change.api_key is not None and not 8 <= len(change.api_key) <= 512:
        raise ValidationFailedError("api key is invalid", field="api_key")
    return replace(change, model=model)


def build_params(
    alias: str, change: ModelChange, defaults: Mapping[str, DefaultModel]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Параметры новой deployment: модель, введённый ключ, общие параметры и адрес.

    `model_info` берётся из значения по умолчанию с той же моделью (флаги вроде
    `supports_adaptive_thinking`, цены), иначе пуст — тогда действует карта моделей LiteLLM.
    """
    if not change.api_key:
        raise _key_required()
    full_model = f"{change.provider}/{change.model}"
    base = defaults[alias].litellm_params
    params: dict[str, Any] = {k: base[k] for k in CARRY_PARAMS if k in base}
    params["model"] = full_model
    params["api_key"] = change.api_key
    if change.api_base:
        params["api_base"] = change.api_base
    info = next((dict(d.model_info) for d in defaults.values() if d.model == full_model), {})
    return params, info


def _key_required() -> ValidationFailedError:
    return ValidationFailedError(
        "api key is required", reason=Reason.MODEL_KEY_REQUIRED, field="api_key"
    )


def _same_place(change: ModelChange, deployments: list[Deployment]) -> bool:
    """Тот же провайдер и тот же адрес API, что у всех deployment роли."""
    return bool(deployments) and all(
        _split(d.model or "")[0] == change.provider and d.api_base == change.api_base
        for d in deployments
    )


def _split(model: str) -> tuple[str, str]:
    provider, _, name = model.partition("/")
    return provider, name


class ModelsAdminService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        admin: LiteLLMAdmin,
        defaults: Mapping[str, DefaultModel],
        invalidate: Callable[[], None],
        lockout: reauth.LockoutPolicy | None = None,
        new_id: Callable[[str], str] | None = None,
        settings_service: SettingsService | None = None,
        retry_pause_s: float = 0.5,
    ) -> None:
        self._sessions = sessions
        self._admin = admin
        self._defaults = defaults
        self._invalidate = invalidate
        self._lockout = lockout or reauth.LockoutPolicy()
        self._new_id = new_id or (lambda alias: f"rt-{alias}-{secrets.token_hex(4)}")
        self._settings = settings_service
        self._retry_pause_s = retry_pause_s

    async def change(
        self, who: Principal, alias: str, change: ModelChange, password: str
    ) -> ChangeOutcome:
        self._known(alias)
        change = validate(change)
        await self._reauth(who.user_id, password)
        if change.api_key is None:
            old = await self._deployments_of(alias)
            if not _same_place(change, old):
                raise _key_required()
            return await self._repoint(who, alias, change, old)
        params, info = build_params(alias, change, self._defaults)
        return await self._replace(who, alias, params, info, "crm", "model.update")

    async def _deployments_of(self, alias: str) -> list[Deployment]:
        """Deployment алиаса в БД шлюза; заданный конфигом прокси из CRM не меняется."""
        found = [d for d in await self._admin_call(self._admin.deployments) if d.alias == alias]
        if any(not d.in_db for d in found):
            raise ConflictError("alias is defined in litellm config", reason=Reason.MODEL_IN_CONFIG)
        return found

    async def _repoint(
        self, who: Principal, alias: str, change: ModelChange, old: list[Deployment]
    ) -> ChangeOutcome:
        """Другая модель того же провайдера по тому же адресу: ключ и адрес роли не меняются."""
        full_model = f"{change.provider}/{change.model}"
        params = {"model": full_model}
        info = next(
            (dict(d.model_info) for d in self._defaults.values() if d.model == full_model), {}
        )
        old_models = {d.model for d in old}
        if old_models != {full_model}:
            # Цена прежней модели к новой не относится: неизвестная — берётся из карты шлюза.
            for price in ("input_cost_per_token", "output_cost_per_token"):
                info.setdefault(price, None)
        for dep in old:
            await self._admin_call(partial(self._admin.update, dep.id, params, info))
        self._invalidate()
        source = "env"
        if self._settings is not None:
            mask = (await self._settings.get()).integrations.model_keys.get(alias)
            source = mask.source if mask else "env"
        # В журнал — то, что действует после смены, а не только отправленное в шлюз.
        in_force = {**params, "api_base": change.api_base}
        await self._audit(who, alias, old, in_force, "kept", "model.update")
        logger.info(
            "model_changed", alias=alias, provider=change.provider, model=change.model, key="kept"
        )
        return ChangeOutcome(
            alias=alias,
            provider=change.provider,
            model=change.model,
            key_source=source,
            reindex_required=alias == EMBED_ALIAS and old_models != {full_model},
            quality_check_recommended=alias == DIALOG_ALIAS,
        )

    async def change_provider_key(
        self, who: Principal, provider: str, api_key: str, password: str
    ) -> list[ChangeOutcome]:
        """Новый ключ провайдера на все его роли разом: один пароль и аудит, без частичного итога.

        Модели ролей не меняются, меняется только ключ. Сначала создаются новые deployment всех
        ролей, и только когда все созданы — удаляются прежние; сбой посередине откатывает
        созданное (прежние остаются нетронутыми). Ключ уходит только в LiteLLM, в аудит и
        настройки — последние 4 символа.
        """
        if provider not in PROVIDERS:
            raise ValidationFailedError("unknown provider", field="provider")
        if not 8 <= len(api_key) <= 512:
            raise ValidationFailedError("api key is invalid", field="api_key")
        await self._reauth(who.user_id, password)
        found = await self._admin_call(self._admin.deployments)
        roles: dict[str, list[Deployment]] = {}
        for dep in found:
            if dep.model and _split(dep.model)[0] == provider and dep.alias in self._defaults:
                roles.setdefault(dep.alias, []).append(dep)
        if not roles:
            raise NotFoundError("provider has no roles")
        if any(not d.in_db for deps in roles.values() for d in deps):
            raise ConflictError("alias is defined in litellm config", reason=Reason.MODEL_IN_CONFIG)
        prepared = {
            alias: build_params(
                alias,
                ModelChange(provider, _split(str(deps[0].model))[1], api_key=api_key),
                self._defaults,
            )
            for alias, deps in roles.items()
        }
        created: list[str] = []
        try:
            for alias, (params, info) in prepared.items():
                new_id = self._new_id(alias)
                await self._admin_call(
                    partial(self._admin.create, new_id, alias, params, info), secret=api_key
                )
                created.append(new_id)
        except UpstreamUnavailableError:
            for model_id in created:  # откат: прежние deployment остаются как были
                with suppress(UpstreamUnavailableError):
                    await self._admin_call(partial(self._admin.delete, model_id))
            raise
        # Новые deployment уже действуют: аудит и маски — до удаления прежних, чтобы сбой удаления
        # не оставил смену ключа без следа в журнале.
        self._invalidate()
        await self._audit_provider_key(who, provider, sorted(roles), api_key)
        await self._remember_keys(who, sorted(roles), api_key)
        leftover: list[str] = []
        for deps in roles.values():
            for dep in deps:
                if not await self._delete_with_retry(dep.id):
                    leftover.append(dep.id)  # остальные роли досчитываем, не обрываем на первой
        if leftover:
            # Ключ уже сменён (новые deployment действуют): успех с хвостом в журнале; прежние
            # настройки снимет повторная смена ключа или ручная чистка в LiteLLM.
            logger.warning("provider_key_old_deployments_left", provider=provider, ids=leftover)
        logger.info("provider_key_changed", provider=provider, aliases=sorted(roles))
        return [
            ChangeOutcome(
                alias=alias,
                provider=provider,
                model=_split(str(prepared[alias][0]["model"]))[1],
                key_source="crm",
                reindex_required=False,
                quality_check_recommended=False,
            )
            for alias in sorted(roles)
        ]

    async def _delete_with_retry(self, model_id: str) -> bool:
        """Прежний deployment удаляется с одним повтором после паузы; `False` — не удалось."""
        for attempt in range(2):
            try:
                await self._admin_call(partial(self._admin.delete, model_id))
            except UpstreamUnavailableError:
                if attempt == 0 and self._retry_pause_s > 0:
                    await asyncio.sleep(self._retry_pause_s)
                continue
            return True
        return False

    async def reset(self, who: Principal, alias: str, password: str) -> ChangeOutcome:
        default = self._known(alias)
        await self._reauth(who.user_id, password)
        return await self._replace(
            who, alias, dict(default.litellm_params), dict(default.model_info), "env", "model.reset"
        )

    async def seed(self) -> list[str]:
        """Создать в БД LiteLLM отсутствующие алиасы из значений по умолчанию (идемпотентно)."""
        present = {d.alias for d in await self._admin_call(self._admin.deployments)}
        created: list[str] = []
        for alias, default in self._defaults.items():
            if alias in present:
                continue
            await self._admin_call(
                partial(
                    self._admin.create,
                    self._new_id(alias),
                    alias,
                    default.litellm_params,
                    default.model_info,
                )
            )
            created.append(alias)
        logger.info("litellm_seed_done", created=created)
        return created

    def _known(self, alias: str) -> DefaultModel:
        default = self._defaults.get(alias)
        if default is None:
            raise NotFoundError("unknown model alias")
        return default

    async def _replace(
        self,
        who: Principal,
        alias: str,
        params: dict[str, Any],
        info: dict[str, Any],
        source: str,
        action: str,
    ) -> ChangeOutcome:
        key = params.get("api_key")
        old = await self._deployments_of(alias)
        await self._admin_call(
            lambda: self._admin.create(self._new_id(alias), alias, params, info), secret=key
        )
        for dep in old:
            await self._admin_call(partial(self._admin.delete, dep.id))
        self._invalidate()
        provider, model = _split(str(params["model"]))
        await self._audit(who, alias, old, params, source, action)
        await self._remember_key(who, alias, source, key)
        logger.info("model_changed", alias=alias, provider=provider, model=model, key=source)
        old_models = {d.model for d in old}
        return ChangeOutcome(
            alias=alias,
            provider=provider,
            model=model,
            key_source=source,
            reindex_required=alias == EMBED_ALIAS and old_models != {params["model"]},
            quality_check_recommended=alias == DIALOG_ALIAS,
        )

    async def _remember_key(self, who: Principal, alias: str, source: str, key: object) -> None:
        """Маска ключа для экрана: источник и последние 4 символа; сам ключ нигде не хранится."""
        if self._settings is None:
            return
        mask = {
            "source": source,
            "last4": last4(str(key)) if source == "crm" and key else None,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        try:
            await self._settings.merge_map("integrations", "model_keys", {alias: mask}, who.user_id)
        except Exception:  # noqa: BLE001 — любой сбой записи: модель уже сменена, ответ не ломаем
            # Маска — справка для экрана; сбой её записи не должен давать 500.
            logger.warning("model_key_mask_not_saved", alias=alias, key=source, exc_info=False)

    async def _remember_keys(self, who: Principal, aliases: list[str], key: str) -> None:
        """Маски ключей ролей одной записью: источник и последние 4 символа."""
        if self._settings is None:
            return
        stamp = datetime.now(UTC).isoformat()
        masks = {a: {"source": "crm", "last4": last4(key), "updated_at": stamp} for a in aliases}
        try:
            await self._settings.merge_map("integrations", "model_keys", masks, who.user_id)
        except Exception:  # noqa: BLE001 — ключ уже применён, ответ не ломаем
            logger.warning("model_key_mask_not_saved", aliases=aliases, exc_info=False)

    async def _audit_provider_key(
        self, who: Principal, provider: str, aliases: list[str], key: str
    ) -> None:
        async with self._sessions() as session, session.begin():
            await audit.record(
                session,
                who.actor,
                "model.provider_key",
                "provider",
                provider,
                before=None,
                after={"aliases": aliases, "key": f"…{last4(key)}"},
            )

    async def _audit(
        self,
        who: Principal,
        alias: str,
        old: list[Deployment],
        params: Mapping[str, Any],
        source: str,
        action: str,
    ) -> None:
        key = str(params.get("api_key") or "")
        after = {
            "model": params["model"],
            "api_base": params.get("api_base"),
            "key": f"…{last4(key)}" if source == "crm" else source,
        }
        async with self._sessions() as session, session.begin():
            await audit.record(
                session,
                who.actor,
                action,
                "model",
                alias,
                before={"models": sorted(d.model or "" for d in old)},
                after=after,
            )

    async def _admin_call[T](self, call: Callable[[], Awaitable[T]], secret: object = None) -> T:
        try:
            return await call()
        except LiteLLMAdminError as exc:
            detail = exc.detail
            if isinstance(secret, str) and secret and not secret.startswith("os.environ/"):
                detail = detail.replace(secret, "***")
            raise UpstreamUnavailableError(
                "litellm rejected the change", reason=Reason.LITELLM_UNAVAILABLE, detail=detail
            ) from exc

    async def _reauth(self, user_id: int, password: str) -> None:
        async with self._sessions() as session, session.begin():
            user = await users_repo.get(session, user_id, for_update=True)
            if user is None:
                raise ValidationFailedError(
                    "password is wrong", reason=Reason.WRONG_PASSWORD, field="password"
                )
            failure = reauth.check(user, password, datetime.now(UTC), self._lockout)
        if failure is not None:
            raise failure
