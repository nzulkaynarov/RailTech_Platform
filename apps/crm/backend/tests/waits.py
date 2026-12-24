"""Waiting for another task in async tests: wait for the fact, not for a number of seconds.

`wait_for(event.wait(), 5)` checks the machine's speed and, when the task that had to set the event
has failed, hides its error behind a bare `TimeoutError`. Here such a task fails the test at once
with its own error; the deadline is only a guard against a hang.
"""

import asyncio
from typing import Any

HANG_GUARD = 30.0


async def reached(event: asyncio.Event, *tasks: "asyncio.Task[Any]") -> None:
    """Return when `event` is set; `tasks` are the ones that have to set it."""
    waiter = asyncio.create_task(event.wait())
    try:
        async with asyncio.timeout(HANG_GUARD):
            pending = {waiter, *tasks}
            while not event.is_set():
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done - {waiter}:
                    task.result()  # its own error, if it failed
                    if not event.is_set():
                        raise AssertionError(f"the task ended before the event: {task!r}")
    finally:
        waiter.cancel()
