"""«Забрать» в канале команды не держит своей копии правила: отказ приходит от `LeadService.take`
(`decide()`), кнопка только называет тех, кто лида ведёт или может им распорядиться (RESP-1)."""

import inspect

from app.bot import channel
from app.domain.errors import ConflictError, ForbiddenError
from app.services import channel_texts as tx


def test_refusal_names_the_owner_as_leading_and_the_others_as_the_ones_who_can() -> None:
    exc = ConflictError(
        "take refused",
        reason="lead_taken",
        assigned_user_name="Тимур Коллегин",
        who_can=[{"id": 7, "name": "Тимур Коллегин"}, {"id": 9, "name": "Рустам Директоров"}],
    )
    assert channel._rejected(exc) == " ".join(
        [
            tx.HELD_BY_OTHER.format(name="Тимур Коллегин"),
            tx.HELD_WHO_CAN.format(names="Рустам Директоров"),
            tx.HELD_HINT,
        ]
    )


def test_a_lead_nobody_leads_is_not_said_to_be_led_by_the_holder() -> None:
    exc = ConflictError(
        "take refused", reason="lead_taken", who_can=[{"id": 9, "name": "Рустам Директоров"}]
    )
    text = channel._rejected(exc)
    assert "ведёт Рустам" not in text
    assert text == " ".join([tx.HELD_FREE_WHO_CAN.format(names="Рустам Директоров"), tx.HELD_HINT])


def test_refusal_without_people_falls_back_to_the_generic_text() -> None:
    assert channel._rejected(ForbiddenError("no")) == tx.REJECTED["forbidden"]


def test_the_button_has_no_holder_check_of_its_own() -> None:
    source = inspect.getsource(channel)
    assert "_holder" not in source
    assert "assigned_user_id" not in source
