"""СЦ-3: приглашения в кабинет, не ушедшие без почты, перевыпускаются письмом; сбой одного не
останавливает остальных, считаются принятые."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from app.services.portal_invites import MissedInvite, PortalInviteService


class Service(PortalInviteService):
    def __init__(self, pending: list[MissedInvite], broken: int) -> None:
        self.pending = pending
        self.broken = broken
        self.calls: list[tuple[int, str, int | None]] = []
        self.claimed: set[int] = set()
        self.released: list[int] = []

    async def missed(self) -> list[MissedInvite]:
        return self.pending

    async def _claim(self, email_log_id: int) -> bool:
        if email_log_id in self.claimed:
            return False
        self.claimed.add(email_log_id)
        return True

    async def _release(self, email_log_id: int) -> None:
        self.released.append(email_log_id)

    @asynccontextmanager
    async def _issuing(self, client_id: int) -> AsyncIterator[bool]:
        yield True

    async def _issue(self, who: Any, client_id: int, channel: str, contact_id: int | None) -> Any:
        self.calls.append((client_id, channel, contact_id))
        if client_id == self.broken:
            raise RuntimeError("erp is down")
        return SimpleNamespace(
            sent_via=["email"] if client_id != 3 else [], error="CONTACT_EMAIL_REQUIRED"
        )


async def test_send_missed_resends_by_email_and_counts_accepted() -> None:
    pending = [
        MissedInvite(101, 1, 10),
        MissedInvite(102, 2, None),
        MissedInvite(103, 3, 30),
        MissedInvite(104, 4, 40),
    ]
    service = Service(pending, broken=2)

    # 104 was not named: it stays waiting
    accepted = await service.send_missed(object(), {101, 102, 103})  # type: ignore[arg-type]

    assert service.calls == [(1, "email", 10), (2, "email", None), (3, "email", 30)]
    assert accepted.accepted == 1, "второй упал, третьему письмо не ушло"
    assert [(f.email_log_id, f.reason) for f in accepted.failed] == [
        (102, "other"),
        (103, "CONTACT_EMAIL_REQUIRED"),
    ]
    assert service.released == [102, 103], "not taken by ERP: the row waits as before"


async def test_a_row_replaced_while_the_batch_goes_is_not_issued_again() -> None:
    """A repeat from the client card during the batch: the list is re-read before each issue."""
    pending = [MissedInvite(101, 1, 10), MissedInvite(102, 2, 20)]

    class Repeated(Service):
        async def _issue(
            self, who: Any, client_id: int, channel: str, contact_id: int | None
        ) -> Any:
            self.pending = [pending[0]]  # the card has just invited client 2 anew
            return await super()._issue(who, client_id, channel, contact_id)

    service = Repeated(pending, broken=0)

    accepted = await service.send_missed(object(), {101, 102})  # type: ignore[arg-type]

    assert service.calls == [(1, "email", 10)]
    assert (accepted.accepted, accepted.failed) == (1, [])
