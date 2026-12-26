"""Таблица маршрутов установленного прокси LiteLLM — по строке «МЕТОД путь», со всеми лениво подключаемыми модулями.

Запускается внутри контейнера с LiteLLM (infra/deploy/tests/ai-routes-test.sh); снимок в репозитории пишет только он.
"""

import logging
import sys

from fastapi.routing import APIWebSocketRoute, iter_route_contexts
from litellm.proxy._lazy_features import LAZY_FEATURES, register_all_features
from litellm.proxy.proxy_server import app

logging.disable(logging.CRITICAL)
register_all_features(app, LAZY_FEATURES)
rows: set[str] = set()
for route in iter_route_contexts(app.routes):
    if isinstance(route.original_route, APIWebSocketRoute):
        rows.add(f"WEBSOCKET {route.path}")
    elif route.methods:
        rows.update(f"{method} {route.path}" for method in route.methods)
    else:
        rows.add(f"{type(route.original_route).__name__.upper()} {route.path}")
sys.stdout.write("\n".join(sorted(rows)) + "\n")
