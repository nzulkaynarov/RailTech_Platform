"""The services list is built once for everyone who asks at the same moment (EXT-VIEW-ONCE-1).

A settings page sends several requests at once and each of them reads this list. When every
request rebuilt it on its own, the answers came later than the caller was willing to wait.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.schemas.external_services import ExternalServicesOut
from app.services.external_services.view import ExternalServicesView

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.at = 100.0

    def __call__(self) -> float:
        return self.at


class Counted(ExternalServicesView):
    """The real `list` with a stand-in for the database read: counts builds, takes a moment."""

    def __init__(self, clock: Clock, fail_first: bool = False) -> None:
        nothing = cast(Any, None)
        super().__init__(nothing, nothing, nothing, nothing, clock=clock)
        self.builds = 0
        self._fail_first = fail_first

    async def _build(self, now: datetime) -> ExternalServicesOut:
        self.builds += 1
        await asyncio.sleep(0.01)
        if self._fail_first and self.builds == 1:
            raise RuntimeError("database is away")
        out = cast(ExternalServicesOut, object())
        self._cache = (self._clock() + self._ttl_s, out, [])
        return out


async def test_simultaneous_readers_share_one_build() -> None:
    view = Counted(Clock())
    results = await asyncio.gather(*(view.list(NOW) for _ in range(6)))
    assert view.builds == 1
    assert all(r is results[0] for r in results)


async def test_fresh_list_is_not_rebuilt_and_a_stale_one_is() -> None:
    clock = Clock()
    view = Counted(clock)
    await view.list(NOW)
    await view.list(NOW)
    assert view.builds == 1
    clock.at += 16.0
    await view.list(NOW)
    assert view.builds == 2


async def test_invalidate_forces_a_new_build() -> None:
    view = Counted(Clock())
    await view.list(NOW)
    view.invalidate()
    await view.list(NOW)
    assert view.builds == 2


async def test_a_failed_build_does_not_block_the_next_reader() -> None:
    view = Counted(Clock(), fail_first=True)
    with pytest.raises(RuntimeError):
        await view.list(NOW)
    await view.list(NOW)
    assert view.builds == 2
