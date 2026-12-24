import asyncio
import re
from pathlib import Path

import pytest

from tests import waits
from tests.waits import until

TESTS = Path(__file__).parent
# A deadline of the test's own on another task: `asyncio.timeout(2)`, `asyncio.timeout(GUARD)`,
# `wait_for(x.wait(), 5)` — also with the call wrapped onto the next line
SHORT_DEADLINE = re.compile(r"asyncio\.timeout\(|wait_for\(\s*[\w.]+\.wait\(\)")


async def test_until_reports_the_error_of_the_task_instead_of_a_timeout() -> None:
    async def broken() -> None:
        raise RuntimeError("the reason")

    with pytest.raises(RuntimeError, match="the reason"):
        await until(lambda: False, asyncio.create_task(broken()))


async def test_until_fails_at_once_when_the_task_ends_without_the_fact() -> None:
    async def silent() -> None:
        return None

    with pytest.raises(AssertionError, match="ended before the condition"):
        await until(lambda: False, asyncio.create_task(silent()))


async def test_a_hang_reports_where_the_task_is_stuck(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(waits, "HANG_GUARD", 0.05)

    async def stuck_here() -> None:
        await asyncio.Event().wait()

    task = asyncio.create_task(stuck_here())
    with pytest.raises(AssertionError, match=r"hang: no condition[\s\S]*in stuck_here"):
        await until(lambda: False, task)
    task.cancel()


def test_tests_wait_for_facts_not_for_seconds() -> None:
    assert SHORT_DEADLINE.search("async with asyncio.timeout(2):")
    assert SHORT_DEADLINE.search("async with asyncio.timeout(SAFETY):")
    assert SHORT_DEADLINE.search("await asyncio.wait_for(\n    reader.done.wait(), 5)")
    found = [
        f"{path.name}:{text.count(chr(10), 0, match.start()) + 1}"
        for path in sorted(TESTS.rglob("*.py"))
        if path.name not in {"waits.py", Path(__file__).name}
        for text in [path.read_text(encoding="utf-8")]
        for match in SHORT_DEADLINE.finditer(text)
    ]
    assert found == [], "use tests.waits.until"
