"""Повтор задач очереди, зовущих модель: отказ шлюза по паспорту не повторяется (ADR-0035).

Паспорт собирает код, поэтому повтор получил бы тот же отказ: задача сразу `failed`.
"""

from procrastinate import RetryStrategy
from procrastinate.jobs import Job
from procrastinate.retry import RetryDecision

from app.integrations.litellm import GatewayRefusedError


class AiRetryStrategy(RetryStrategy):
    """`RetryStrategy` без повтора после отказа по паспорту."""

    def get_retry_decision(self, *, exception: BaseException, job: Job) -> RetryDecision | None:
        if isinstance(exception, GatewayRefusedError):
            return None
        return super().get_retry_decision(exception=exception, job=job)
