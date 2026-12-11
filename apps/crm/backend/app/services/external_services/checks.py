"""Проход проверок внешних сервисов (M3-CRM-12, ADR-0024; W15-H3): факты → строки проверок →
инциденты → причины и оповещения.

Запись проверок и переходы инцидентов — в одной транзакции под advisory-блокировкой (фоновая задача
и «Проверить сейчас» не открывают два инцидента). Сломанное перепроверяется с затуханием
(`external_cause.recheck_due`: 1, 2, 5, 7 мин, дальше раз в 7) и снимается само, когда проверка
проходит. Оповещения — по причине, не по сервису: одно «сломано» после 15 минут и одно
«восстановлено»; отметка `alerted_at` ставится в транзакции до отправки, поэтому параллельный
проход (кнопка «Проверить» рядом с минутной задачей) не пришлёт второе сообщение, а рестарт процесса
не обнуляет состояние. Недоступный Telegram или релей не откатывает записанное.
"""

from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain import external_cause as cause
from app.domain import external_incidents as inc
from app.domain.external_registry import registry
from app.domain.external_status import CAUSE_METRIC, CheckResult
from app.models.external_services import (
    ExternalCauseAlert,
    ExternalServiceCheck,
    ExternalServiceIncident,
)
from app.repositories import external_services as repo
from app.services.external_services.alerts import AlertSender
from app.services.external_services.collector import Collector, Run
from app.services.service_switches import SwitchBoard
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)
# Проверки, которые помнят своё место между проходами (WAL: каталог читается пачками): память
# берётся из их собственной последней записи любого уровня, а не из тяжёлой/ручной.
OWN_MEMORY = ("wal_archive",)
CHECKS_RETENTION = timedelta(days=8)
INCIDENTS_RETENTION = timedelta(days=90)
# «Восстановлено», не дошедшее сразу, повторяется не дольше этого срока после возврата.
RECOVERY_RETRY_WINDOW = timedelta(hours=6)
# Оповещение, которому некуда идти (пути выключены или нет адресатов), повторяется не чаще срока:
# не каждый проход, но достаточно скоро после того, как админ включил путь или добавил адрес.
UNREACHABLE_RETRY = timedelta(minutes=15)
Reconcile = Callable[[], Awaitable[object]]
Causes = Callable[[datetime], Awaitable[tuple[list[cause.Group], dict[str, cause.State]]]]


@dataclass(frozen=True, slots=True)
class _Pending:
    """Оповещение, которое надо отправить после коммита."""

    kind: str  # alert | restore
    cause_key: str
    row_id: int
    text: inc.AlertText
    service_keys: list[str]


class ExternalChecks:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        collector: Collector,
        alerts: AlertSender,
        settings: SettingsService,
        board: SwitchBoard,
        reconcile: Reconcile | None = None,
        on_recorded: Callable[[], None] | None = None,
        causes: Causes | None = None,
    ) -> None:
        self._sessions = sessions
        self._collector = collector
        self._alerts = alerts
        self._settings = settings
        self._board = board
        self._reconcile = reconcile
        self._on_recorded = on_recorded
        self._causes = causes
        # Следующая попытка по причине, у которой не было адресатов. В памяти процесса: после
        # рестарта первый проход пробует один раз и снова откладывает; миграции не нужно.
        self._held: dict[tuple[str, str], datetime] = {}

    async def run(
        self, run: Run, now: datetime, keys: Collection[str] | None = None
    ) -> list[CheckResult]:
        specs = registry(await self._collector.providers())
        explicit = keys is not None
        if keys is None:
            tier = "heavy" if run == "heavy" else "cheap"
            keys = [s.key for s in specs if tier in s.tiers]
        if run == "cheap" and self._reconcile is not None:
            await self._safe_reconcile()
        async with self._sessions() as session:
            previous = {k: dict(r.metrics) for k, r in (await repo.latest_probes(session)).items()}
            # Проверка с памятью места (WAL) пишется минутным уровнем: берём её последнюю запись
            # любого уровня, иначе каждая минута начинала бы с места ручной проверки.
            for k, r in (await repo.latest_memory(session, OWN_MEMORY)).items():
                previous[k] = dict(r.metrics)
        if run == "cheap" and not explicit:
            keys = await self._skip_backing_off(keys, now)
        disabled = await self._board.disabled_keys()
        results = await self._collector.collect(keys, run, now, previous, disabled)
        await self._record(results, run, now)
        if self._on_recorded is not None:
            self._on_recorded()
        await self._notify(now)
        if run == "heavy" and not explicit:
            await self._purge(now)
        return results

    async def recheck_broken(self, now: datetime) -> list[CheckResult]:
        """Перепроверить сломанные сервисы тяжёлого уровня по затуханию (дешёвые — минутный проход).

        Нужен для сервисов вроде сертификатов: без него упавшее «видно» бы только раз в 15 минут.
        """
        specs = registry(await self._collector.providers())
        heavy_only = [s.key for s in specs if "cheap" not in s.tiers]
        due = [*await self._due_failed(heavy_only, now), *await self._recovering(heavy_only, now)]
        if not due:
            return []
        return await self.run("heavy", now, keys=due)

    async def _failed_state(
        self, keys: Collection[str]
    ) -> tuple[dict[str, ExternalServiceCheck], dict[str, repo.FailStreak]]:
        async with self._sessions() as session:
            return await repo.latest_checks(session), await repo.fail_streaks(session, keys)

    async def _due_failed(self, keys: Collection[str], now: datetime) -> list[str]:
        latest, streaks = await self._failed_state(keys)
        return [
            k
            for k in keys
            if (row := latest.get(k)) is not None
            and row.status == "fail"
            and cause.recheck_due(_count(streaks, k), row.checked_at, now, _cause(row))
        ]

    async def _recovering(self, keys: Collection[str], now: datetime) -> list[str]:
        """Сервис только тяжёлого уровня после сбоя: пока «Восстановлено» ждёт 5 минут `ok`,
        проверка раз в минуту, а не раз в 15 (иначе возврат объявляется через 15–20 минут)."""
        async with self._sessions() as session:
            latest = await repo.latest_checks(session)
            open_ = await repo.open_incidents(session)
        return [
            k
            for k in keys
            if k in open_
            and (row := latest.get(k)) is not None
            and row.status == "ok"
            and now - row.checked_at >= timedelta(minutes=1) - cause.BACKOFF_SLACK
        ]

    async def _skip_backing_off(self, keys: Collection[str], now: datetime) -> list[str]:
        """Сломанное сервис перепроверяется по затуханию, остальное — каждую минуту."""
        latest, streaks = await self._failed_state(keys)
        out: list[str] = []
        for key in keys:
            row = latest.get(key)
            backing_off = (
                row is not None
                and row.status == "fail"
                and not cause.recheck_due(_count(streaks, key), row.checked_at, now, _cause(row))
            )
            if not backing_off:
                out.append(key)
        return out

    async def _safe_reconcile(self) -> None:
        if self._reconcile is None:
            return
        try:
            await self._reconcile()
        except Exception as exc:  # noqa: BLE001 — сверка выключателей не роняет проверки
            logger.warning("external_switch_reconcile_failed", error=type(exc).__name__)

    async def _record(self, results: Sequence[CheckResult], run: Run, now: datetime) -> None:
        async with self._sessions() as session, session.begin():
            await repo.lock(session)
            open_ = await repo.open_incidents(session, for_update=True)
            keys = [r.key for r in results]
            # Полосы до этой проверки: когда начался `fail` и когда начался `ok`.
            fails = await repo.fail_streaks(session, keys)
            oks = await repo.ok_since(session, keys)
            for result in results:
                session.add(_check_row(result, run, now))
                streak = fails.get(result.key)
                await _apply(
                    session,
                    open_.get(result.key),
                    result,
                    now,
                    fail_started=streak.since if streak else now,
                    ok_started=oks.get(result.key, now),
                )

    async def _notify(self, now: datetime) -> None:
        """Журнал причин и оповещения: по одному «сломано» (от 15 мин) и «восстановлено»."""
        if self._causes is None:
            return
        try:
            pending = await self._sync_causes(now)
        except Exception as exc:  # noqa: BLE001 — сбой журнала причин не роняет проход проверок
            logger.warning("external_causes_failed", error=type(exc).__name__)
            return
        for item in pending:
            held = (item.kind, item.cause_key)
            if (until := self._held.get(held)) is not None and now < until:
                await self._unclaim(item.row_id, item.kind)
                continue
            outcome = await self._alerts.send(item.text, item.cause_key)
            if outcome == "sent":
                self._held.pop(held, None)
                await self._mark_incidents(item, now)
                continue
            if outcome in ("no_paths", "no_recipients"):
                self._held[held] = now + UNREACHABLE_RETRY
            else:
                self._held.pop(held, None)
            await self._unclaim(item.row_id, item.kind)

    async def _sync_causes(self, now: datetime) -> list[_Pending]:
        assert self._causes is not None  # noqa: S101 — проверено в `_notify`
        groups, states = await self._causes(now)
        by_id = {g.id: g for g in groups}
        tz = (await self._settings.get()).business_hours.timezone
        pending: list[_Pending] = []
        async with self._sessions() as session, session.begin():
            await repo.lock(session)
            rows = await repo.open_causes(session, for_update=True)
            known = {
                k: cause.OpenCause(
                    k, r.started_at, r.alerted_at, tuple(r.service_keys), r.suppressed_at
                )
                for k, r in rows.items()
            }
            members = sorted({key for r in rows.values() for key in r.service_keys})
            plan = cause.plan_alerts(
                groups,
                known,
                states,
                now,
                ok_since=await repo.ok_since(session, members),
                recently_alerted=await repo.recently_alerted(session, now - cause.ALERT_COOLDOWN),
            )
            for step in plan:
                if step.kind == "open":
                    group = by_id[step.cause_key]
                    row = ExternalCauseAlert(
                        cause_key=step.cause_key,
                        started_at=step.started_at or now,
                        headline=group.headline,
                        service_keys=list(group.service_keys),
                    )
                    session.add(row)
                    await session.flush()
                    rows[step.cause_key] = row
                elif step.kind == "suppress":
                    # Сутки не прошли с прошлого «Сломано» по причине: серии писем нет, повтор виден
                    # как «Нестабильно» в «Здоровье», а в следующее «Сломано» войдёт счёт провалов.
                    rows[step.cause_key].suppressed_at = now
                elif step.kind == "alert":
                    row = rows[step.cause_key]
                    group = by_id[step.cause_key]
                    row.alerted_at = now  # «занято» до отправки: параллельный проход не повторит
                    prev, episodes = await repo.previous_alert(session, step.cause_key, row.id)
                    text = cause.broken_alert(
                        group,
                        row.started_at,
                        now,
                        tz,
                        repeats=episodes,
                        since_previous=now - prev.alerted_at if prev and prev.alerted_at else None,
                    )
                    pending.append(
                        _Pending("alert", step.cause_key, row.id, text, list(row.service_keys))
                    )
                else:
                    closing = rows[step.cause_key]
                    closing.ended_at = step.started_at or now
                    if step.kind == "close":
                        closing.recovery_alerted_at = now  # закрыто молча: «восстановлено» не нужно
            # «Восстановлено» — симметрично «сломано»: закрытые записи, о которых сообщали, а о
            # возврате ещё нет (в т. ч. не доставленные прошлым проходом), занимаем здесь и шлём
            # после коммита.
            for row in await repo.unannounced_recoveries(session, now - RECOVERY_RETRY_WINDOW):
                row.recovery_alerted_at = now
                lasted = (row.ended_at or now) - row.started_at
                text = cause.restored_alert(row.headline, lasted)
                pending.append(
                    _Pending("restore", row.cause_key, row.id, text, list(row.service_keys))
                )
        return pending

    async def _unclaim(self, row_id: int, kind: str) -> None:
        """Не дошло ни в Telegram, ни на почту — отметка снимается, следующий проход повторит."""
        async with self._sessions() as session, session.begin():
            row = await session.get(ExternalCauseAlert, row_id)
            if row is None:
                return
            if kind == "alert":
                row.alerted_at = None
            else:
                row.recovery_alerted_at = None

    async def _mark_incidents(self, item: _Pending, now: datetime) -> None:
        async with self._sessions() as session, session.begin():
            if item.kind == "alert":
                await repo.mark_incidents(session, item.service_keys, alerted=now)
            else:
                await repo.mark_incidents(session, item.service_keys, recovered=now)

    async def _purge(self, now: datetime) -> None:
        async with self._sessions() as session, session.begin():
            removed = await repo.purge(session, now - CHECKS_RETENTION, now - INCIDENTS_RETENTION)
        logger.info("external_checks_purged", removed=removed)


def _cause(row: ExternalServiceCheck) -> str | None:
    saved = (row.metrics or {}).get(CAUSE_METRIC)
    return saved if isinstance(saved, str) else None


def _count(streaks: dict[str, repo.FailStreak], key: str) -> int:
    streak = streaks.get(key)
    return streak.count if streak else 1


def _check_row(result: CheckResult, run: Run, now: datetime) -> ExternalServiceCheck:
    metrics = dict(result.metrics)
    if result.cause is not None:
        metrics[CAUSE_METRIC] = result.cause
    return ExternalServiceCheck(
        service_key=result.key,
        checked_at=now,
        tier=run,
        status=result.status,
        latency_ms=result.latency_ms,
        summary=result.summary,
        error=result.error,
        hint=result.hint,
        metrics=metrics,
    )


async def _apply(
    session: AsyncSession,
    row: ExternalServiceIncident | None,
    result: CheckResult,
    now: datetime,
    *,
    fail_started: datetime,
    ok_started: datetime,
) -> None:
    """Инцидент сервиса — журнал «с … по …»: открывает непрерывный `fail` ≥ 15 мин, закрывает
    непрерывный `ok` ≥ 5 мин; короткие провалы и возвраты инцидентов не создают."""
    state = None if row is None else inc.OpenIncident(row.id, row.started_at, row.alerted_at)
    step = inc.transition(
        state,
        result.status,
        sustained=now - fail_started >= cause.ALERT_AFTER,
        recovered=now - ok_started >= cause.RECOVERY_AFTER,
    )
    if step == "open":
        session.add(
            ExternalServiceIncident(
                service_key=result.key,
                started_at=fail_started,
                summary=result.summary,
                last_error=result.error,
            )
        )
        await session.flush()
    elif row is not None and step == "update":
        row.summary = result.summary
        row.last_error = result.error or row.last_error
    elif row is not None and step == "close":
        row.ended_at = ok_started
