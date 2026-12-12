"""Releasing a Telegram account queues the chat removal and the private menu removal."""

import pytest

from app.tasks import staff_chat


class Task:
    def __init__(self, calls: list[tuple[str, dict[str, int]]], name: str, fail: bool = False):
        self._calls, self._name, self._fail = calls, name, fail

    async def defer_async(self, **kwargs: int) -> None:
        if self._fail:
            raise RuntimeError("queue down")
        self._calls.append((self._name, kwargs))


async def test_release_queues_both_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, int]]] = []
    monkeypatch.setattr(staff_chat, "staff_chat_removal", Task(calls, "chat"))
    monkeypatch.setattr(staff_chat, "staff_menu_removal", Task(calls, "menu"))
    await staff_chat.enqueue_staff_chat_removal(7, 900)
    assert calls == [("chat", {"user_id": 7, "tg_user_id": 900}), ("menu", {"tg_user_id": 900})]


async def test_queue_failure_of_one_job_does_not_stop_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, int]]] = []
    monkeypatch.setattr(staff_chat, "staff_chat_removal", Task(calls, "chat", fail=True))
    monkeypatch.setattr(staff_chat, "staff_menu_removal", Task(calls, "menu"))
    await staff_chat.enqueue_staff_chat_removal(7, 900)
    assert calls == [("menu", {"tg_user_id": 900})]
