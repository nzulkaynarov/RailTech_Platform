"""Точки входа процессов: `python -m app <команда>`.

- `api` — FastAPI (REST, auth, SSE) под uvicorn;
- `bot` — приём Telegram (polling или webhook) отдельным процессом, S0-4;
- `worker` — воркер Procrastinate (квалификатор, таймеры, ингест);
- `mcp kb|crm|docs` — MCP-серверы инструментов агентов;
- `kb-ingest FILE...`, `kb-demo`, `kb-eval` — база знаний (CLI для человека);
- `test-alert` — тестовый пост в канал (чек-лист переезда);
- `load-test` — нагрузочный smoke диалогов (Фаза 8);
- `telegram-webhook info|set|delete` — диагностика webhook prod-бота;
- `s3-mirror --dest|--restore DIR` — копия бакетов для бэкапа;
- `sample-dialogs` — выгрузка диалогов для еженедельной разметки (YAML в stdout);
- `create-admin --email ...` — первый администратор CRM;
- `republish-identity [--user-id N] [--dry-run]` — снимки сотрудников на шину для новых подписчиков;
- `staff-phones-check` — отчёт: телефоны сотрудников, не приводимые к E.164 (только чтение);
- `republish-clients [--client-id N] [--dry-run]` — снимки клиентов (`client.updated`) на шину;
- `reapply-known-contacts [--apply] [--lead-id N]` — лиды известных контактов, без флага счёт;
- `mark-service-users EMAIL... [--unmark] [--apply]` — служебные записи, без флага счёт;
- `contacts-reconcile` — контакты переданных клиентов против связей ERP, по полям (только чтение);
- `republish-contacts [--apply]` — контакты переданных клиентов (`contact.updated`), без флага счёт;
- `messenger-link-report` — контакты без своей привязки мессенджера: два числа (только чтение);
- `republish-ai-policy` — политика защиты данных для ИИ на шину заново (воркер делает сам);
- `renumber-latin MAPPING [--apply]` — копии номеров CRM в латиницу по маппингу (СЦ-5);
- `reprovision-erp` — права ERP заново всем с доступом к ERP (запасной путь к отпечатку каталога);
- `verify-personal-rows` — сверка личных строк прав с наборами (только чтение, ДОСТ-2);
- `litellm-seed` — модели ролей по умолчанию в БД LiteLLM (ADR-0020);
- `bus status|dead|failed|retry|retry-dead|retry-inbox` — шина rt_bus (runbook `rt-bus-crm`).
"""

import argparse
import asyncio
import sys

import uvicorn

from app.config import get_settings
from app.log import configure_logging


def _run_api(args: argparse.Namespace) -> None:
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_config=None,
        proxy_headers=True,
    )


def _run_bot(args: argparse.Namespace) -> None:
    uvicorn.run(
        "app.bot.process:create_bot_app",
        factory=True,
        host=args.host,
        port=args.port,
        log_config=None,
        proxy_headers=True,
    )


# Остановка воркера (SIGTERM при деплое): дать задачам дойти, потом отменить их с записью статуса.
# Меньше `stop_grace_period` у crm-worker в compose, иначе docker убьёт процесс (SIGKILL) раньше.
SHUTDOWN_GRACE_S = 25.0


async def _run_worker() -> None:
    from rt_bus.contrib.procrastinate import WORKER_OPTIONS

    from app.container import get_container
    from app.services.ai_policy_publish import sync_ai_policy_on_start
    from app.services.bot_publish import sync_bot_on_start
    from app.services.identity_catalog import sync_eds_rights_on_start, sync_erp_rights_on_start
    from app.tasks.erp_users import enqueue_erp_sync
    from app.tasks.queue import queue
    from app.tasks.stalled import recover_on_worker_start

    try:
        async with queue.open_async():
            try:
                # Задачи, оставшиеся в `doing` после остановки воркера, снимаются до начала работы.
                await recover_on_worker_start()
                # Права EDS при смене каталога (W13C-F4): очередь уже открыта — коммит с событием
                # будит ретранслятор; сбой не мешает старту.
                await sync_eds_rights_on_start(get_container().session_factory)
                # Политика защиты данных для ИИ (PD-BIZ): текущее значение — EDS, если не получил.
                await sync_ai_policy_on_start(get_container().session_factory)
                # Имя Telegram-бота: ERP (ссылка привязки, кабинет), если не получил — один
                # источник, без настроек ERP.
                await sync_bot_on_start(get_container().session_factory)
                # Права ERP при смене каталога (D2-1, B-073): провижининг всем с доступом к ERP.
                await sync_erp_rights_on_start(get_container().session_factory, enqueue_erp_sync)
                # опрос очереди раз в секунду: потерянное уведомление не задержит пробуждение шины
                await queue.run_worker_async(
                    concurrency=get_settings().worker_concurrency,
                    shutdown_graceful_timeout=SHUTDOWN_GRACE_S,
                    **WORKER_OPTIONS,
                )
            finally:
                await get_container().drain_bus()  # пробуждения шины — пока очередь открыта
    finally:
        await get_container().aclose()


def _run_mcp(args: argparse.Namespace) -> None:
    from app.mcp import servers

    servers.run(args.name)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command", required=True)

    api = commands.add_parser("api", help="HTTP API (FastAPI)")
    api.add_argument("--host", default="0.0.0.0")  # noqa: S104 — слушаем внутри контейнера
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--reload", action="store_true", help="hot reload (только dev)")

    bot = commands.add_parser("bot", help="бот Telegram: polling или webhook (одна реплика)")
    bot.add_argument("--host", default="0.0.0.0")  # noqa: S104 — слушаем внутри контейнера
    bot.add_argument("--port", type=int, default=8001)

    commands.add_parser("worker", help="воркер Procrastinate")

    mcp = commands.add_parser("mcp", help="MCP-сервер инструментов агента")
    mcp.add_argument("name", choices=["kb", "crm", "docs"])

    ingest = commands.add_parser("kb-ingest", help="загрузить документы в базу знаний")
    ingest.add_argument("files", nargs="+", help="пути к файлам (PDF, DOCX, PPTX, XLSX, MD, HTML)")
    ingest.add_argument("--language", choices=["ru", "uz", "en"], default="ru")
    ingest.add_argument("--product", help="ключ продукта (products.key)")
    ingest.add_argument("--title", help="заголовок (по умолчанию — имя файла)")
    ingest.add_argument("--sync", action="store_true", help="индексировать сразу, без очереди")

    admin = commands.add_parser("create-admin", help="создать/восстановить администратора CRM")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", default="Администратор")
    admin.add_argument("--password", help="пароль (по умолчанию — временный, со сменой при входе)")

    seed = commands.add_parser("seed-demo", help="демо-лиды и менеджер (dev, e2e)")
    seed.add_argument("--manager-email", default="manager@demo.local")
    seed.add_argument("--manager-password", required=True, help="пароль демо-менеджера")

    setting = commands.add_parser("settings", help="показать/изменить настройки (ключ settings)")
    setting.add_argument("key", help="ключ (company, notifications, escalation, ...) или all")
    setting.add_argument("value", nargs="?", help="JSON с полями для изменения")
    setting.add_argument(
        "--reset",
        action="store_true",
        help="удалить сохранённое значение ключа — вернуть значения по умолчанию",
    )

    commands.add_parser("kb-demo", help="загрузить демо-базу знаний (evals/fixtures/kb)")
    commands.add_parser("kb-eval", help="проверить поиск на демо-KB (гейт Фазы 1)")
    bus = commands.add_parser("bus", help="шина rt_bus: метрики, DLQ, повтор доставки и обработки")
    from app.cli import bus_cli

    bus_cli.add_arguments(bus)
    republish = commands.add_parser(
        "republish-identity", help="переопубликовать снимки сотрудников на шину (новый подписчик)"
    )
    republish.add_argument("--user-id", type=int, help="только этот сотрудник (по умолчанию — все)")
    republish.add_argument(
        "--dry-run", action="store_true", help="только посчитать, не публиковать"
    )
    commands.add_parser(
        "staff-phones-check", help="отчёт: телефоны сотрудников, не приводимые к E.164"
    )
    commands.add_parser(
        "contacts-reconcile", help="сверить контакты переданных клиентов с ERP (только чтение)"
    )
    commands.add_parser(
        "messenger-link-report",
        help="основные контакты без своей привязки мессенджера: два числа (только чтение)",
    )
    republish_clients = commands.add_parser(
        "republish-clients", help="переопубликовать снимки клиентов (client.updated) на шину"
    )
    republish_clients.add_argument(
        "--client-id", type=int, help="только этот клиент (по умолчанию — все)"
    )
    republish_clients.add_argument(
        "--dry-run", action="store_true", help="только посчитать, не публиковать"
    )
    reapply_known = commands.add_parser(
        "reapply-known-contacts",
        help="лиды известных контактов компаний — к ответственному за компанию (по умолчанию счёт)",
    )
    reapply_known.add_argument("--apply", action="store_true", help="записать (без флага — счёт)")
    reapply_known.add_argument("--lead-id", type=int, help="только этот лид")
    mark_service = commands.add_parser(
        "mark-service-users",
        help="пометить служебные учётные записи по почте (по умолчанию счёт, ничего не пишет)",
    )
    mark_service.add_argument("emails", nargs="+", help="почта учётной записи")
    mark_service.add_argument("--unmark", action="store_true", help="снять пометку")
    mark_service.add_argument("--apply", action="store_true", help="записать (без флага — счёт)")
    republish_contacts = commands.add_parser(
        "republish-contacts",
        help="переопубликовать контакты переданных в ERP клиентов (по умолчанию только счёт)",
    )
    republish_contacts.add_argument(
        "--client-id", type=int, help="только этот клиент (по умолчанию — все переданные)"
    )
    republish_contacts.add_argument(
        "--apply", action="store_true", help="записать события (без флага — только посчитать)"
    )
    commands.add_parser(
        "republish-ai-policy", help="переопубликовать политику защиты данных для ИИ на шину"
    )
    renumber = commands.add_parser(
        "renumber-latin",
        help="копии номеров CRM в латиницу по маппингу (сухой прогон по умолчанию)",
    )
    renumber.add_argument("mapping", help="JSON {старый: новый}: путь к файлу или - для stdin")
    renumber.add_argument("--apply", action="store_true", help="записать (одна транзакция)")
    commands.add_parser(
        "reprovision-erp", help="провижининг прав ERP заново всем сотрудникам с доступом к ERP"
    )
    commands.add_parser(
        "verify-personal-rows", help="сверка личных строк прав с наборами (только чтение)"
    )
    commands.add_parser("test-alert", help="тестовый пост в канал команды")
    commands.add_parser("litellm-seed", help="модели ролей по умолчанию в БД LiteLLM")
    load = commands.add_parser("load-test", help="нагрузочный smoke: N параллельных диалогов")
    load.add_argument("--dialogs", type=int, default=50, help="параллельных диалогов (50)")
    load.add_argument("--turns", type=int, default=3, help="вопросов в диалоге (3)")
    load.add_argument("--settle", type=int, default=60, help="пауза перед замером очереди, с")
    load.add_argument("--keep", action="store_true", help="не удалять синтетических лидов")
    load.add_argument("--yes", action="store_true", help="подтвердить расход на модели")
    hook = commands.add_parser("telegram-webhook", help="webhook бота: info | set | delete")
    hook.add_argument("action", choices=["info", "set", "delete"], nargs="?", default="info")
    mirror = commands.add_parser("s3-mirror", help="копия бакетов S3 в каталог / восстановление")
    target = mirror.add_mutually_exclusive_group(required=True)
    target.add_argument("--dest", help="каталог для выгрузки")
    target.add_argument("--restore", help="каталог копии для загрузки обратно")
    sample = commands.add_parser("sample-dialogs", help="случайные диалоги для разметки (YAML)")
    sample.add_argument("--days", type=int, default=7, help="за сколько дней (по умолчанию 7)")
    sample.add_argument("--count", type=int, default=20, help="сколько диалогов (20)")
    sample.add_argument("--seed", type=int, default=None, help="seed для воспроизводимости")
    return parser


def main() -> None:
    args = _parser().parse_args()
    configure_logging(get_settings())
    if args.command == "api":
        _run_api(args)
    elif args.command == "bot":
        _run_bot(args)
    elif args.command == "worker":
        asyncio.run(_run_worker())
    elif args.command == "mcp":
        _run_mcp(args)
    else:
        sys.exit(asyncio.run(_run_cli(args)))


async def _run_cli(args: argparse.Namespace) -> int:
    if args.command == "settings":
        from app.cli import settings_cli

        return await settings_cli.run(args)
    if args.command == "seed-demo":
        from app.cli import seed_demo

        return await seed_demo.run(args)
    if args.command == "create-admin":
        from app.cli import create_admin

        return await create_admin.run(args)
    if args.command == "staff-phones-check":
        from app.cli import staff_phones_check

        return await staff_phones_check.run(args)
    if args.command == "contacts-reconcile":
        from app.cli import contacts_reconcile

        return await contacts_reconcile.run(args)
    if args.command == "messenger-link-report":
        from app.cli import messenger_link_report

        return await messenger_link_report.run(args)
    if args.command == "republish-identity":
        from app.cli import republish_identity

        return await republish_identity.run(args)
    if args.command == "republish-clients":
        from app.cli import republish_clients

        return await republish_clients.run(args)
    if args.command == "reapply-known-contacts":
        from app.cli import reapply_known_contacts

        return await reapply_known_contacts.run(args)
    if args.command == "mark-service-users":
        from app.cli import mark_service_users

        return await mark_service_users.run(args)
    if args.command == "republish-contacts":
        from app.cli import republish_contacts

        return await republish_contacts.run(args)
    if args.command == "republish-ai-policy":
        from app.cli import republish_ai_policy

        return await republish_ai_policy.run()
    if args.command == "renumber-latin":
        from app.cli import renumber_latin

        return await renumber_latin.run(args)
    if args.command == "reprovision-erp":
        from app.cli import reprovision_erp

        return await reprovision_erp.run()
    if args.command == "verify-personal-rows":
        from app.cli import verify_personal_rows

        return await verify_personal_rows.run()
    if args.command == "bus":
        from app.cli import bus_cli

        return await bus_cli.run(args)
    if args.command == "kb-demo":
        from app.cli import kb_demo

        return await kb_demo.run()
    if args.command == "litellm-seed":
        from app.cli import litellm_seed

        return await litellm_seed.run(args)
    if args.command == "test-alert":
        from app.cli import test_alert

        return await test_alert.run(args)
    if args.command == "load-test":
        from app.cli import load_test

        return await load_test.run(args)
    if args.command == "telegram-webhook":
        from app.cli import webhook

        return await webhook.run(args)
    if args.command == "s3-mirror":
        from app.cli import s3_mirror

        return await s3_mirror.run(args)
    if args.command == "sample-dialogs":
        from app.cli import sample_dialogs

        return await sample_dialogs.run(args)
    if args.command == "kb-eval":
        from app.cli import kb_eval

        return await kb_eval.run()
    from app.cli import kb_ingest

    return await kb_ingest.run(args)


if __name__ == "__main__":
    main()
