"""Отказы шлюза на настоящем прокси LiteLLM: статус и запись в журнале на крупном теле (AI-REFUSE-1).

Запускается внутри контейнера с LiteLLM (ai-refusal-test.sh): прокси с обработчиком репозитория, приёмник журнала в том же
контейнере, поставщиков нет — отказ до них не доходит. Телефон и почта вымышленные.
"""

import gzip
import http.server
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

PROXY = "http://127.0.0.1:4000"
MASTER_KEY = "sk-synthetic-master"
PHONE, EMAIL = "+998 90 000 00 01", "refused.person@example.org"
TEXT = f"call {PHONE} or write {EMAIL}"
JOURNAL = bytearray()


class Sink(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.headers.get("content-encoding") == "gzip":
            raw = gzip.decompress(raw)
        JOURNAL.extend(raw)
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"successes":[],"errors":[]}')

    do_GET = do_POST

    def log_message(self, *args: object) -> None:
        pass


def send(path: str, body: object, key: str) -> int | str:
    headers = {"content-type": "application/json", "authorization": f"Bearer {key}"}
    request = urllib.request.Request(PROXY + path, None if body is None else json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError as error:
        return type(error).__name__


def chat(*contents: str, **more: object) -> tuple[str, dict]:
    messages = [{"role": "user", "content": content} for content in contents]
    return "/v1/chat/completions", {"model": "dialog-model", "messages": messages, **more}


def tools() -> list[dict]:
    fields = {f"field_{i}": {"type": "string", "description": TEXT} for i in range(100)}
    parameters = {"type": "object", "properties": fields}
    return [{"type": "function", "function": {"name": f"tool_{i}", "parameters": parameters}} for i in range(10)]


CASES = {
    "1 message": chat(TEXT),
    "225 messages": chat(*["hi"] * 225),
    "250 messages": chat(*["hi"] * 250),
    "300 messages": chat(*[TEXT] * 300),
    "6000 messages": chat(*[TEXT] * 6000),
    "embeddings, 500 strings": ("/v1/embeddings", {"model": "embed-model", "input": [TEXT] * 500}),
    "embeddings, 1000 strings": ("/v1/embeddings", {"model": "embed-model", "input": [TEXT] * 1000}),
    "10 tools of 100 fields": chat(TEXT, tools=tools()),
    "200000 digits": chat("1" * 200_000),
    "20000 metadata names": chat(TEXT, metadata={f"{EMAIL}-{i}": PHONE for i in range(20_000)}),
}


def main() -> int:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 3999), Sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with open("/tmp/proxy.log", "w") as log:
        proxy = subprocess.Popen(["litellm", "--config", "/x/config.yaml", "--port", "4000"], stdout=log, stderr=log)
    for _ in range(180):
        if send("/health/liveliness", None, MASTER_KEY) == 200:
            break
        time.sleep(1)
    failed = 0
    for refusal, key, expected, reason in (
        ("no passport", MASTER_KEY, 422, b"passport_incomplete"),
        ("wrong key", "sk-wrong", 400, b"No connected db"),  # без базы прокси отвечает на чужой ключ 400
    ):
        for name, (path, body) in CASES.items():
            seen = len(JOURNAL)
            started = time.monotonic()
            status = send(path, body, key)
            took = time.monotonic() - started
            deadline = time.monotonic() + 15
            while reason not in JOURNAL[seen:] and time.monotonic() < deadline:
                time.sleep(0.2)
            recorded = reason in JOURNAL[seen:]
            ok = status == expected and recorded and took < 20
            failed += not ok
            verdict = "ok" if ok else "FAIL:"
            print(f"{verdict} {refusal} | {name} | {status} in {took:.2f}s | record {'yes' if recorded else 'NO'}")
    time.sleep(3)
    for secret in (PHONE, EMAIL):
        if secret.encode() in JOURNAL:
            failed += 1
            print("FAIL: the journal holds a phone or an e-mail of a refused call")
    proxy.terminate()
    proxy.wait(30)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
