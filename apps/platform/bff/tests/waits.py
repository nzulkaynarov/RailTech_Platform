"""Waiting for another task in async tests: wait for the fact, not for a number of seconds.

A short deadline (`asyncio.timeout(2)`) is a check of the machine's speed: a loaded runner misses it
while the code is right. The deadline here is only a guard against a hang. A task that ends before
the awaited fact fails the test at once with its own error, instead of a bare `TimeoutError`.
"""

import asyncio
from collections.abc import Callable
from typing import Any

HANG_GUARD = 30.0


async def until(predicate: Callable[[], bool], *tasks: "asyncio.Task[Any]") -> None:
    """Return when `predicate` is true; `tasks` are the ones that have to make it true."""
    async with asyncio.timeout(HANG_GUARD):
        while not predicate():
            for task in tasks:
                if task.done():
                    task.result()  # its own error, if it failed
                    if not predicate():
                        raise AssertionError(f"the task ended before the condition: {task!r}")
            await asyncio.sleep(0.005)
