"""What this request has already changed (SRV-LIMITS-2).

A read a backend puts off is a 429 «wait» only while nothing has been done yet. Once a write of the
same request went through, the wait would read as «repeat the action», so the read is treated as any
other failed read and the request never ends with «too many requests».
"""

from contextvars import ContextVar
from dataclasses import dataclass

from starlette.types import ASGIApp, Receive, Scope, Send


@dataclass
class Writes:
    done: bool = False
    #: the latest backend answer that mattered was a read put off after a write
    read_put_off: bool = False


_writes: ContextVar[Writes | None] = ContextVar("request_writes", default=None)


def note_write(status_code: int, path: str) -> None:
    state = _writes.get()
    if state is None:
        return
    state.read_put_off = False  # a later refusal is the write's own
    if status_code < 400 and not path.rstrip("/").endswith("/preview"):
        state.done = True


def write_done() -> bool:
    state = _writes.get()
    return state is not None and state.done


def note_read_put_off() -> None:
    state = _writes.get()
    if state is not None:
        state.read_put_off = True


def read_put_off() -> bool:
    state = _writes.get()
    return state is not None and state.read_put_off


class TrackWrites:
    """A fresh record per request; tasks started by the request share it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = _writes.set(Writes())
        try:
            await self.app(scope, receive, send)
        finally:
            _writes.reset(token)
