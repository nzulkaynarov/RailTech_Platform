"""Сбор фактов о внешних сервисах и вычисление статусов (M3-CRM-12, ADR-0024).

Каждая проба — со своим таймаутом; любая неожиданная ошибка пробы даёт `unknown` с её классом,
а не роняет весь проход. Платных вызовов моделей нет: вендоры — по журналу шлюза и его бюджетам.
Медленные части (SMTP-соединение, место в бакетах, сутки журнала) делает тяжёлый проход раз в
15 мин; дешёвый проход переносит их последний итог из `previous` (метрики последней
тяжёлой проверки).
"""

import asyncio
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import structlog
from pydantic import SecretStr

from app.config import Settings
from app.domain import external_ai_replies as ai_rules
from app.domain import external_erp_events as erp_events_rules
from app.domain import external_erp_handoff as erp_handoff_rules
from app.domain import external_erp_reported as erp_reported_rules
from app.domain import external_erp_sync as erp_sync_rules
from app.domain import external_infra as infra_rules
from app.domain import external_offsite as offsite_rules
from app.domain import external_status as rules
from app.domain import external_vendor as vendor_rules
from app.domain import system_status
from app.domain.external_registry import vendor_of
from app.domain.external_status import CheckResult, HttpFacts, Metric
from app.domain.platform_roles import eds_catalog_fingerprint
from app.domain.system_status import ErpFacts
from app.integrations import external_probes as probes
from app.integrations.litellm_admin import LiteLLMAdmin, ProviderBudget
from app.integrations.litellm_catalog import ModelCatalog
from app.integrations.redis_probe import RedisProbe
from app.integrations.redis_probe import probe as redis_probe_run
from app.integrations.s3 import ObjectStorage
from app.integrations.smtp import SmtpProbeError
from app.integrations.telegram import resolve_token
from app.models.system import IdentityCatalogState
from app.repositories import external_services as repo
from app.repositories import monitoring as monitoring_repo
from app.security.secrets_store import SecretsStore
from app.services import backups as backup_rules
from app.services import identity_catalog
from app.services.ai_spend import SpendLogSource
from app.services.backups import BackupReader
from app.services.external_services import offsite as offsite_reader
from app.services.external_services import wal as wal_reader
from app.services.external_services.providers import providers as alias_providers
from app.services.mail import MailService
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)
Run = Literal["cheap", "heavy", "manual"]
# Запрос к внешнему сервису с сервера бывает медленнее 3–5 с (каждый 5–6-й к api.telegram.org или
# api.anthropic.com): короткий таймаут давал ложный `fail` и серию «Сбой/Восстановлено».
HTTP_TIMEOUT_S = 12.0
PROBE_TIMEOUT_S = 30.0
# До признания `fail` проверка с транзиентной причиной (сеть, сервис не ответил) идёт ещё раз.
RETRY_CAUSES = frozenset({"network", "server_down", "gateway_db", "cert", "probe_crashed"})
RETRY_DELAY_S = 1.0
WINDOW = timedelta(minutes=15)
DAY = timedelta(hours=24)
_DAY_KEYS = (
    "calls_24h",
    "failures_24h",
    "error_rate_24h",
    "p95_ms_24h",
    "spend_24h_usd",
    "fallback_24h",
)
_CARRY_PREFIXES = ("bucket.", "_smtp")
# Повтор публикации прав EDS дешёвым проходом — не чаще раза в 5 минут (шину не долбим).
EDS_RETRY_EVERY = timedelta(minutes=5)
_EDS_RETRY_AT = "_eds_retry_at"
_EDS_ERROR = "_eds_error"


@dataclass
class Deps:
    config: Settings
    settings: SettingsService
    secrets: SecretsStore
    sessions: Any
    mail: MailService
    storage: ObjectStorage
    backups: BackupReader | None
    admin: LiteLLMAdmin
    spend_logs: SpendLogSource
    catalog: ModelCatalog
    erp_url: Callable[[], Awaitable[str]]
    transport: httpx.AsyncBaseTransport | None = None
    tls_probe: Callable[[str], Awaitable[probes.TlsProbe]] = probes.tls
    redis_probe: Callable[[str], Awaitable[RedisProbe]] = redis_probe_run
    # Права EDS (B-005): записанный отпечаток и публикация; по умолчанию — через `sessions`.
    eds_stored: Callable[[], Awaitable[tuple[str | None, int]]] | None = None
    eds_publish: Callable[[], Awaitable[identity_catalog.CatalogSyncResult]] | None = None
    # Значения по умолчанию алиасов: строки вендоров есть и при недоступном шлюзе.
    defaults: Path | None = None
    # Коннектор «ERP» настроен (адрес и токен из «Подключений» или `.env`); не задан — по адресу.
    erp_configured: Callable[[], Awaitable[bool]] | None = None
    # Последний ответ ERP на `GET /health` (кэш коннектора 30 с): из него — сервисы ERP (M3-ERP-06).
    erp_facts: Callable[[], Awaitable[ErpFacts]] | None = None
    # Пауза перед повтором проверки, давшей транзиентный `fail`; в тестах — 0.
    retry_delay_s: float = RETRY_DELAY_S


class Collector:
    def __init__(self, deps: Deps) -> None:
        self._d = deps

    async def providers(self) -> dict[str, str | None]:
        return await alias_providers(self._d.catalog, self._d.defaults)

    async def collect(
        self,
        keys: Collection[str],
        run: Run,
        now: datetime,
        previous: Mapping[str, Mapping[str, Metric]],
        disabled: frozenset[str],
    ) -> list[CheckResult]:
        heavy = run != "cheap"
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, transport=self._d.transport) as http:
            ctx = _Run(self._d, http, now, heavy, previous, disabled)
            results = await asyncio.gather(*(ctx.safe(key) for key in keys))
        return list(results)


class _Run:
    """Один проход: общие для вендоров данные (журнал, бюджеты, алиасы) — один раз."""

    def __init__(
        self,
        deps: Deps,
        http: httpx.AsyncClient,
        now: datetime,
        heavy: bool,
        previous: Mapping[str, Mapping[str, Metric]],
        disabled: frozenset[str],
    ) -> None:
        self.d, self.http, self.now, self.heavy = deps, http, now, heavy
        self.previous, self.disabled = previous, disabled
        self._vendor_data: asyncio.Task[_VendorData] | None = None

    async def safe(self, key: str) -> CheckResult:
        """Одна проверка; транзиентный `fail` (и сбой самой пробы) перепроверяется один раз."""
        result = await self._once(key)
        if result.status in ("fail", "unknown") and result.cause in RETRY_CAUSES:
            if self.d.retry_delay_s > 0:
                await asyncio.sleep(self.d.retry_delay_s)
            return await self._once(key)
        return result

    async def _once(self, key: str) -> CheckResult:
        try:
            return await asyncio.wait_for(self.check(key), PROBE_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 — сбой пробы не должен ронять проход
            logger.warning("external_check_failed", service=key, error=type(exc).__name__)
            return CheckResult(
                key,
                "unknown",
                "Проверка не выполнена — повторится автоматически",
                error=type(exc).__name__,
                metrics=wal_reader.remembered(self.previous.get(key, {})),
                cause="probe_crashed",
            )

    async def check(self, key: str) -> CheckResult:
        vendor = vendor_of(key)
        if vendor is not None:
            return await self.vendor(vendor)
        if key.startswith("tls."):
            return await self.tls(key.removeprefix("tls."))
        if key.startswith("erp."):
            return await self.erp_external(key)
        handler: dict[str, Callable[[], Awaitable[CheckResult]]] = {
            "telegram": self.telegram,
            "litellm": self.litellm,
            "langfuse": self.langfuse,
            "mail": self.mail,
            "mail_inbound": self.mail_inbound,
            "s3": self.s3,
            "docling": self.docling,
            "backup": self.backup,
            "erp_sync": self.erp_sync,
            "erp_handoff": self.erp_handoff,
            "ai_replies": self.ai_replies,
            "erp_events": self.erp_events,
            "wal_archive": self.wal_archive,
            "offsite_backup": self.offsite_backup,
            "redis_broker": self.redis_broker,
            "redis_cache": self.redis_cache,
            "bus_dlq": self.bus_dlq,
            "eds_rights": self.eds_rights,
        }
        return await handler[key]()

    async def telegram(self) -> CheckResult:
        token, source = await resolve_token(self.d.secrets, self.d.config)
        mode = self.d.config.telegram_mode
        if source == "none" or mode == "disabled":
            return rules.telegram(
                rules.TelegramFacts(configured=source != "none", mode=mode), self.now
            )
        p = await probes.telegram(
            self.http,
            token,
            self.d.config.telegram_api_base_url.strip().rstrip("/") or probes.TELEGRAM_API,
        )
        facts = rules.TelegramFacts(
            configured=True,
            mode=mode,
            error=p.error,
            detail=p.detail,
            username=p.username,
            pending_updates=p.pending_updates,
            webhook_url=p.webhook_url,
            last_error_message=p.last_error_message,
            last_error_at=p.last_error_at,
            latency_ms=p.latency_ms,
            config_url=self.d.config.telegram_webhook_url,
            webhook_error=p.webhook_error,
        )
        return rules.telegram(facts, self.now)

    async def litellm(self) -> CheckResult:
        base = str(self.d.config.litellm_base_url).rstrip("/")
        live = await probes.http_health(self.http, f"{base}/health/liveliness")
        db: str | None = None
        if live.error is None:
            headers = {
                "Authorization": f"Bearer {self.d.config.litellm_api_key.get_secret_value()}"
            }
            try:
                ready = await self.http.get(f"{base}/health/readiness", headers=headers)
                body = ready.json() if ready.status_code < 400 else {}
                db = body.get("db") if isinstance(body, dict) else None
            except (httpx.HTTPError, ValueError):
                db = None
        return rules.litellm(rules.GatewayFacts(live, db if isinstance(db, str) else None))

    async def vendor(self, vendor: str) -> CheckResult:
        data = await self._vendors()
        prev = self.previous.get(f"vendor.{vendor}", {})
        day = (
            vendor_rules.day_metrics(data.day.get(vendor))
            if data.day is not None
            else {k: prev.get(k) for k in _DAY_KEYS if k in prev}
        )
        budget = data.budgets.get(vendor)
        facts = vendor_rules.VendorFacts(
            vendor=vendor,
            logs_available=data.window is not None,
            window=(data.window or {}).get(vendor),
            budget_spend=budget.spend if budget else None,
            budget_limit=budget.limit if budget else None,
            day=day,
            disabled=f"vendor.{vendor}" in self.disabled,
            probe=data.probes.get(vendor, ()),
        )
        return vendor_rules.vendor(facts)

    async def _vendors(self) -> "_VendorData":
        if self._vendor_data is None:
            self._vendor_data = asyncio.ensure_future(self._load_vendors())
        return await self._vendor_data

    async def _load_vendors(self) -> "_VendorData":
        providers = await alias_providers(self.d.catalog, self.d.defaults)
        try:
            budgets = await self.d.admin.provider_budgets()
        except Exception as exc:  # noqa: BLE001 — бюджеты необязательны для статуса
            logger.info("provider_budgets_unavailable", error=type(exc).__name__)
            budgets = {}
        probes = await self._probe_problems(providers)
        start = self.now - (DAY if self.heavy else WINDOW)
        try:
            logs = await self.d.spend_logs.fetch(start, self.now)
        except Exception as exc:  # noqa: BLE001 — журнал недоступен → «нет данных»
            logger.info("vendor_logs_unavailable", error=type(exc).__name__)
            return _VendorData(None, None, budgets, probes)
        rows = [r for raw in logs.rows if (r := vendor_rules.to_call(raw, providers)) is not None]
        rows = vendor_rules.without_replaced_key(rows, await self._keys_changed(providers))
        window = vendor_rules.stats(rows, self.now - WINDOW)
        day = vendor_rules.stats(rows, self.now - DAY) if self.heavy else None
        return _VendorData(window, day, budgets, probes)

    async def _keys_changed(self, providers: Mapping[str, str | None]) -> dict[str, datetime]:
        """Провайдер → когда из Платформы в последний раз меняли ключ любой его роли."""
        out: dict[str, datetime] = {}
        for alias, mask in (await self.d.settings.get()).integrations.model_keys.items():
            provider = providers.get(alias)
            if provider and (provider not in out or mask.updated_at > out[provider]):
                out[provider] = mask.updated_at
        return out

    async def _probe_problems(
        self, providers: Mapping[str, str | None]
    ) -> dict[str, tuple[tuple[str, str], ...]]:
        """Провайдер → роли, где часовая проба моделей нашла кредиты/квоту или отклонённый ключ."""
        async with self.d.sessions() as session:
            problems = await repo.model_probe_problems(session)
        out: dict[str, list[tuple[str, str]]] = {}
        for alias, detail in sorted(problems.items()):
            provider = providers.get(alias)
            if provider:
                out.setdefault(provider, []).append((alias, detail))
        return {k: tuple(v) for k, v in out.items()}

    async def erp_external(self, key: str) -> CheckResult:
        """Сервис ERP (M3-ERP-06): состояние передаёт ERP в `GET /health`, CRM его не пробует."""
        if self.d.erp_facts is None:
            return CheckResult(key, "unknown", "Связь с ERP не настроена в этом процессе")
        return erp_reported_rules.erp_external(key, await self.d.erp_facts())

    async def erp_sync(self) -> CheckResult:
        """Итог синхронизации сотрудников с ERP (FIX-11): ошибки задач, не пробный запрос."""
        probe = self.d.erp_configured
        configured = await probe() if probe is not None else bool(await self.d.erp_url())
        async with self.d.sessions() as session:
            with_access, failed, last_error = await repo.erp_sync_stats(session)
        return erp_sync_rules.erp_sync(
            erp_sync_rules.ErpSyncFacts(configured, with_access, failed, last_error)
        )

    async def erp_handoff(self) -> CheckResult:
        """Итог передач клиентов в ERP (FIX-31): ошибки и зависшие в очереди, не пробный запрос."""
        probe = self.d.erp_configured
        configured = await probe() if probe is not None else bool(await self.d.erp_url())
        async with self.d.sessions() as session:
            stats = await repo.erp_handoff_stats(session, self.now)
        return erp_handoff_rules.erp_handoff(
            erp_handoff_rules.ErpHandoffFacts(
                configured, stats.failed, stats.stuck, stats.pending, stats.last_error
            )
        )

    async def ai_replies(self) -> CheckResult:
        """Ответы бота клиентам за 5 минут: сбои агента и успешные ответы (без вызова моделей)."""
        window = timedelta(minutes=ai_rules.WINDOW_MINUTES)
        async with self.d.sessions() as session:
            facts = await repo.ai_reply_stats(session, self.now - window, self.now - DAY)
        return ai_rules.ai_replies(facts, self.now)

    async def erp_events(self) -> CheckResult:
        """Итог обмена событиями с ERP на шине: недоставленные, упавшие, зависшие."""
        async with self.d.sessions() as session:
            stats = await repo.erp_events_stats(session, self.now)
        return erp_events_rules.erp_events(
            erp_events_rules.ErpEventsFacts(stats.dead, stats.failed, stats.stuck, stats.last_error)
        )

    async def bus_dlq(self) -> CheckResult:
        """Недоставленное на шине (кроме ERP): счётчик за неделю; «Сломано» — по общей политике."""
        async with self.d.sessions() as session:
            stats = await repo.bus_dlq_stats(session, self.now)
        return infra_rules.bus_dlq(
            infra_rules.BusDlqFacts(stats.dead, stats.failed, stats.last_error)
        )

    async def eds_rights(self) -> CheckResult:
        """Права EDS опубликованы под действующим отпечатком каталога? Нет — повторяем публикацию
        здесь же (самолечение: воркер при старте мог упасть из-за шины), не чаще `EDS_RETRY_EVERY`;
        «Перепроверить» и тяжёлый проход повторяют сразу. Сбой — причина `eds_rights` (B-005)."""
        current = eds_catalog_fingerprint()
        stored, users = await self._eds_stored()
        if stored == current:
            return infra_rules.eds_rights(infra_rules.EdsRightsFacts(stored, current, users))
        prev = self.previous.get("eds_rights", {})
        last_try = _when(prev.get(_EDS_RETRY_AT))
        prev_error = prev.get(_EDS_ERROR)
        carried = {
            _EDS_RETRY_AT: last_try.isoformat() if last_try else None,
            _EDS_ERROR: prev_error if isinstance(prev_error, str) else None,
        }
        if not (self.heavy or last_try is None or self.now - last_try >= EDS_RETRY_EVERY):
            facts = infra_rules.EdsRightsFacts(stored, current, users, error=carried[_EDS_ERROR])
            return _with_metrics(infra_rules.eds_rights(facts), carried)
        error: str | None = None
        outcome: identity_catalog.CatalogSyncResult | None = None
        try:
            outcome = await self._eds_publish()
        except Exception as exc:  # noqa: BLE001 — любой сбой публикации — причина строки, не обвал
            error = type(exc).__name__
            logger.warning("eds_rights_republish_failed", error=type(exc).__name__, source="check")
        if outcome is not None and outcome.skipped_locked:
            error = "skipped_locked"
        if error is None:
            done = infra_rules.EdsRightsFacts(
                stored, current, outcome.users if outcome else users, outcome is not None
            )
            return _with_metrics(
                infra_rules.eds_rights(done), {_EDS_RETRY_AT: None, _EDS_ERROR: None}
            )
        failed = infra_rules.EdsRightsFacts(stored, current, users, error=error)
        return _with_metrics(
            infra_rules.eds_rights(failed), {_EDS_RETRY_AT: self.now.isoformat(), _EDS_ERROR: error}
        )

    async def _eds_stored(self) -> tuple[str | None, int]:
        if self.d.eds_stored is not None:
            return await self.d.eds_stored()
        async with self.d.sessions() as session:
            row = await session.get(IdentityCatalogState, identity_catalog.EDS_KEY)
        return (row.fingerprint, row.published_users) if row is not None else (None, 0)

    async def _eds_publish(self) -> identity_catalog.CatalogSyncResult:
        if self.d.eds_publish is not None:
            return await self.d.eds_publish()
        return await identity_catalog.ensure_eds_rights_published(self.d.sessions)

    async def wal_archive(self) -> CheckResult:
        cfg = self.d.config
        previous = self.previous.get("wal_archive", {})
        facts, carry = await wal_reader.read(
            self.d.storage,
            cfg.s3_bucket_wal,
            cfg.wal_s3_prefix,
            previous,
            refresh_base=self.heavy,
            now=self.now,
        )
        return _with_metrics(infra_rules.wal_archive(facts, self.now), carry)

    async def offsite_backup(self) -> CheckResult:
        """Внешняя копия на Google Drive (OPS-GDRIVE): отметка сервиса offsite-backup, без Drive."""
        facts = await offsite_reader.read(self.d.storage, self.d.config.s3_bucket_offsite)
        tz = (await self.d.settings.get()).business_hours.timezone
        return offsite_rules.offsite_backup(facts, self.now, tz)

    async def redis_broker(self) -> CheckResult:
        return await self._redis(infra_rules.REDIS_BROKER, self.d.config.redis_broker_url)

    async def redis_cache(self) -> CheckResult:
        return await self._redis(infra_rules.REDIS_CACHE, self.d.config.redis_cache_url)

    async def _redis(self, key: str, url: SecretStr) -> CheckResult:
        address = url.get_secret_value()
        if not address:
            return infra_rules.redis(infra_rules.RedisFacts(key, configured=False), self.now)
        found = await self.d.redis_probe(address)
        return infra_rules.redis(
            infra_rules.RedisFacts(key, True, found.error, found.latency_ms, found.info), self.now
        )

    async def langfuse(self) -> CheckResult:
        """Журнал ИИ: сервис журнала и ключи, подключение моделей к нему, свежесть записей."""
        cfg = self.d.config
        secret = cfg.langfuse_secret_key.get_secret_value()
        if not cfg.langfuse_public_key or not secret:
            return rules.langfuse(rules.LangfuseFacts(configured=False))
        host = str(cfg.langfuse_host)
        health, keys_ok = await probes.langfuse(self.http, host, cfg.langfuse_public_key, secret)
        if (
            health.error is not None or keys_ok is False
        ):  # дальше смотреть нечего: сначала чинится сам журнал
            return rules.langfuse(rules.LangfuseFacts(True, health, keys_ok))
        try:
            handler, keys = await self.d.admin.journal_callbacks()
        except Exception as exc:  # noqa: BLE001 — сервис моделей недоступен: строка «Шлюз моделей» скажет почему
            logger.info("ai_journal_gateway_unavailable", error=type(exc).__name__)
            return rules.langfuse(rules.LangfuseFacts(True, health, keys_ok, gateway_known=False))
        last_call: datetime | None = None
        try:
            logs = await self.d.spend_logs.fetch(self.now - DAY, self.now)
            stamps = [at for raw in logs.rows if (at := vendor_rules.to_call(raw, {})) is not None]
            last_call = max((row.at for row in stamps), default=None)
        except Exception as exc:  # noqa: BLE001 — журнал расходов недоступен: свежесть не проверяем
            logger.info("ai_journal_logs_unavailable", error=type(exc).__name__)
        written: bool | None = None
        if handler and keys and last_call is not None:
            written = await probes.langfuse_written_since(
                self.http,
                host,
                cfg.langfuse_public_key,
                secret,
                last_call - rules.JOURNAL_STALE_AFTER,
            )
        facts = rules.LangfuseFacts(True, health, keys_ok, True, handler, keys, last_call, written)
        return rules.langfuse(facts)

    async def _worker_alive(self, session: Any) -> bool | None:
        """Сердцебиение воркера очереди; не удалось узнать — None."""
        try:
            return await monitoring_repo.worker_alive(session, self.now)
        except Exception:  # noqa: BLE001 — факт нужен только подсказке
            return None

    async def mail(self) -> CheckResult:
        connection = (await self.d.mail.resolution()).connection
        async with self.d.sessions() as session:
            st = await repo.mail_stats(session, self.now - DAY)
            alive = await self._worker_alive(session)
        prev = self.previous.get("mail", {})
        probe_error, probe_detail, latency = (
            _str(prev.get("_smtp")),
            _str(prev.get("_smtp_detail")),
            None,
        )
        if self.heavy and connection is not None:
            probe_error, probe_detail = None, None
            try:
                latency = (await self.d.mail.transport.check(connection)).latency_ms
            except SmtpProbeError as exc:
                probe_error, probe_detail = exc.kind, exc.detail
        facts = rules.MailFacts(
            configured=connection is not None,
            sent_24h=st.sent,
            failed_24h=st.failed,
            queued=st.queued,
            oldest_queued_at=st.oldest_queued_at,
            last_error=st.last_error,
            last_failed_at=st.last_failed_at,
            last_sent_at=st.last_sent_at,
            probe_error=probe_error if connection is not None else None,
            probe_detail=probe_detail,
            probe_latency_ms=latency,
            paused="mail" in self.disabled,
            worker_alive=alive,
        )
        result = rules.mail(facts, self.now)
        extra = {"_smtp": probe_error or "ok", "_smtp_detail": probe_detail}
        return _with_metrics(result, extra)

    async def mail_inbound(self) -> CheckResult:
        """Приём почты (W18A-P2): итог последнего опроса ящика, без своего входа в ящик."""
        from app.domain.external_mail_inbound import InboundFacts, mail_inbound
        from app.integrations.imap import resolve_imap
        from app.repositories import inbound_mail as mail_repo
        from app.services.imap_connector import summary

        resolved = await resolve_imap(self.d.secrets, self.d.settings)
        async with self.d.sessions() as session:
            names = [f.name for f in resolved.folders]
            state = summary(await mail_repo.mailboxes(session, names))
            waiting = await mail_repo.count(session, "new")
            alive = await self._worker_alive(session)
        facts = InboundFacts(
            configured=resolved.connection is not None,
            last_poll_at=state.last_poll_at if state else None,
            last_ok_at=state.last_ok_at if state else None,
            error_kind=state.last_error_kind if state else None,
            error=state.last_error if state else None,
            waiting=waiting,
            worker_alive=alive,
            warn_after=timedelta(minutes=self.d.config.imap_warn_after_minutes),
        )
        return mail_inbound(facts, self.now)

    async def s3(self) -> CheckResult:
        endpoint = str(self.d.config.s3_endpoint).rstrip("/")
        health = await probes.http_health(self.http, f"{endpoint}/health")
        prev = self.previous.get("s3", {})
        usage: dict[str, Metric] = {k: v for k, v in prev.items() if k.startswith(_CARRY_PREFIXES)}
        if self.heavy and health.error is None:
            usage = await self._bucket_usage()
        return rules.s3(health, usage)

    async def _bucket_usage(self) -> dict[str, Metric]:
        cfg = self.d.config
        out: dict[str, Metric] = {}
        for bucket in (cfg.s3_bucket_kb, cfg.s3_bucket_documents, cfg.s3_bucket_attachments):
            try:
                objects, size = await self.d.storage.bucket_usage(bucket)
            except Exception as exc:  # noqa: BLE001 — нет бакета/прав: место неизвестно
                logger.info("bucket_usage_failed", bucket=bucket, error=type(exc).__name__)
                continue
            out[f"bucket.{bucket}.bytes"] = size
            out[f"bucket.{bucket}.objects"] = objects
        return out

    async def docling(self) -> CheckResult:
        if self.d.config.docling_url is None:
            return rules.docling(None)
        base = str(self.d.config.docling_url).rstrip("/")
        return rules.docling(await probes.http_health(self.http, f"{base}/health"))

    async def backup(self) -> CheckResult:
        if self.d.backups is None:
            facts = system_status.BackupFacts(False, False, None, None)
            return rules.backup(system_status.backup(self.now, facts), None)
        state = await self.d.backups.status(limit=0)
        facts = backup_rules.facts(state, self.now)
        hours = (
            round((self.now - facts.last_success).total_seconds() / 3600, 1)
            if facts.last_success
            else None
        )
        return rules.backup(system_status.backup(self.now, facts), hours, facts)

    async def tls(self, name: str) -> CheckResult:
        url = await self._tls_url(name)
        host, not_applicable = rules.tls_target(url)
        if host is None:
            return rules.tls(rules.TlsFacts(name, None, not_applicable=not_applicable))
        p = await self.d.tls_probe(host)
        days = rules.tls_days_left(p.not_after, self.now) if p.not_after else None
        return rules.tls(rules.TlsFacts(name, host, None, days, p.not_after, p.error, p.detail))

    async def _tls_url(self, name: str) -> str:
        if name == "crm":
            return (await self.d.settings.get()).company.crm_base_url
        if name == "erp":
            return await self.d.erp_url()
        origins = self.d.config.cabinet_origins
        return origins[0] if origins else ""


@dataclass(frozen=True, slots=True)
class _VendorData:
    window: dict[str, vendor_rules.VendorStats] | None
    day: dict[str, vendor_rules.VendorStats] | None
    budgets: Mapping[str, ProviderBudget]
    probes: Mapping[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)


def _with_metrics(result: CheckResult, extra: Mapping[str, Metric]) -> CheckResult:
    return CheckResult(
        result.key,
        result.status,
        result.summary,
        result.error,
        result.hint,
        result.latency_ms,
        {**result.metrics, **extra},
        cause=result.cause,
    )


def _when(raw: Metric) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _str(raw: object) -> str | None:
    return raw if isinstance(raw, str) and raw and raw != "ok" else None


__all__ = ["Collector", "Deps", "HttpFacts", "Run"]
