import asyncio
import re
from pathlib import Path

import pytest

from tests import waits
from tests.waits import reached

TESTS = Path(__file__).parents[1]
# A deadline of the test's own on another task: `asyncio.timeout(…)` or «it has got there»
# (`x.started.wait()`, `x.entered.wait()`), also when the call is wrapped. Other event
# names stay allowed: `wait_for(gate.wait(), 0.5)` is a deliberate «the second one never comes».
SHORT_DEADLINE = re.compile(
    r"asyncio\.timeout\(|wait_for\(\s*[\w.]*(started|entered|reached)\.wait\(\)"
)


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


async def test_a_hang_reports_where_the_task_is_stuck(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(waits, "HANG_GUARD", 0.05)

    async def stuck_here() -> None:
        await asyncio.Event().wait()

    task = asyncio.create_task(stuck_here())
    with pytest.raises(AssertionError, match=r"hang: no event[\s\S]*in stuck_here"):
        await reached(asyncio.Event(), task)
    task.cancel()


def test_tests_wait_for_facts_not_for_seconds() -> None:
    assert SHORT_DEADLINE.search("async with asyncio.timeout(SAFETY):")
    assert SHORT_DEADLINE.search("await asyncio.wait_for(\n    sender.started.wait(), 5)")
    found = [
        f"{path.relative_to(TESTS)}:{text.count(chr(10), 0, match.start()) + 1}"
        for path in sorted(TESTS.rglob("*.py"))
        if path.name not in {"waits.py", Path(__file__).name}
        for text in [path.read_text(encoding="utf-8")]
        for match in SHORT_DEADLINE.finditer(text)
    ]
    assert found == [], "use tests.waits.reached"
