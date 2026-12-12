"""Сторож ADR-0035 п. 4а: в EDS нет обращения к шлюзу ИИ и к библиотекам провайдеров мимо пакета `packages/rt-ai`.

Модель зовёт только `app/ai/calls.py` через `rt_ai.client.GatewayClient`. Исключения — перечень ниже, и он не растёт:
`config.py` хранит настройки, `provision.py` и `ai_cli.py` регистрируют виртуальный ключ (`/key/*`, не вызов модели).
Новый обход (свой HTTP-клиент к `/v1/chat/completions`, SDK провайдера, `litellm`, Langfuse из кода) — красный тест.
"""

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ALLOWED = frozenset({"app/config.py", "app/ai/calls.py", "app/ai/provision.py", "app/cli/ai_cli.py"})
FORBIDDEN_MODULES = frozenset(
    {
        "anthropic",
        "openai",
        "litellm",
        "langfuse",
        "ollama",
        "cohere",
        "mistralai",
        "google.genai",
        "google.generativeai",
        "langchain_openai",
        "langchain_anthropic",
        "langchain_google_genai",
    }
)
GATEWAY_TEXT = re.compile(
    r"chat/completions|/v1/responses|/v1/messages|/embeddings|litellm_api_key|litellm_base_url|api\.openai|anthropic\.com",
    re.I,
)


def find_direct_gateway_use(root: Path, base: Path) -> list[str]:
    """Файлы `root/**.py` (кроме перечня исключений), которые зовут шлюз или SDK провайдера мимо пакета."""
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(base).as_posix()
        if relative in ALLOWED:
            continue
        source = path.read_text(encoding="utf-8")
        modules: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)
                modules.update(f"{node.module}.{alias.name}" for alias in node.names)  # `from google import genai`
        banned = any(m == f or m.startswith(f"{f}.") for m in modules for f in FORBIDDEN_MODULES)
        if banned or GATEWAY_TEXT.search(source):
            found.append(relative)
    return found


def test_eds_has_no_direct_gateway_or_provider_access() -> None:
    assert find_direct_gateway_use(APP, APP.parent) == []


def test_allowed_list_has_only_existing_files() -> None:
    assert all((APP.parent / name).is_file() for name in ALLOWED)


def test_guard_goes_red_on_a_private_gateway_client(tmp_path: Path) -> None:
    app = tmp_path / "app"
    (app / "services").mkdir(parents=True)
    (app / "services" / "ok.py").write_text("from rt_ai.client import GatewayClient\n", encoding="utf-8")
    (app / "services" / "own_client.py").write_text(
        'import httpx\n\nasync def go(url):\n    return await httpx.AsyncClient().post(url + "/v1/chat/completions")\n',
        encoding="utf-8",
    )
    (app / "services" / "sdk.py").write_text("import openai\nfrom google.genai import Client\n", encoding="utf-8")
    (app / "services" / "key.py").write_text("def f(s):\n    return s.litellm_api_key\n", encoding="utf-8")
    (app / "services" / "google_alias.py").write_text("from google import genai\n", encoding="utf-8")
    (app / "services" / "lc.py").write_text("from langchain_openai import ChatOpenAI\n", encoding="utf-8")
    for name, path in [("responses", "/v1/responses"), ("messages", "/v1/messages"), ("embed", "/embeddings")]:
        (app / "services" / f"{name}.py").write_text(f'URL = "{path}"\n', encoding="utf-8")
    assert find_direct_gateway_use(app, tmp_path) == [
        "app/services/embed.py",
        "app/services/google_alias.py",
        "app/services/key.py",
        "app/services/lc.py",
        "app/services/messages.py",
        "app/services/own_client.py",
        "app/services/responses.py",
        "app/services/sdk.py",
    ]
