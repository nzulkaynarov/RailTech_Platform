"""`ObjectStorage.list_objects(limit=…)` останавливает листинг, набрав лимит."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.integrations.s3 import ObjectStorage

PAGE = 1000


class FakePaginator:
    def __init__(self, pages_total: int) -> None:
        self.pages_total = pages_total
        self.requested = 0
        self.args: dict[str, str] = {}

    async def paginate(self, **args: str) -> AsyncIterator[dict[str, Any]]:
        self.args = args
        for n in range(self.pages_total):
            self.requested += 1  # страница «запрошена у хранилища» в момент выдачи
            yield {"Contents": [{"Key": f"k/{n:03d}/{i:04d}", "Size": 1} for i in range(PAGE)]}


class FakeClient:
    def __init__(self, paginator: FakePaginator) -> None:
        self.paginator = paginator

    def get_paginator(self, name: str) -> FakePaginator:
        assert name == "list_objects_v2"
        return self.paginator


def storage_with(paginator: FakePaginator) -> ObjectStorage:
    storage = ObjectStorage.__new__(ObjectStorage)

    @asynccontextmanager
    async def client() -> AsyncIterator[FakeClient]:
        yield FakeClient(paginator)

    storage._client = client  # type: ignore[method-assign]
    return storage


async def test_limit_stops_paging_as_soon_as_enough_keys_are_read() -> None:
    paginator = FakePaginator(pages_total=23)
    found = await storage_with(paginator).list_objects("wal", "p/", "after", limit=2500)
    assert len(found) == 2500
    assert paginator.requested == 3
    assert paginator.args["StartAfter"] == "after"


async def test_without_limit_reads_every_page() -> None:
    paginator = FakePaginator(pages_total=4)
    found = await storage_with(paginator).list_objects("wal", "p/")
    assert len(found) == 4 * PAGE
    assert paginator.requested == 4
