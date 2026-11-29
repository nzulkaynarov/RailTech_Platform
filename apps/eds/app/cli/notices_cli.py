"""Разовая сверка колокольчика (КОЛОКОЛ-1, `app/services/notice_reconcile.py`).

python -m app reconcile-notices            сухой прогон: сколько объектов с закрытым заданием
python -m app reconcile-notices --apply    опубликовать `document.notice_resolved` (повтор ничего не меняет)
"""

import argparse
import sys

from app.container import Container, get_container
from app.services import notice_reconcile


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--apply", action="store_true", help="записать (без флага — сухой прогон)")


async def run(args: argparse.Namespace, container: Container | None = None) -> int:
    from app.tasks.queue import queue

    own = container is None
    box = container or get_container()
    try:
        async with queue.open_async():  # события уходят ретранслятором: очередь открыта на время команды
            async with box.session_factory() as session:
                count = await notice_reconcile.run(session, box.bus, apply=args.apply)
                await session.commit()
            await box.drain_bus()
        verb = "Опубликовано" if args.apply else "Сухой прогон: объектов"
        sys.stdout.write(f"{verb}: {count}.\n")
        return 0
    finally:
        if own:
            await box.aclose()
