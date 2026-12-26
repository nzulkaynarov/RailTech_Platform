"""Маршруты прокси, которые идут к поставщику мимо обработчика паспорта, — закрыты (ADR-0035, AI-REFUSE-1).

Подсчёт токенов, RAG, Assistants, очередь `queue/chat` и админские помощники консоли не вызывают `async_pre_call_hook`:
их нельзя ни проверить по паспорту, ни пометить, а код ансамбля ими не пользуется. LiteLLM 1.105.0 не даёт настройки, которая закрывает отдельный маршрут (кроме платной
`allowed_routes`), поэтому штатный хук запуска `LITELLM_WORKER_STARTUP_HOOKS` (infra/compose/base.yml) ставит перед ними
свои маршруты с отказом 403 — в обоих режимах паспорта, как и для сквозных маршрутов поставщиков (handler.py).

Список ведётся руками и верен для версии LiteLLM из Dockerfile. При смене версии сторож
infra/deploy/tests/ai-routes-test.sh сравнивает таблицу маршрутов прокси со снимком и падает на новых и пропавших:
новые маршруты прогоняются по настоящему прокси и разбираются (сюда, под обработчик или в «к модели не ходит»).
"""

from typing import Any

CLOSED_PATHS: tuple[str, ...] = (
    # подсчёт токенов на стороне поставщика: текст уходит к нему
    "/v1/responses/input_tokens",
    "/responses/input_tokens",
    "/openai/v1/responses/input_tokens",
    "/v1/messages/count_tokens",
    "/v1beta/models/{model_name:path}:countTokens",
    "/models/{model_name:path}:countTokens",
    "/utils/token_counter",
    # RAG: поиск и ответ модели внутри прокси
    "/v1/rag/query",
    "/rag/query",
    "/v1/rag/ingest",
    "/rag/ingest",
    # Assistants API — все методы: чтение и удаление тоже идут к поставщику мимо паспорта
    "/v1/assistants",
    "/assistants",
    "/v1/assistants/{assistant_id:path}",
    "/assistants/{assistant_id:path}",
    "/v1/threads",
    "/threads",
    "/v1/threads/{thread_id}",
    "/threads/{thread_id}",
    "/v1/threads/{thread_id}/messages",
    "/threads/{thread_id}/messages",
    "/v1/threads/{thread_id}/runs",
    "/threads/{thread_id}/runs",
    # очередь запросов: зовёт роутер напрямую
    "/queue/chat/completions",
    # помощники консоли прокси: свободный текст админа уходит поставщику
    "/usage/ai/chat",
    "/policy/templates/suggest",
    "/policy/templates/enrich",
    "/policy/templates/enrich/stream",
)
CLOSED_METHODS: list[str] = ["DELETE", "GET", "HEAD", "PATCH", "POST", "PUT"]


async def _closed() -> None:
    from fastapi import HTTPException

    raise HTTPException(status_code=403, detail={"error": "route_closed"})


def close(app: Any) -> None:
    """Свои маршруты в начале таблицы: совпадает первый, поздняя (ленивая) регистрация их не перекрывает."""
    from fastapi.routing import APIRoute

    app.router.routes[:0] = [APIRoute(path, _closed, methods=CLOSED_METHODS) for path in CLOSED_PATHS]


def close_routes_around_the_passport() -> None:
    """Хук запуска прокси. Сбой здесь останавливает запуск шлюза: открытым маршрут не остаётся."""
    from litellm.proxy.proxy_server import app

    close(app)
