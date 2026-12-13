"""Точки входа процессов: `python -m app <команда>`.

- `api` — FastAPI (REST, приёмник шины) под uvicorn;
- `worker` — воркер Procrastinate (шина: ретранслятор и обработка inbox; уборка `jti`);
- `bus status|dead|failed|retry|retry-dead|retry-inbox` — ручное управление шиной (docs/architecture/rt-bus.md §8);
- `renumber-latin` — разовая перенумерация номеров на латиницу (СЦ-5), сухой прогон по умолчанию, `--apply` записывает;
- `reconcile-notices` — разовая сверка колокольчика (КОЛОКОЛ-1): сухой прогон по умолчанию, `--apply` публикует;
- `ai-key-sync` — виртуальный ключ EDS в LiteLLM с дневным бюджетом (EDS-REG, сервис compose `eds-ai-gateway`).
"""

import argparse
import asyncio
import sys

import structlog
import uvicorn

from app.config import get_settings
from app.container import Container
from app.log import configure_logging


def _run_api(args: argparse.Namespace) -> None:
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_config=None,
        access_log=False,
        proxy_headers=True,
    )


# Остановка воркера (SIGTERM при деплое): дать задачам дойти, потом отменить их с записью статуса.
# Меньше `stop_grace_period` у eds-worker в compose, иначе docker убьёт процесс раньше.
SHUTDOWN_GRACE_S = 25.0


async def _transfer_numbering(container: Container) -> None:
    """SET-01: настройка нумерации уходит в ERP при каждом старте воркера; сбой не мешает — повтор при следующем."""
    from app.services.numbering_transfer import publish_snapshot

    try:
        await publish_snapshot(container.bus, container.session_factory)
    except Exception:  # noqa: BLE001 — перенос повторяется при следующем старте, воркер из-за него не падает
        structlog.get_logger(__name__).exception("numbering_transfer_failed")


async def _run_worker() -> None:
    from rt_bus.contrib.procrastinate import WORKER_OPTIONS

    from app.container import get_container
    from app.tasks.queue import queue
    from app.tasks.stalled import recover_on_worker_start

    try:
        async with queue.open_async():
            # Задачи, оставшиеся в `doing` после остановки воркера, снимаются до начала работы.
            await recover_on_worker_start()
            await _transfer_numbering(get_container())
            # Периодические задачи создают по заданию на тик (pump каждые 5 с): выполненные удаляются сразу.
            try:
                # опрос очереди раз в секунду: потерянное уведомление не задержит пробуждение шины
                await queue.run_worker_async(
                    concurrency=get_settings().worker_concurrency,
                    delete_jobs="successful",
                    shutdown_graceful_timeout=SHUTDOWN_GRACE_S,
                    **WORKER_OPTIONS,
                )
            finally:
                await get_container().drain_bus()  # пробуждения шины — пока очередь открыта
    finally:
        await get_container().aclose()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="HTTP API (FastAPI)")
    api.add_argument("--host", default="0.0.0.0")  # noqa: S104 — слушаем внутри контейнера
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--reload", action="store_true", help="hot reload (только dev)")
    commands.add_parser("worker", help="воркер Procrastinate")
    bus = commands.add_parser("bus", help="шина rt_bus: метрики, DLQ, повтор доставки и обработки")
    from app.cli import bus_cli

    bus_cli.add_arguments(bus)
    renumber = commands.add_parser("renumber-latin", help="номера с кириллическим обозначением → латиница (СЦ-5)")
    from app.cli import renumber_cli

    renumber_cli.add_arguments(renumber)
    notices = commands.add_parser("reconcile-notices", help="снять из колокольчика выполненные задания (КОЛОКОЛ-1)")
    from app.cli import notices_cli

    notices_cli.add_arguments(notices)
    commands.add_parser("ai-key-sync", help="виртуальный ключ EDS в LiteLLM (бюджет на день)")
    return parser


def main() -> None:
    args = _parser().parse_args()
    if args.command == "ai-key-sync":  # без базы и секретов EDS: только окружение шлюза (app/cli/ai_cli.py)
        from app.cli import ai_cli

        sys.exit(asyncio.run(ai_cli.run()))
    configure_logging(get_settings())
    if args.command == "api":
        _run_api(args)
    elif args.command == "worker":
        asyncio.run(_run_worker())
    elif args.command == "reconcile-notices":
        from app.cli import notices_cli

        sys.exit(asyncio.run(notices_cli.run(args)))
    elif args.command == "renumber-latin":
        from app.cli import renumber_cli

        sys.exit(asyncio.run(renumber_cli.run(args)))
    else:
        from app.cli import bus_cli

        sys.exit(asyncio.run(bus_cli.run(args)))


if __name__ == "__main__":
    main()
