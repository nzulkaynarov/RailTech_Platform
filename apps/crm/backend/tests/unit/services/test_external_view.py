"""The services list is built once for everyone who asks at the same moment (EXT-VIEW-ONCE-1).

A settings page sends several requests at once and each of them reads this list. When every
request rebuilt it on its own, the answers came later than the caller was willing to wait.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.domain import external_cause as cause
from app.schemas.external_services import ExternalServicesOut, ExternalServicesSummary
from app.services.external_services.view import ExternalServicesView

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.at = 100.0

    def __call__(self) -> float:
        return self.at


def _out(stand: bool) -> ExternalServicesOut:
    nothing = ExternalServicesSummary(ok=0, warn=0, fail=0, unknown=0, off=0, disabled=0)
    return ExternalServicesOut(
        checked_at=None, summary=nothing, services=[], stand=stand, groups=[]
    )


class Counted(ExternalServicesView):
    """The real reading path with a stand-in for the database read.

    `rows` plays the database: a build reads it when it starts and answers after `gate` opens.
    The `stand` flag of the answer carries what the build has read.
    """

    def __init__(self, clock: Clock | None = None, fail_first: bool = False) -> None:
        nothing = cast(Any, None)
        super().__init__(nothing, nothing, nothing, nothing, clock=clock or Clock())
        self.builds = 0
        self.rows = False
        self.gate = asyncio.Event()
        self.gate.set()
        self.began = asyncio.Event()
        self.hold: dict[int, asyncio.Event] = {}
        self._fail_first = fail_first

    async def _build(self, now: datetime) -> tuple[ExternalServicesOut, list[cause.Group]]:
        self.builds += 1
        number, read = self.builds, self.rows
        self.began.set()
        await self.gate.wait()
        if number in self.hold:
            await self.hold[number].wait()
        if self._fail_first and number == 1:
            raise RuntimeError("database is away")
        return _out(read), []


async def test_simultaneous_readers_share_one_build() -> None:
    view = Counted()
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
    view = Counted()
    await view.list(NOW)
    view.invalidate()
    await view.list(NOW)
    assert view.builds == 2


async def test_a_failed_build_reaches_its_readers_and_does_not_block_the_next_one() -> None:
    view = Counted(fail_first=True)
    first = await asyncio.gather(view.list(NOW), view.list(NOW), return_exceptions=True)
    assert [type(r) for r in first] == [RuntimeError, RuntimeError]
    assert (await view.list(NOW)).stand is False
    assert view.builds == 2


async def test_a_change_made_while_the_list_is_being_built_is_seen_by_whoever_made_it() -> None:
    view = Counted()
    view.hold[1] = asyncio.Event()
    early = asyncio.create_task(view.list(NOW))
    await view.began.wait()

    # Somebody switches a service off: the rows change and the cache is dropped, as the
    # endpoints do, and then they read the list for their answer.
    view.rows = True
    view.invalidate()
    # They do not wait for the build that has read the old rows, and do not get its answer.
    assert (await asyncio.wait_for(view.list(NOW), 1)).stand is True

    # That older build finishes last; it is not kept as the fresh list.
    view.hold[1].set()
    assert (await early).stand is False
    assert (await view.list(NOW)).stand is True
    assert view.builds == 2


async def test_a_reader_that_gives_up_does_not_stop_the_build_for_the_others() -> None:
    view = Counted()
    view.gate.clear()
    patient = asyncio.create_task(view.list(NOW))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(view.list(NOW), 0.01)
    view.gate.set()
    assert (await patient).stand is False
    assert (await view.list(NOW)).stand is False
    assert view.builds == 1


async def test_the_reader_that_started_the_build_may_give_up_too() -> None:
    view = Counted()
    view.gate.clear()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(view.list(NOW), 0.01)
    late = asyncio.create_task(view.list(NOW))
    await asyncio.sleep(0)
    view.gate.set()
    await late
    assert view.builds == 1


async def test_causes_come_from_the_same_build_as_the_list() -> None:
    view = Counted()
    groups, states = await view.causes(NOW)
    assert (groups, states) == ([], {})
    view.invalidate()
    groups, states = await view.causes(NOW)
    assert (groups, states) == ([], {})
    assert view.builds == 2
