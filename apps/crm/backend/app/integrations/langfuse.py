"""Langfuse — оценки и датасеты CRM (SPEC §2, §13).

Трейсы вызовов моделей CRM не пишет: журнал ведёт шлюз ИИ по паспорту вызова (ADR-0035).
Здесь только то, чего шлюз не знает: решение человека по подсказке (`score`) и прогоны evals.

Если ключи не заданы — все функции работают как no-op (dev без профиля
observability). Персональные данные маскируются (`security/pii.py`).

Выключатель «Langfuse» в центре внешних сервисов (ADR-0024): процесс ставит `set_gate()`; пока
сервис выключен вручную, `client()` отдаёт None и оценки не пишутся.
"""

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from app.config import get_settings
from app.security.pii import langfuse_mask


def _never() -> bool:
    return False


_GATE: list[Callable[[], bool]] = [_never]


def set_gate(switched_off: Callable[[], bool]) -> None:
    """Источник «Langfuse выключен вручную» для процесса (контейнер зависимостей)."""
    _GATE[0] = switched_off


def client() -> Any | None:
    lf = _client()
    if lf is None or _GATE[0]():
        return None
    return lf


@lru_cache
def _client() -> Any | None:
    settings = get_settings()
    if not settings.langfuse_public_key or not settings.langfuse_secret_key.get_secret_value():
        return None
    from langfuse import Langfuse

    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=str(settings.langfuse_host),
        environment=settings.app_env,
        mask=langfuse_mask,
    )


def score(trace_id: str | None, name: str, value: str, comment: str | None = None) -> None:
    """Оценка трассы (решение человека по подсказке ИИ); без Langfuse или трассы — ничего."""
    lf = client()
    if lf is None or not trace_id:
        return
    lf.create_score(
        name=name, value=value, trace_id=trace_id, data_type="CATEGORICAL", comment=comment
    )
