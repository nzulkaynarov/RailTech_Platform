"""Вызовы моделей EDS (ADR-0035, срез ИИ-2): функция → алиас и промпты — здесь, в домене; паспорт, маска, ретраи и
разбор ответа — в общем пакете `packages/rt-ai` (`rt_ai.client.GatewayClient`).

Прямого SDK провайдера и своего HTTP-клиента шлюза в EDS нет. Каждый вызов несёт полный паспорт (система `eds`,
функция из перечня `packages/contracts/ai/call-passport.schema.json`, алиас, промпт и его версия, сессия, трейс, автор,
запись, политика защиты данных): по нему шлюз пишет журнал и метки расхода, а текст до модели проходит маску политики
(токены `[вид-N]` возвращаются в ответе локально). Журнал и маску трейсов ведёт шлюз; своих колбэков записи у EDS нет.
Код знает только функцию → алиас (`FUNCTION_ALIASES`, новых алиасов EDS не заводит); структурный вывод —
`json_schema`; ошибка — результат со статусом, исключений наружу нет.
"""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

import httpx
from rt_ai.client import GatewayClient, GatewayConfig, Result
from rt_ai.passport import Author, Passport, PiiPolicyName, PromptRef, RecordRef

from app.config import Settings

__all__ = ["FALLBACK_ALIAS", "FUNCTION_ALIASES", "Prompt", "Result", "available", "call_json", "load_prompt"]

INTAKE_MODEL: Final = "intake-model"
# Функция → алиас. Новая функция без строки здесь не позовёт модель (KeyError — ошибка кода, а не тихий выбор модели).
FUNCTION_ALIASES: Final[dict[str, str]] = {
    "letter_intake": INTAKE_MODEL,  # письмо организации (PDF-текст или скан) → поля карточки входящего
    # План 1.4: помощник исходящего письма — черновик по поручению и перевод с обратным переводом
    "letter_draft": "draft-model",
    "letter_translate": "draft-model",
}
FALLBACK_ALIAS: Final = "fallback-model"
PROMPTS: Final = Path(__file__).parent / "prompts"

# Транспорт HTTP: тесты подменяют его `httpx.MockTransport` (CONVENTIONS.md §6 п. 3 — мокать границу).
TRANSPORT: httpx.AsyncBaseTransport | None = None


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str

    @property
    def version(self) -> str:
        """Версия промпта — первые 12 знаков SHA-256 текста файла (как в CRM и ERP)."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:12]


@lru_cache
def load_prompt(name: str) -> Prompt:
    return Prompt(name=name, text=(PROMPTS / f"{name}.md").read_text(encoding="utf-8"))


def available(settings: Settings) -> bool:
    return bool(settings.litellm_api_key.get_secret_value())


async def call_json(
    settings: Settings,
    *,
    function: str,
    prompt: Prompt,
    user_content: str | Sequence[Mapping[str, Any]],
    schema: Mapping[str, Any],
    max_tokens: int,
    employee_id: int,
    record: RecordRef,
    session_id: str,
    pii_policy: PiiPolicyName,
    keep_masked: frozenset[str] = frozenset(),
) -> Result:
    """Один структурный вызов шлюза ключом EDS с полным паспортом; сотрудник — автор вызова."""
    passport = Passport(
        system="eds",
        function=function,
        model_alias=FUNCTION_ALIASES[function],
        prompt=PromptRef(prompt.name, prompt.version),
        session_id=session_id,
        trace_id=session_id,
        author=Author("employee", id=str(employee_id)),
        record=record,
        pii_policy=pii_policy,
    )
    config = GatewayConfig(
        base_url=settings.litellm_base_url,
        api_key=settings.litellm_api_key.get_secret_value(),
        timeout_s=settings.ai_timeout_s,  # весь вызов: BFF ждёт EDS 90 с, а `ai_timeout_s` не больше 80 с
        retries=0,  # шлюз сам повторяет (`num_retries: 1`); вторая очередь повторов растянула бы вызов за ожидание BFF
    )
    return await GatewayClient(config, transport=TRANSPORT).call_json(
        passport,
        system=prompt.text,
        user_content=user_content,
        schema=schema,
        max_tokens=max_tokens,
        keep_masked=keep_masked,
    )
