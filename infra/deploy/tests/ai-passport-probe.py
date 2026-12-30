"""Вызовы продукта через настоящий прокси LiteLLM в режиме паспорта из compose (ADR-0035, AI-REJECT-1).

Запускается внутри контейнера с LiteLLM (ai-passport-test.sh) с подставной моделью: платных вызовов нет. Две роли в двух
процессах (у образа шлюза и у клиента свои пакеты `rt_ai`): без аргументов — поднимает прокси с конфигом репозитория и
проверяет маршруты без паспорта и управления; `client` — вызывает каждую функцию каждой системы общим клиентом
`packages/rt-ai`, которым ходят CRM, ERP и EDS. Перечень функций — из схемы паспорта.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

PROXY = "http://127.0.0.1:4000"
KEY = "sk-synthetic-master"
SCHEMA_FILE = "/x/call-passport.schema.json"
ALIASES = {"crm": "dialog-model", "erp": "intake-model", "eds": "draft-model"}
EMBEDDED = ("kb-search", "kb-ingest", "probe")
PDF = "data:application/pdf;base64,JVBERi0xLjQK"
PNG = "data:image/png;base64,iVBORw0KGgo="


def functions() -> dict[str, list[str]]:
    with open(SCHEMA_FILE, encoding="utf-8") as file:
        branches = json.load(file)["allOf"]
    return {
        b["if"]["properties"]["system"]["const"]: b["then"]["properties"]["function"]["enum"] for b in branches
    }


# --- роль `client`: клиент продукта ------------------------------------------------------------------------


async def client() -> int:
    from rt_ai.chat import ChatGateway
    from rt_ai.client import GatewayClient, GatewayConfig
    from rt_ai.passport import Author, Passport, PromptRef, RecordRef

    config = GatewayConfig(PROXY, KEY, timeout_s=60, retries=0)
    chat, structured = ChatGateway(config), GatewayClient(config)
    failed = 0

    def passport(system: str, function: str, alias: str) -> Passport:
        return Passport(
            system=system,
            function=function,
            model_alias=alias,
            prompt=PromptRef(function, "builtin"),
            session_id="check-probe",
            trace_id="probe",
            author=Author("system_rule", rule="probe"),
            record=RecordRef("check", function),
            pii_policy="business",
        )

    def report(ok: bool, name: str, detail: object) -> None:
        nonlocal failed
        failed += not ok
        print(f"{'ok' if ok else 'FAIL:'} {name} | {detail}")

    tool = {"type": "function", "function": {"name": "search_kb", "parameters": {"type": "object", "properties": {}}}}
    history = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "call +998 90 000 00 01"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "search_kb", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "{}"},
    ]
    for system, names in functions().items():
        for function in names:
            if system == "crm":
                reply = await chat.chat(
                    passport(system, function, ALIASES[system]),
                    history,
                    max_tokens=16,
                    tools=[tool],
                    metadata={"tags": [f"system={system}", f"feature={function}"], "step": "probe"},
                    extra={"disable_fallbacks": True},
                )
                report(reply.failure is None, f"{system}.{function} chat with tools", reply.failure or "200")
                if function in EMBEDDED:
                    vectors = await chat.embeddings(
                        passport(system, function, "embed-model"), ["ping"], dimensions=1536
                    )
                    # 200 — шлюз вызов принял; подставная модель отдаёт на эмбеддинг строку, и клиент зовёт
                    # такой ответ неразбираемым (так же в `warn`) — отказ шлюза виден по коду 4xx.
                    status = 200 if vectors.failure is None else vectors.failure.http_status
                    report(status == 200, f"{system}.{function} embeddings", status)
                continue
            content = [
                {"type": "text", "text": "probe"},
                {"type": "file", "file": {"file_data": PDF}},
                {"type": "image_url", "image_url": {"url": PNG}},
            ]
            result = await structured.call_json(
                passport(system, function, ALIASES[system]),
                system="s",
                user_content=content,
                schema={"type": "object"},
                max_tokens=16,
            )
            report(result.status == "ok", f"{system}.{function} json", result.error_code or result.status)
    await chat.close()
    return 1 if failed else 0


# --- роль по умолчанию: прокси, маршруты ---------------------------------------------------------------------


def send(method: str, path: str, body: object = None) -> tuple[int, str]:
    headers = {"content-type": "application/json", "authorization": f"Bearer {KEY}"}
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(PROXY + path, data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status, response.read().decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")
    except OSError as error:
        return 0, type(error).__name__


def config() -> str:
    """Конфиг репозитория и модели по умолчанию: без БД прокси берёт модели из конфига."""
    import yaml

    with open("/x/config.yaml", encoding="utf-8") as file:
        cfg = yaml.safe_load(file)
    with open("/x/models.yaml", encoding="utf-8") as file:
        cfg["model_list"] = yaml.safe_load(file)["model_list"]
    with open("/tmp/config.yaml", "w", encoding="utf-8") as file:
        yaml.safe_dump(cfg, file)
    return "/tmp/config.yaml"


def main() -> int:
    with open("/tmp/proxy.log", "w") as log:
        proxy = subprocess.Popen(["litellm", "--config", config(), "--port", "4000"], stdout=log, stderr=log)
    for _ in range(180):
        if send("GET", "/health/liveliness")[0] == 200:
            break
        time.sleep(1)
    failed = 0

    def report(ok: bool, name: str, detail: object) -> None:
        nonlocal failed
        failed += not ok
        print(f"{'ok' if ok else 'FAIL:'} {name} | {detail}", flush=True)

    env = {**os.environ, "PYTHONPATH": "/x/client"}
    failed += subprocess.run([sys.executable, __file__, "client"], env=env, check=False).returncode != 0

    messages = [{"role": "user", "content": "hi"}]
    bare = {
        "chat": ("/v1/chat/completions", {"model": "dialog-model", "messages": messages}),
        "chat, streaming": ("/v1/chat/completions", {"model": "dialog-model", "messages": messages, "stream": True}),
        "embeddings": ("/v1/embeddings", {"model": "embed-model", "input": ["hi"]}),
        "completions": ("/v1/completions", {"model": "dialog-model", "prompt": "hi"}),
        "responses": ("/v1/responses", {"model": "dialog-model", "input": "hi"}),
        "messages": ("/v1/messages", {"model": "dialog-model", "messages": messages, "max_tokens": 8}),
    }
    for name, (path, body) in bare.items():
        status, text = send("POST", path, body)
        report(status == 422 and "passport_incomplete" in text, f"no passport: {name}", status)

    # Маршруты здоровья и управления, которыми ходят compose, выкладка, CRM («Модели ИИ», «Расходы», монитор),
    # ERP и EDS (ключи): паспорт их не касается. Без БД часть отвечает своей ошибкой — но не отказом паспорта.
    for path in ("/health/liveliness", "/health/readiness"):
        status, _ = send("GET", path)
        report(status == 200, f"GET {path}", status)
    management = (
        ("GET", "/model/info", None),
        ("POST", "/model/new", {"model_name": "probe-model", "litellm_params": {"model": "openai/probe"}}),
        ("POST", "/model/delete", {"id": "probe"}),
        ("POST", "/model/block", {"model_id": "probe"}),
        ("POST", "/model/unblock", {"model_id": "probe"}),
        ("GET", "/provider/budgets", None),
        ("GET", "/get/config/callbacks", None),
        ("GET", "/router/settings", None),
        ("POST", "/config/update", {"router_settings": {"model_group_alias": {}}}),
        ("GET", "/spend/logs/v2?start_date=2026-01-01%2000:00:00&end_date=2026-01-02%2000:00:00", None),
        ("GET", "/key/info", None),
        ("POST", "/key/generate", {"key_alias": "probe"}),
        ("POST", "/key/update", {"key": "sk-probe"}),
    )
    for method, path, body in management:
        status, text = send(method, path, body)
        refused = status == 0 or "passport_incomplete" in text or "route_closed" in text
        report(not refused, f"{method} {path.split('?')[0]}", status)

    if failed:
        with open("/tmp/proxy.log") as log:
            print(log.read()[-4000:])
    proxy.terminate()
    proxy.wait(30)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(client()) if sys.argv[1:] == ["client"] else main())
