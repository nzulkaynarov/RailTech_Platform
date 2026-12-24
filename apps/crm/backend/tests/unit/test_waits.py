import asyncio
import re
from pathlib import Path

import pytest

from tests.waits import reached

TESTS = Path(__file__).parents[1]
# A deadline in seconds on «the other task has got there» (`x.started.wait()`, `x.entered.wait()`)
SHORT_DEADLINE = re.compile(r"wait_for\([\w.]*(started|entered|reached)\.wait\(\),")


async def test_reached_reports_the_error_of_the_task_instead_of_a_timeout() -> None:
    async def broken() -> None:
        raise RuntimeError("the reason")

    with pytest.raises(RuntimeError, match="the reason"):
        await reached(asyncio.Event(), asyncio.create_task(broken()))


async def test_reached_fails_at_once_when_the_task_ends_without_the_event() -> None:
    async def silent() -> None:
        return None

    with pytest.raises(AssertionError, match="ended before the event"):
        await reached(asyncio.Event(), asyncio.create_task(silent()))


async def test_reached_returns_when_the_task_sets_the_event_and_goes_on() -> None:
    event, release = asyncio.Event(), asyncio.Event()

    async def run() -> None:
        event.set()
        await release.wait()

    task = asyncio.create_task(run())
    await reached(event, task)
    assert not task.done()
    release.set()
    await task


def test_tests_wait_for_facts_not_for_seconds() -> None:
    assert SHORT_DEADLINE.search("await asyncio.wait_for(sender.started.wait(), 5)")
    found = [
        f"{path.relative_to(TESTS)}:{number}"
        for path in sorted(TESTS.rglob("*.py"))
        if path.name not in {"waits.py", Path(__file__).name}
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if SHORT_DEADLINE.search(line)
    ]
    assert found == [], "use tests.waits.reached"
