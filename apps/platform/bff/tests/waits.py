"""Waiting for another task in async tests: wait for the fact, not for a number of seconds.

A short deadline (`asyncio.timeout(2)`) is a check of the machine's speed: a loaded runner misses it
while the code is right. The deadline here is only a guard against a hang. A task that ends before
the awaited fact fails the test at once with its own error, instead of a bare `TimeoutError`.
"""

import asyncio
from collections.abc import Callable
from typing import Any

# Below the product heartbeat (20 s by default): a stream that only the default heartbeat would
# close must fail here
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


async def until(predicate: Callable[[], bool], *tasks: "asyncio.Task[Any]") -> None:
    """Return when `predicate` is true; `tasks` are the ones that have to make it true."""
    try:
        async with asyncio.timeout(HANG_GUARD):
            while not predicate():
                for task in tasks:
                    if task.done():
                        task.result()  # its own error, if it failed
                        if not predicate():
                            raise AssertionError(f"the task ended before the condition: {task!r}")
                await asyncio.sleep(0.005)
    except TimeoutError:
        raise AssertionError(_hung("condition", tasks)) from None


async def finished(task: "asyncio.Task[Any]") -> None:
    """Return when `task` has ended; its error is the error of the test."""
    await until(task.done, task)
    task.result()
