"""«Забрать» в канале команды не держит своей копии правила: отказ приходит от `LeadService.take`
(`decide()`), кнопка только называет тех, кто лида ведёт или может им распорядиться (RESP-1)."""

import inspect

from app.bot import channel
from app.domain.errors import ConflictError, ForbiddenError
from app.services import channel_texts as tx


def test_refusal_with_who_can_names_the_people_of_the_rule() -> None:
    exc = ConflictError(
        "take refused",
        reason="not_lead_owner",
        who_can=[{"id": 7, "name": "Тимур Коллегин"}, {"id": 9, "name": "Рустам Директоров"}],
    )
    text = channel._rejected(exc)
    assert text == tx.HELD_BY_OTHER.format(name="Тимур Коллегин, Рустам Директоров")


def test_refusal_without_people_falls_back_to_the_generic_text() -> None:
    assert channel._rejected(ForbiddenError("no")) == tx.REJECTED["forbidden"]


def test_the_button_has_no_holder_check_of_its_own() -> None:
    source = inspect.getsource(channel)
    assert "_holder" not in source
    assert "assigned_user_id" not in source
