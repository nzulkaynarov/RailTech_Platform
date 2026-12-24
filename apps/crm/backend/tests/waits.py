"""Waiting for another task in async tests: wait for the fact, not for a number of seconds.

`wait_for(event.wait(), 5)` checks the machine's speed and, when the task that had to set the event
has failed, hides its error behind a bare `TimeoutError`. Here such a task fails the test at once
with its own error; the deadline is only a guard against a hang.
"""

import asyncio
from typing import Any

HANG_GUARD = 15.0


def _stack(task: "asyncio.Task[Any]") -> str:
    """The await chain of a suspended task, outermost first; `print_stack` shows one frame only."""
    lines: list[str] = []
    awaited: object = task.get_coro()
    while awaited is not None:
        frame = getattr(awaited, "cr_frame", None) or getattr(awaited, "ag_frame", None)
        if frame is not None:
            code = frame.f_code
            lines.append(f'  File "{code.co_filename}", line {frame.f_lineno}, in {code.co_name}')
        awaited = getattr(awaited, "cr_await", None) or getattr(awaited, "ag_await", None)
    return "\n".join(lines) or f"  {task!r}"


def _hung(what: str, tasks: "tuple[asyncio.Task[Any], ...]") -> str:
    stacks = [f"{task.get_name()} waits at:\n{_stack(task)}" for task in tasks if not task.done()]
    return "\n".join([f"hang: no {what} in {HANG_GUARD:g} s", *stacks])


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
    except TimeoutError:
        raise AssertionError(_hung("event", tasks)) from None
    finally:
        waiter.cancel()
