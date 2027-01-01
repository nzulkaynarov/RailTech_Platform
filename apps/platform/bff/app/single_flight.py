"""Одинаковые вызовы, начатые одновременно, — один вызов."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

_inflight: dict[str, "asyncio.Future[Any]"] = {}


async def single_flight[T](key: str, load: Callable[[], Awaitable[T]]) -> T:
    pending = _inflight.get(key)
    if pending is None:
        pending = asyncio.ensure_future(load())
        _inflight[key] = pending

        def _done(task: "asyncio.Future[Any]") -> None:
            _inflight.pop(key, None)
            if not task.cancelled():
                task.exception()  # исключение уйдёт ожидающим; «не извлечено» в журнал не пишем

        pending.add_done_callback(_done)
    # shield: отмена одного запроса (клиент ушёл) не обрывает вызов, на который ждут другие
    return await asyncio.shield(pending)
