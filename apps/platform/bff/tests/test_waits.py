import asyncio
import re
from pathlib import Path

import pytest

from tests.waits import until

TESTS = Path(__file__).parent
# `asyncio.timeout(2)`, `wait_for(x.started.wait(), 5)`: a deadline in seconds on another task
SHORT_DEADLINE = re.compile(r"asyncio\.timeout\(\d|wait_for\([\w.]+\.wait\(\),")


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


def test_tests_wait_for_facts_not_for_seconds() -> None:
    assert SHORT_DEADLINE.search("async with asyncio.timeout(2):")
    assert SHORT_DEADLINE.search("await asyncio.wait_for(sender.started.wait(), 5)")
    found = [
        f"{path.name}:{number}"
        for path in sorted(TESTS.rglob("*.py"))
        if path.name not in {"waits.py", Path(__file__).name}
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if SHORT_DEADLINE.search(line)
    ]
    assert found == [], "use tests.waits.until"
