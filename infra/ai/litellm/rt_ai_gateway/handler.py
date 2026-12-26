"""Обработчик шлюза ИИ (ADR-0035, срез ИИ-1): паспорт вызова, маска и подставная модель на штатных точках LiteLLM.

Журнал пишет не этот код, а штатная запись шлюза в Langfuse (`success_callback`/`failure_callback: langfuse` в
`litellm.config.yaml`, ключи `LANGFUSE_*`). Здесь только то, чего штатные средства не знают:

* `async_pre_call_hook` — до модели: проверка паспорта (`metadata.passport`, схема `call-passport.schema.json`);
  текст запроса проходит маску по политике паспорта (без паспорта — по умолчанию), вызов из-за содержимого не
  отклоняется и ответ не искажается: маска обратимая (`mask_for_model_reversible`) — модель видит пронумерованный
  токен `[вид-N]`, а в ответе клиенту токены заменяются исходными значениями (`async_post_call_success_hook`). Словарь
  токенов живёт только в памяти обработчика под `litellm_call_id` вызова (общий для всех хуков прокси), в `metadata`
  и в журнал не попадает, снимается на успехе и на сбое, а потерянный вызов выгоняют срок и предел размера. Потоковые
  вызовы и эмбеддинги идут с необратимой маской (`mask_for_model`): восстанавливать в потоке нечем;
  поля паспорта переносятся в стандартные поля журнала (трейс, сессия, пользователь, метки,
  имя генерации, метаданные); `metadata.step` дополняет имя генерации; трейс открывает только шлюз,
  поэтому сессия, пользователь, метки и метаданные паспорта есть у каждой генерации; штатная маска Langfuse (`langfuse_masking_function`) ставится первой, до любого отказа, —
  она одинаково работает на успехе, на сбое вызова и на отказе самого прокси, поэтому строгая маска журнала не зависит
  от пути вызова;
* вызов шлюза целиком не отключается от колбэков (`no-log` не ставится никому): LiteLLM при `no-log` пропускает и
  колбэки учёта расхода (`_ProxyDBLogger`, `RouterBudgetLimiting`), и CRM выпала бы из расхода ключа, «Расходов» и
  дневного предела поставщика. Дубль записи до ИИ-3 снимает CRM: она не пишет генерацию из кода (`agents/llm.py`),
  запись вызова модели — у шлюза;
* `log_pre_api_call` — вызов, отклонённый самим прокси (паспорт, ключ, бюджет, лимит), до модели не доходит, но прокси
  пишет в журнал всё присланное клиентом как есть, в том числе вне входа и выхода (`model.parameters`, пользователь,
  сессия, метки), куда штатная маска Langfuse не достаёт: все сведения для журнала проходят ту же строгую маску, а если
  маска не справилась — заменяются заглушкой;
* `async_logging_hook` / `logging_hook` — перед штатной записью журнала на успехе: та же строгая маска запроса и ответа
  (`rt_ai.masking`), на ответ клиенту маска не влияет;
* подставная модель стенда — штатный `mock_response` прокси, включается на сервере (клиентское поле прокси игнорирует);
  на функции с разбором (`stub-answers.json`: заявка, прайс, шапка письма) отвечает правдоподобным JSON по схеме
  функции, на остальные — текстом-заглушкой.

Режим без паспорта — одна настройка `RT_AI_PASSPORT_MODE`, значение по умолчанию задаёт только
`infra/compose/base.yml`: `reject` — 422 до модели; `warn` (и пустое) — нарушение в лог и метка `passport-violation`,
вызов идёт. Паспорт требуется от каждого вида вызова, кроме названных в `SERVICE_CALLS` (за ними нет модели): новый
или незнакомый вид вызова проверяется, а не пропускается. Обходные входы к поставщику (`/anthropic/*`, `/gemini/*` и
другие pass-through: ключ поставщика из окружения мимо маршрутизатора, паспорта и дневного предела) закрыты в обоих
режимах.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import jsonschema
from rt_ai.masking import (
    DEFAULT_POLICY,
    PiiPolicy,
    TokenMap,
    literal_tokens,
    mask_for_model,
    mask_for_model_reversible,
    mask_text,
    restore,
)

try:  # в тестах без LiteLLM обработчик проверяется как обычный класс
    from litellm.integrations.custom_logger import CustomLogger
except ImportError:  # pragma: no cover
    CustomLogger = object  # type: ignore[assignment,misc]
    NO_UPSTREAM_CALL = "litellm_no_upstream_llm_call"
else:  # пропажа метки в новой версии LiteLLM должна ронять старт, а не молча отключать обработчик и маску отказа
    from litellm.constants import LITELLM_LOGGING_NO_UPSTREAM_LLM_CALL as NO_UPSTREAM_CALL

log = logging.getLogger("rt_ai_gateway")

SCHEMA_PATH = Path(__file__).with_name("call-passport.schema.json")
_VALIDATOR = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
#: Виды вызова чата и эмбеддингов: ими ходит общий клиент `rt-ai`, на них есть подставные ответы стенда.
MODEL_CALLS = frozenset(
    {"completion", "acompletion", "text_completion", "atext_completion", "embeddings", "aembedding"}
)
#: Единственные виды вызова без паспорта: список и вызов инструментов MCP — модели за ними нет.
SERVICE_CALLS = frozenset({"list_mcp_tools", "call_mcp_tool"})
PASS_THROUGH_CALL = "pass_through_endpoint"
REQUEST_TEXT_FIELDS = ("messages", "input", "prompt", "instructions")
REVERSIBLE_CALLS = frozenset({"completion", "acompletion", "text_completion", "atext_completion"})
MASK_DEPTH = 32
TOO_DEEP = "[too deep]"
UNAVAILABLE = "[unavailable]"
TOO_LARGE = "[too large]"
# Отказанный вызов маскируется синхронно в процессе шлюза, а прислать его может кто угодно изнутри сети (ключ не нужен):
# размер того, что идёт в маску и журнал отказа, ограничен. 8 000 знаков на строку — длиннее наших системных промптов и
# обычного письма; всего 64 000 знаков и 5 000 значений — тело для разбора причины отказа, маска которого занимает
# десятки миллисекунд.
REFUSED_STRING_LIMIT = 8_000
REFUSED_TOTAL_LIMIT = 64_000
REFUSED_VALUE_LIMIT = 5_000
# Причина отказа читается из этих полей: у каждого свой запас, присланное клиентом его не расходует.
DIAGNOSIS_FIELDS = frozenset(
    {
        "model",
        "tags",
        "endpoint",
        "litellm_call_id",
        "litellm_trace_id",
        "requester_ip_address",
        "user_api_key",
        "user_api_key_hash",
        "user_api_key_alias",
        "user_api_key_user_id",
        "user_api_key_team_id",
        "user_api_key_request_route",
    }
)
DIAGNOSIS_TOTAL_LIMIT = 2_000
DIAGNOSIS_VALUE_LIMIT = 64
# Словари прокси, в `metadata` которых вместе с его полями лежат и поля клиента: сверх запаса чужие имена не пишутся.
METADATA_FIELDS = ("metadata", "litellm_metadata")
PROXY_METADATA_FIELDS = DIAGNOSIS_FIELDS | {"headers", "requester_metadata", "model_group", "model_group_size"}
_KEY_HASH = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.IGNORECASE)
TOKEN_TTL_SECONDS = 900.0
TOKEN_MAPS_LIMIT = 10_000
STUB_TEXT = "[stub] Подставной ответ модели стенда."
STUB_ANSWERS_PATH = Path(__file__).with_name("stub-answers.json")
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
        "tags": [
            f"system={passport['system']}",
            f"feature={passport['function']}",
            f"model={passport['model_alias']}",
        ],
    }


_TEXT_KEYS = frozenset({"content", "text", "input", "prompt", "arguments", "tool_calls", "function"})


def mask_request(value: Any, policy: PiiPolicy = DEFAULT_POLICY, tokens: TokenMap | None = None) -> Any:
    """Запрос к модели по политике: маска строк сообщений и текстовых частей; бинарное (`data:`) не трогается.

    С `tokens` маска обратимая (токены `[вид-N]`, значения — в `tokens`), без него — необратимая (`[вид]`).
    """
    if isinstance(value, str):
        if value.startswith("data:"):
            return value
        return mask_for_model(value, policy) if tokens is None else mask_for_model_reversible(value, policy, tokens)
    if isinstance(value, list | tuple):
        return [mask_request(v, policy, tokens) for v in value]
    if isinstance(value, Mapping):
        return {k: mask_request(v, policy, tokens) if k in _TEXT_KEYS else v for k, v in value.items()}
    return value


def _restore_in(holder: Any, names: tuple[str, ...], tokens: Mapping[str, str]) -> None:
    for name in names:
        current = holder.get(name) if isinstance(holder, dict) else getattr(holder, name, None)
        if isinstance(current, str):
            value: Any = restore(current, tokens)
        elif isinstance(current, list):
            value = [
                {**part, "text": restore(part["text"], tokens)}
                if isinstance(part, dict) and isinstance(part.get("text"), str)
                else part
                for part in current
            ]
        else:
            continue
        if isinstance(holder, dict):
            holder[name] = value
        else:
            setattr(holder, name, value)


def restore_response(response: Any, tokens: Mapping[str, str]) -> None:
    """Токены ответа модели — обратно в значения: текст, части текста и аргументы вызовов инструментов (на месте)."""
    choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
    for choice in choices or []:
        _restore_in(choice, ("text",), tokens)
        message = choice.get("message") if isinstance(choice, dict) else getattr(choice, "message", None)
        if message is None:
            continue
        _restore_in(message, ("content",), tokens)
        calls = message.get("tool_calls") if isinstance(message, dict) else getattr(message, "tool_calls", None)
        legacy = message.get("function_call") if isinstance(message, dict) else getattr(message, "function_call", None)
        for call in [*(calls or []), *([legacy] if legacy is not None else [])]:
            function = call.get("function", call) if isinstance(call, dict) else getattr(call, "function", call)
            _restore_in(function, ("arguments",), tokens)


class _Budget:
    """Сколько знаков и значений отказанного вызова ещё идёт в маску; сверх этого — заглушка."""

    def __init__(self, chars: int = REFUSED_TOTAL_LIMIT, values: int = REFUSED_VALUE_LIMIT) -> None:
        self.chars = chars
        self.values = values
        self.spent = False  # общий запас кончился (одна слишком длинная строка его не расходует)

    def take(self, value: Any) -> bool:
        self.values -= 1
        size = len(value) if isinstance(value, str) else 0
        if size > REFUSED_STRING_LIMIT and self.values >= 0:
            return False
        if self.values < 0 or size > self.chars:
            self.spent = True
            return False
        self.chars -= size
        return True


def _stub(value: Any, text: str) -> Any:
    """Заглушка того же типа: LiteLLM читает словари и списки тела уже после маски, и строка на их месте его роняет."""
    if isinstance(value, str):
        return text
    if isinstance(value, Mapping):
        return {text: text}
    if value and isinstance(value[0], Mapping):
        return [{"role": "user", "content": text}] if "role" in value[0] else []
    return type(value)([text]) if isinstance(value, list | tuple) else text


def mask_value(value: Any, *, keep_ids: bool = False, depth: int = 0, budget: _Budget | None = None) -> Any:
    """Строгая маска всех строк структуры, включая ключи; бинарное содержимое (data:-URL) в журнал не идёт.

    Глубже `MASK_DEPTH` структура заменяется заглушкой: вложенность задаёт клиент, а маска не должна падать от неё.
    `keep_ids` — не портить идентификаторы вида UUID (группы цифр в них похожи на телефон).
    `budget` — только для отказанного вызова: что не помещается, заменяется заглушкой того же типа без разбора, список
    обрезается по целым элементам. Принятый вызов пишется целиком.
    """
    if isinstance(value, str) and value.startswith("data:"):
        return "[binary]"
    if not isinstance(value, str | Mapping | list | tuple) or (isinstance(value, str) and not value):
        return value
    if budget is not None and not budget.take(value):
        return _stub(value, TOO_LARGE)
    if isinstance(value, str):
        return value if keep_ids and _ID.fullmatch(value) else mask_text(value)
    if depth >= MASK_DEPTH:
        return _stub(value, TOO_DEEP)

    def inner(item: Any) -> Any:
        return mask_value(item, keep_ids=keep_ids, depth=depth + 1, budget=budget)

    if isinstance(value, Mapping):
        masked: dict[Any, Any] = {}
        for key, item in value.items():
            if budget is not None and budget.spent:
                masked[TOO_LARGE] = TOO_LARGE
                break
            if isinstance(key, str):
                key = TOO_LARGE if budget is not None and not budget.take(key) else mask_text(key)
            masked[key] = inner(item)
        return masked
    items: list[Any] = []
    for item in value:
        entry = None if budget is not None and budget.spent else inner(item)
        if budget is not None and budget.spent:  # не поместившийся целиком элемент не пишется: половина сбивает чтение
            if not isinstance(item, Mapping):
                items.append(TOO_LARGE)
            elif "role" in item:
                items.append({"role": "user", "content": TOO_LARGE})
            break
        items.append(entry)
    return tuple(items) if isinstance(value, tuple) else items


def _mask_proxy_fields(fields: Mapping[Any, Any], content: _Budget, *, client_names: bool) -> dict[Any, Any]:
    """Словарь прокси по полям: поля причины отказа — из своего запаса, остальное — из общего на весь вызов.

    `client_names` — это `metadata`, где имена части полей задаёт клиент: они маскируются, а после исчерпания запаса
    не пишутся. В остальных словарях поле остаётся на месте при любом размере тела.
    """
    masked: dict[Any, Any] = {}
    for key, value in fields.items():
        name = key
        if client_names and isinstance(key, str) and key not in PROXY_METADATA_FIELDS:
            if content.spent or not content.take(key):
                masked[TOO_LARGE] = TOO_LARGE
                continue
            name = mask_text(key)
        if key == "call_type":
            masked[name] = value
        elif key == "litellm_params" and isinstance(value, Mapping):
            masked[name] = _mask_proxy_fields(value, content, client_names=False)
        elif key in METADATA_FIELDS and isinstance(value, Mapping):
            masked[name] = _mask_proxy_fields(value, content, client_names=True)
        else:
            own = _Budget(DIAGNOSIS_TOTAL_LIMIT, DIAGNOSIS_VALUE_LIMIT) if key in DIAGNOSIS_FIELDS else content
            masked[name] = mask_value(value, keep_ids=True, budget=own)
    return masked


def _placeholders(fields: Mapping[Any, Any], *, client_names: bool) -> dict[Any, Any]:
    """Замена без разбора, когда маска не сработала: те же поля и типы, из значений остаются только хеши и номера."""
    kept: dict[Any, Any] = {}
    for key, value in fields.items():
        if client_names and key not in PROXY_METADATA_FIELDS:
            continue
        if key == "call_type" or not isinstance(value, str | Mapping | list | tuple):
            kept[key] = value
        elif isinstance(value, str) and (_ID.fullmatch(value) or _KEY_HASH.fullmatch(value)):
            kept[key] = value
        elif key == "litellm_params" and isinstance(value, Mapping):
            kept[key] = _placeholders(value, client_names=False)
        elif key in METADATA_FIELDS and isinstance(value, Mapping):
            kept[key] = _placeholders(value, client_names=True)
        elif key in ("messages", "input") and isinstance(value, list):
            kept[key] = [{"role": "user", "content": UNAVAILABLE}]
        else:
            kept[key] = UNAVAILABLE if isinstance(value, str) else type(value)() if type(value) in (list, tuple) else {}
    return kept


def mask_refused_call(details: dict) -> None:
    """Сведения для журнала об отклонённом вызове — целиком через строгую маску, без перечня полей клиента.

    Значения заменяются копиями: само тело запроса общее с остальными обработчиками прокси и не меняется. Исключение
    здесь прокси проглотил бы и записал всё как есть, поэтому при любом сбое маски присланное заменяется заглушкой.
    Типы словарей и списков сохраняются: LiteLLM читает их после этого вызова (`litellm_params.get("metadata")`).
    """
    try:
        masked = _mask_proxy_fields(details, _Budget(), client_names=False)
    except Exception as error:  # noqa: BLE001 — см. выше: наружу исключение выпускать нельзя
        log.warning("ai journal mask failed (%s): the body of a refused call is dropped", type(error).__name__)
        masked = _placeholders(details, client_names=False)
    details.update(masked)


def _load_stub_answers() -> dict[str, Any]:
    answers = json.loads(STUB_ANSWERS_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in answers.items() if not k.startswith("$")}


STUB_ANSWERS = _load_stub_answers()


STUB_CONTEXT_TAGS = ("subject", "brief", "incoming", "letter")
STUB_CONTEXT_LIMIT = 160
STUB_CONTEXT_EMPTY = "(не передано)"


def _message_text(messages: Any) -> str:
    """Текст сообщений пользователя запроса (строка или части `text`) одной строкой."""
    chunks: list[str] = []
    for message in messages if isinstance(messages, list | tuple) else []:
        if not isinstance(message, Mapping) or message.get("role") == "system":
            continue
        content = message.get("content")
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            chunks.extend(p["text"] for p in content if isinstance(p, Mapping) and isinstance(p.get("text"), str))
    return "\n".join(chunks)


def _stub_context(messages: Any) -> dict[str, str]:
    text = _message_text(messages)
    found: dict[str, str] = {}
    for tag in STUB_CONTEXT_TAGS:
        match = re.search(rf"<{tag}>(.*?)</{tag}>", text, flags=re.DOTALL)
        value = " ".join(match.group(1).split()) if match else ""
        if len(value) > STUB_CONTEXT_LIMIT:
            value = value[: STUB_CONTEXT_LIMIT - 1] + "…"
        found[tag] = value or STUB_CONTEXT_EMPTY
    return found


def _fill(value: Any, context: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        for tag, text in context.items():
            value = value.replace("{{" + tag + "}}", text)
        return value
    if isinstance(value, list):
        return [_fill(v, context) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, context) for k, v in value.items()}
    return value


def stub_answer(metadata: Mapping[str, Any] | None, messages: Any = None) -> str:
    """Подставной ответ по функции вызова: JSON из `stub-answers.json` или текст-заглушка.

    Функция — из паспорта, а пока клиент его не шлёт (до ИИ-2), из метки `feature=<функция>`.
    Строки `{{subject}}`, `{{brief}}`, `{{incoming}}`, `{{letter}}` в ответе заменяются текстом одноимённых
    тегов запроса (уже после маскирования ПД): на стенде видно, что контекст дошёл до модели.
    """
    passport = (metadata or {}).get("passport")
    function = passport.get("function") if isinstance(passport, Mapping) else None
    if not isinstance(function, str):
        tags = (metadata or {}).get("tags") or []
        function = next((t[8:] for t in tags if isinstance(t, str) and t.startswith("feature=")), None)
    answer = STUB_ANSWERS.get(function) if isinstance(function, str) else None
    if answer is None:
        return STUB_TEXT
    return json.dumps(_fill(answer, _stub_context(messages)), ensure_ascii=False)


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
        mode = source.get("RT_AI_PASSPORT_MODE", "").strip().lower()
        if mode not in ("", "warn", "reject"):
            log.warning("unknown RT_AI_PASSPORT_MODE=%r: calls without a passport are let through", mode)
        self.reject = mode == "reject"
        self.stub = stub_enabled(source)
        self.violations = 0
        self._token_maps: dict[str, tuple[float, TokenMap]] = {}  # только память процесса; в журнал и metadata не идёт

    def _keep_tokens(self, call_id: str, tokens: TokenMap) -> None:
        now = time.monotonic()
        if len(self._token_maps) >= TOKEN_MAPS_LIMIT // 2:
            for key in [k for k, (at, _) in self._token_maps.items() if now - at > TOKEN_TTL_SECONDS]:
                del self._token_maps[key]
        while len(self._token_maps) >= TOKEN_MAPS_LIMIT:  # самый старый (порядок вставки) — потерянный вызов
            del self._token_maps[next(iter(self._token_maps))]
        self._token_maps[call_id] = (now, tokens)

    async def async_pre_call_hook(self, user_api_key_dict: Any, cache: Any, data: dict, call_type: str) -> dict:
        if call_type in SERVICE_CALLS:
            return data
        if call_type == PASS_THROUGH_CALL:  # тело уходит поставщику как есть — ничего в него не дописываем
            self._note_violation(data, data.get("metadata"), ["pass_through"])
            self._refuse(403, {"error": "route_closed"})
        data.pop("no-log", None)  # отключило бы и колбэки учёта расхода и бюджета; клиенту этот флаг не отдаём
        # У части входов прокси свои поля держит в `litellm_metadata`, а `metadata` — поле клиента для поставщика.
        bucket = "litellm_metadata" if isinstance(data.get("litellm_metadata"), dict) else "metadata"
        metadata = data.get(bucket)
        if not isinstance(metadata, dict):
            metadata = data[bucket] = {}
        client = data.get("metadata")
        source = client if isinstance(client, dict) and "passport" in client else metadata
        # Строгая маска журнала — первой: ниже есть отказ, а прокси пишет и отказанный вызов.
        metadata["langfuse_masking_function"] = mask_value
        problems = passport_problems(source)
        if problems:
            self._note_violation(data, metadata, problems)
        policy: PiiPolicy = DEFAULT_POLICY if problems else source["passport"]["pii_policy"]
        call_id = data.get("litellm_call_id")
        tokens: TokenMap | None = None
        if (
            call_type in REVERSIBLE_CALLS
            and not data.get("stream")
            and isinstance(call_id, str)
            and call_id
            and call_id not in self._token_maps  # повтор чужого id клиентом: без обратимости, но с маской
        ):
            # Метки, уже стоящие где угодно в запросе (клиент маскирует первым), заново не выдаются.
            tokens = TokenMap(
                literal_tokens(
                    [data.get(k) for k in ("messages", "input", "prompt", "tools", "functions", "response_format")]
                )
            )
        for key in REQUEST_TEXT_FIELDS:
            if data.get(key) is not None:
                data[key] = mask_request(data[key], policy, tokens)
        if problems and self.reject:  # после маски запроса: отказанное тело видят и другие обработчики прокси
            self._refuse(422, {"error": "passport_incomplete", "fields": problems})
        if tokens:
            self._keep_tokens(call_id, tokens)  # type: ignore[arg-type]
        tags = [t for t in metadata.get("tags") or [] if isinstance(t, str)]
        if problems:
            metadata["tags"] = [*tags, "passport-violation"]
        else:
            fields = journal_fields(source["passport"])
            step = metadata.get("step")
            if isinstance(step, str) and step:  # шаг графа агентов: генерации одного трейса различимы
                fields["generation_name"] = f"{fields['generation_name']}:{step}"
            fields["tags"] = [*tags, *(t for t in fields["tags"] if t not in tags)]
            metadata.update(fields)
        if self.stub and call_type in MODEL_CALLS:
            data["mock_response"] = stub_answer(metadata, data.get("messages"))
        return data

    def _note_violation(self, data: dict, metadata: Any, problems: list[str]) -> None:
        """Лог контейнера читают люди: всё, что прислал клиент (модель, метки), — через маску."""
        self.violations += 1
        tags = metadata.get("tags") if isinstance(metadata, Mapping) else None
        log.warning(
            "ai passport violation: model=%s tags=%s fields=%s",
            mask_value(data.get("model"), budget=_Budget()),
            mask_value(tags, budget=_Budget()),
            problems,
        )

    def _refuse(self, status: int, detail: dict) -> None:
        from fastapi import HTTPException

        raise HTTPException(status_code=status, detail=detail)

    async def async_post_call_success_hook(self, data: dict, user_api_key_dict: Any, response: Any) -> Any:
        """Ответ клиенту: токены маски запроса возвращаются исходными значениями; журнал маскируется отдельно и строго."""
        call_id = data.get("litellm_call_id")
        entry = self._token_maps.pop(call_id, None) if isinstance(call_id, str) else None
        if entry is not None:
            restore_response(response, entry[1])
        return response

    async def async_post_call_failure_hook(
        self,
        request_data: dict,
        original_exception: Exception,
        user_api_key_dict: Any,
        traceback_str: str | None = None,
    ) -> None:
        call_id = request_data.get("litellm_call_id")
        if isinstance(call_id, str):
            self._token_maps.pop(call_id, None)

    def log_pre_api_call(self, model: Any, messages: Any, kwargs: dict) -> None:
        if kwargs.get(NO_UPSTREAM_CALL):
            mask_refused_call(kwargs)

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
