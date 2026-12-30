"""План 1.4: помощник письма — «Подготовить текст» и «Перевести на английский». Шлюз — подмена (`MockTransport`)."""

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from rt_ai.client import COST_HEADER
from rt_docs import validate_body

from app.ai import calls as ai_calls
from app.config import Settings
from tests.domain import Person
from tests.helpers import assert_full_passport
from tests.test_api_auth import assert_error

pytestmark = pytest.mark.pg


class FakeModel:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.answer: dict[str, Any] = {
            "markdown": "Уважаемый партнёр!\n\nПросим подтвердить поставку.",
            "back_translation": None,
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(self.answer)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 300, "completion_tokens": 200},
            },
            headers={COST_HEADER: "0.0002"},
        )


@pytest.fixture
def model(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(ai_calls, "TRANSPORT", httpx.MockTransport(fake))
    monkeypatch.setattr(settings, "litellm_api_key", SecretStr("sk-test-eds-key"))
    return fake


async def assist(client: httpx.AsyncClient, who: Person, **body: Any) -> httpx.Response:
    return await client.post("/api/v1/letter-assist", json=body, headers=who.headers)


async def test_draft_becomes_a_valid_body(
    client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel
) -> None:
    response = await assist(
        client, staff["manager"], action="draft", lang="ru", brief="Попросить подтвердить поставку", subject="Поставка"
    )
    assert response.status_code == 200, response.text
    body = response.json()["body"]
    validate_body(body)
    assert [b["type"] for b in body["doc"]["content"]] == ["paragraph", "paragraph"]
    assert response.json()["back_translation"] is None
    sent = model.bodies[0]
    assert_full_passport(sent, "letter_draft", "draft-model", "letter", str(staff["manager"].id))
    text = sent["messages"][1]["content"][0]["text"]
    assert "<brief>\nПопросить подтвердить поставку\n</brief>" in text and "<lang>ru</lang>" in text


async def test_translation_comes_with_a_back_translation(
    client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel
) -> None:
    source = {
        "version": 1,
        "lang": "ru",
        "doc": {
            "type": "doc",
            "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Просим подтвердить поставку."}]}],
        },
    }
    model.answer = {"markdown": "Please confirm the delivery.", "back_translation": "Просим подтвердить поставку."}
    response = await assist(client, staff["manager"], action="translate", lang="en", body=source)
    assert response.status_code == 200, response.text
    assert response.json()["body"]["lang"] == "en"
    assert response.json()["body"]["doc"]["content"][0]["content"][0]["text"] == "Please confirm the delivery."
    assert response.json()["back_translation"] == "Просим подтвердить поставку."
    assert_full_passport(model.bodies[0], "letter_translate", "draft-model", "letter", str(staff["manager"].id))
    assert "<letter>\nПросим подтвердить поставку.\n</letter>" in model.bodies[0]["messages"][1]["content"][0]["text"]


async def test_empty_input_and_rights(client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel) -> None:
    assert_error(
        await assist(client, staff["manager"], action="draft", lang="ru", brief="  "), 422, "VALIDATION_FAILED"
    )
    assert_error(await assist(client, staff["manager"], action="translate", lang="en"), 422, "VALIDATION_FAILED")
    assert model.bodies == [], "модель не вызывалась"


async def test_any_active_employee_may_use_the_assistant(
    client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel
) -> None:
    """MAIL-ED2: общий помощник — всем сотрудникам, право `memos.create` не нужно (ответ на письмо и лиду)."""
    response = await assist(client, staff["nobody"], action="draft", lang="ru", brief="Ответить клиенту")
    assert response.status_code == 200, response.text
    assert len(model.bodies) == 1


async def test_without_a_key_the_helper_says_so(
    client: httpx.AsyncClient, staff: dict[str, Person], settings: Settings
) -> None:
    from pydantic import SecretStr as Secret

    settings.litellm_api_key = Secret("")
    response = await assist(client, staff["manager"], action="draft", lang="ru", brief="Письмо")
    assert_error(response, 409, "CONFLICT")


async def test_a_passport_refusal_is_asked_once_and_says_to_write_by_hand(
    client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AI-REJECT-1: отказ шлюза по паспорту (422) — не повторяется; экран предлагает написать самому."""
    sent: list[httpx.Request] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(422, json={"error": {"message": "passport_incomplete"}})

    monkeypatch.setattr(ai_calls, "TRANSPORT", httpx.MockTransport(refuse))
    response = await assist(client, staff["manager"], action="draft", lang="ru", brief="поблагодарить")
    assert_error(response, 409, "CONFLICT", reason="ai_unavailable")
    assert "сами" in response.json()["message"] and len(sent) == 1


async def test_incoming_letter_reaches_the_model_masked(
    client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel
) -> None:
    """MAIL-ED2: текст письма, на которое отвечают, идёт в тот же промпт и проходит то же маскирование ПД (до первого
    события политики — «Строгая»: почта, паспорт и длинные числа скрыты)."""
    incoming = "Просим ответить. Пишет client@example.org, паспорт AA1234567, счёт 20208000900123456001."
    response = await assist(
        client, staff["manager"], action="draft", lang="ru", brief="Ответить", incoming_text=incoming
    )
    assert response.status_code == 200, response.text
    text = model.bodies[0]["messages"][1]["content"][0]["text"]
    assert "<incoming>\nПросим ответить." in text
    for secret in ("client@example.org", "AA1234567", "20208000900123456001"):
        assert secret not in text
    assert "[email-1]" in text and "[number-1]" in text


async def test_without_incoming_text_the_prompt_is_as_before(
    client: httpx.AsyncClient, staff: dict[str, Person], model: FakeModel
) -> None:
    response = await assist(client, staff["manager"], action="draft", lang="ru", brief="Ответить")
    assert response.status_code == 200, response.text
    assert "<incoming>" not in model.bodies[0]["messages"][1]["content"][0]["text"]
