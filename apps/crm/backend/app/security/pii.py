"""Персональные данные в логах и трейсах CRM (SPEC §11, docs/systems/crm/BUSINESS.md §8).

Правила маски — одни на ансамбль, `rt_ai.masking` (ADR-0035): логи и трейсы всегда «строго»,
текст для модели — по настройке `ai.pii_policy`. Здесь только то, что относится к самому CRM:
обход структуры, процессор structlog и mask-функция Langfuse. Тексты в БД не маскируются.
"""

from collections.abc import Mapping, MutableMapping
from typing import Any, Final

from rt_ai.masking import mask_text

SAFE_LOG_KEYS: Final = frozenset(
    {"event", "level", "logger", "timestamp", "request_id", "lead_id", "trace_id", "exception"}
)


def mask_value(value: Any) -> Any:
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, Mapping):
        return {k: mask_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(mask_value(v) for v in value)
    return value


def structlog_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in list(event_dict.items()):
        if key not in SAFE_LOG_KEYS:
            event_dict[key] = mask_value(value)
    return event_dict


def langfuse_mask(*, data: Any, **_: Any) -> Any:
    """Сигнатура mask-функции Langfuse SDK: `mask(data=...)`."""
    return mask_value(data)
