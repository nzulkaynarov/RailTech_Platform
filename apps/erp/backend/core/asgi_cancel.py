"""A server cancellation must not keep a database connection checked out (ERP-POOL-1).

Django learns about a client disconnect through ``receive()`` and cancels the view itself: it then queues
``request_finished`` (and with it ``close_old_connections``) on the request's own thread, behind the code that is still
running there. Daphne additionally cancels the whole application task when it has not finished
``--application-close-timeout`` seconds after the disconnect, and repeats that every second. This second cancellation hits
Django while it waits for ``request_finished``; asgiref then drops the queued job, ``close_old_connections`` never runs and
the connection is never returned to the pool.

A thread cannot be interrupted anyway, so there is nothing to gain from cancelling: let the application finish its own
disconnect handling and report the cancellation to the server afterwards.
"""

import asyncio


class FinishOnServerCancel:
    """ASGI wrapper for HTTP: the server's cancellation never interrupts the wrapped application."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        request = asyncio.ensure_future(self.app(scope, receive, send))
        cancelled = False
        while not request.done():
            try:
                # wait() never cancels what it waits for, unlike awaiting the task directly.
                await asyncio.wait([request])
            except asyncio.CancelledError:
                cancelled = True
        request.result()
        if cancelled:
            raise asyncio.CancelledError
