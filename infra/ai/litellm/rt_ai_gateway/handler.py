"""Обработчик шлюза ИИ (ADR-0035, срез ИИ-1): паспорт вызова, маска и подставная модель на штатных точках LiteLLM.

Журнал пишет не этот код, а штатная запись шлюза в Langfuse (`success_callback`/`failure_callback: langfuse` в
`litellm.config.yaml`, ключи `LANGFUSE_*`). Здесь только то, чего штатные средства не знают:

* `async_pre_call_hook` — до модели: проверка паспорта (`metadata.passport`, схема `call-passport.schema.json`);
  текст запроса проходит маску по политике паспорта (`mask_for_model`; без паспорта — по умолчанию), вызов из-за
  содержимого не отклоняется; поля паспорта переносятся в стандартные поля журнала (трейс, сессия, пользователь, метки,
  имя генерации, метаданные); штатная маска Langfuse (`langfuse_masking_function`) ставится первой, до любого отказа, —
  она одинаково работает на успехе, на сбое вызова и на отказе самого прокси, поэтому строгая маска журнала не зависит
  от пути вызова;
* вызов шлюза целиком не отключается от колбэков (`no-log` не ставится никому): LiteLLM при `no-log` пропускает и
  колбэки учёта расхода (`_ProxyDBLogger`, `RouterBudgetLimiting`), и CRM выпала бы из расхода ключа, «Расходов» и
  дневного предела поставщика. Дубль записи до ИИ-3 снимает CRM: она не пишет генерацию из кода (`agents/llm.py`),
  запись вызова модели — у шлюза;
* `async_logging_hook` / `logging_hook` — перед штатной записью журнала на успехе: та же строгая маска запроса и ответа
  (`rt_ai.masking`), на ответ клиенту маска не влияет;
* подставная модель стенда — штатный `mock_response` прокси, включается на сервере (клиентское поле прокси игнорирует).

Режим без паспорта — `RT_AI_PASSPORT_MODE`: `warn` (по умолчанию: нарушение в лог и метка `passport-violation`,
вызов идёт) или `reject` (422 до модели).
"""

from __future__ import annotations

import copy
import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import jsonschema
from rt_ai.masking import DEFAULT_POLICY, PiiPolicy, mask_for_model, mask_text

try:  # в тестах без LiteLLM обработчик проверяется как обычный класс
    from litellm.integrations.custom_logger import CustomLogger
except ImportError:  # pragma: no cover
    CustomLogger = object  # type: ignore[assignment,misc]

log = logging.getLogger("rt_ai_gateway")

SCHEMA_PATH = Path(__file__).with_name("call-passport.schema.json")
_VALIDATOR = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
MODEL_CALLS = frozenset({"completion", "acompletion", "text_completion", "embeddings", "aembedding"})
STUB_TEXT = "[stub] Подставной ответ модели стенда."
PROVIDER_KEYS = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY")


def passport_problems(metadata: Mapping[str, Any] | None) -> list[str]:
    """Пути полей паспорта, которых не хватает или которые неверны; пусто — паспорт полный."""
    passport = (metadata or {}).get("passport")
    if not isinstance(passport, Mapping):
        return ["passport"]
    problems: set[str] = set()
    for error in _VALIDATOR.iter_errors(dict(passport)):
        path = ".".join(str(p) for p in error.path)
        if error.validator == "required":
            problems.update(f"{path}.{n}" if path else n for n in error.validator_value if n not in error.instance)
        else:
            problems.add(path or "passport")
    return sorted(problems)


def journal_fields(passport: Mapping[str, Any]) -> dict[str, Any]:
    """Поля паспорта в стандартные поля штатного журнала Langfuse (см. `metadata` прокси)."""
    author = passport["author"]
    name = f"{passport['system']}.{passport['function']}"
    return {
        "trace_id": str(passport["trace_id"]),
        "session_id": str(passport["session_id"]),
        "trace_user_id": f"{author['kind']}:{author.get('id') or author.get('rule')}",
        "trace_name": name,
        "generation_name": name,
        "trace_metadata": {
            "function": passport["function"],
            "prompt": passport["prompt"],
            "record": passport["record"],
            "pii_policy": passport["pii_policy"],
            "author_kind": author["kind"],
        },
        "tags": [f"system={passport['system']}", f"feature={passport['function']}", f"model={passport['model_alias']}"],
    }


_TEXT_KEYS = frozenset({"content", "text", "input", "prompt", "arguments", "tool_calls", "function"})


def mask_request(value: Any, policy: PiiPolicy = DEFAULT_POLICY) -> Any:
    """Запрос к модели по политике: маска строк сообщений и текстовых частей; бинарное (`data:`) не трогается."""
    if isinstance(value, str):
        return value if value.startswith("data:") else mask_for_model(value, policy)
    if isinstance(value, list | tuple):
        return [mask_request(v, policy) for v in value]
    if isinstance(value, Mapping):
        return {k: mask_request(v, policy) if k in _TEXT_KEYS else v for k, v in value.items()}
    return value


def mask_value(value: Any) -> Any:
    """Маска всех строк структуры; бинарное содержимое (data:-URL) в журнал не идёт."""
    if isinstance(value, str):
        return "[binary]" if value.startswith("data:") else mask_text(value)
    if isinstance(value, Mapping):
        return {k: mask_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_value(v) for v in value]
    return value


def stub_enabled(env: Mapping[str, str] | None = None) -> bool:
    """`on` — всегда; `auto` — пока не задан ни один ключ провайдера; `off` (прод) — никогда."""
    source = env if env is not None else os.environ
    mode = source.get("RT_AI_STUB_MODE", "off").strip().lower()
    if mode == "on":
        return True
    return mode == "auto" and not any(source.get(k, "").strip() for k in PROVIDER_KEYS)


class RtAiHandler(CustomLogger):  # type: ignore[misc]
    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        super().__init__()
        source = env if env is not None else os.environ
        self.reject = source.get("RT_AI_PASSPORT_MODE", "warn").strip().lower() == "reject"
        self.stub = stub_enabled(source)
        self.violations = 0

    async def async_pre_call_hook(self, user_api_key_dict: Any, cache: Any, data: dict, call_type: str) -> dict:
        if call_type not in MODEL_CALLS:
            return data
        data.pop("no-log", None)  # отключило бы и колбэки учёта расхода и бюджета; клиенту этот флаг не отдаём
        metadata = data.setdefault("metadata", {})
        # Строгая маска журнала — первой: ниже есть отказ, а прокси пишет и отказанный вызов.
        metadata["langfuse_masking_function"] = mask_value
        problems = passport_problems(metadata)
        policy: PiiPolicy = DEFAULT_POLICY if problems else metadata["passport"]["pii_policy"]
        for key in ("messages", "input", "prompt"):
            if data.get(key) is not None:
                data[key] = mask_request(data[key], policy)
        tags = [t for t in metadata.get("tags") or [] if isinstance(t, str)]
        if problems:
            self.violations += 1
            log.warning("ai passport violation: model=%s tags=%s fields=%s", data.get("model"), tags, problems)
            if self.reject:
                from fastapi import HTTPException

                raise HTTPException(status_code=422, detail={"error": "passport_incomplete", "fields": problems})
            metadata["tags"] = [*tags, "passport-violation"]
        else:
            fields = journal_fields(metadata["passport"])
            fields["tags"] = [*tags, *(t for t in fields["tags"] if t not in tags)]
            metadata.update(fields)
        if self.stub:
            data["mock_response"] = STUB_TEXT
        return data

    def logging_hook(self, kwargs: dict, result: object, call_type: str) -> tuple[dict, object]:
        """Перед штатной записью журнала: маска запроса и ответа (клиент получает ответ без изменений)."""
        for key in ("messages", "input"):
            if kwargs.get(key) is not None:
                kwargs[key] = mask_value(kwargs[key])
        standard = kwargs.get("standard_logging_object")
        if isinstance(standard, dict):
            for key in ("messages", "response"):
                if standard.get(key) is not None:
                    standard[key] = mask_value(standard[key])
        return kwargs, _masked_result(result)

    async def async_logging_hook(self, kwargs: dict, result: object, call_type: str) -> tuple[dict, object]:
        return self.logging_hook(kwargs, result, call_type)


def _masked_result(result: object) -> object:
    choices = getattr(result, "choices", None)
    if not choices:
        return result
    try:
        copied = result.model_copy(deep=True)  # type: ignore[attr-defined]
    except AttributeError:
        copied = copy.deepcopy(result)
    for choice in copied.choices:
        message = getattr(choice, "message", None)
        if message is not None and isinstance(getattr(message, "content", None), str):
            message.content = mask_text(message.content)
    return copied


proxy_handler_instance = RtAiHandler()
