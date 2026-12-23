"""An aborted request always returns its database connection (ERP-POOL-1).

Real daphne, real PostgreSQL, real pool (3 + 5). Only the close timeout of daphne is shorter than in production, so that
its cancellation comes after a second instead of ten.
"""

import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest
from django.conf import settings
from django.db import connection

POOL_CAPACITY = 8
ABORTED_WAITING = 52


@pytest.fixture(scope="module")
def server(django_db_setup, tmp_path_factory):
    db = connection.settings_dict
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "core.tests.pool_server_settings",
        "DATABASE_URL": "postgresql://{USER}:{PASSWORD}@{HOST}:{PORT}/{NAME}".format(**db)
        + f"?sslmode={db['OPTIONS'].get('sslmode', 'disable')}",
        "DB_POOL_SIZE": "3",
        "DB_MAX_OVERFLOW": "5",
    }
    log = tmp_path_factory.mktemp("daphne") / "daphne.log"
    with log.open("w") as out:
        process = subprocess.Popen(
            [sys.executable, "-m", "daphne", "-b", "127.0.0.1", "-p", str(port)]
            + ["--application-close-timeout", "1", "core.asgi:application"],
            cwd=settings.BASE_DIR,
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                _get(port, "/pool/")
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(f"daphne did not start:\n{log.read_text()}")
                time.sleep(0.2)
        yield port, log
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _get(port, path, timeout=10):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as response:
        return response.status, response.read()


def _send(port, path):
    client = socket.create_connection(("127.0.0.1", port), timeout=10)
    client.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    return client


def _checked_out(port):
    return json.loads(_get(port, "/pool/")[1])["checked_out"]


def _wait_until_idle(port, seconds=20):
    deadline = time.monotonic() + seconds
    while (busy := _checked_out(port)) and time.monotonic() < deadline:
        time.sleep(0.2)
    return busy


def test_aborted_requests_return_every_connection(server):
    port, log = server
    # Eight slow requests take the whole pool, the rest wait for it; then every client goes away.
    clients = [_send(port, "/slow/?s=4") for _ in range(POOL_CAPACITY)]
    deadline = time.monotonic() + 10
    while _checked_out(port) < POOL_CAPACITY:
        assert time.monotonic() < deadline, "slow requests did not take the pool"
        time.sleep(0.05)
    clients += [_send(port, "/slow/?s=0.2") for _ in range(ABORTED_WAITING)]
    time.sleep(0.3)
    for client in clients:
        client.close()

    assert _wait_until_idle(port) == 0, "connections stayed checked out after the clients went away"
    started = time.monotonic()
    assert _get(port, "/ping/")[0] == 200
    assert time.monotonic() - started < 2
    assert _checked_out(port) == 0
    assert "took too long to shut down" in log.read_text(), "daphne never cancelled a request: nothing was tested"


def test_ordinary_request_and_file_upload_still_work(server):
    port, _ = server
    assert _get(port, "/ping/")[0] == 200
    content = b"x" * (3 * 1024 * 1024)  # above FILE_UPLOAD_MAX_MEMORY_SIZE: the body goes through a file
    body = (
        b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n" + content + b"\r\n--b--\r\n"
    )
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/upload/", data=body, headers={"Content-Type": "multipart/form-data; boundary=b"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        assert json.load(response) == {"size": len(content)}
    assert _wait_until_idle(port) == 0


def test_event_stream_is_delivered_and_released_on_disconnect(server):
    port, _ = server
    client = _send(port, "/stream/")
    received = b""
    while received.count(b"data: tick") < 3:
        chunk = client.recv(4096)
        assert chunk, received
        received += chunk
    client.close()
    assert _wait_until_idle(port) == 0


def test_websocket_route_still_answers(server):
    port, _ = server
    client = socket.create_connection(("127.0.0.1", port), timeout=10)
    client.sendall(
        b"GET /ws/notifications/ HTTP/1.1\r\nHost: localhost\r\nOrigin: http://localhost\r\n"
        b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + base64.b64encode(os.urandom(16)) + b"\r\n\r\n"
    )
    # The handshake is answered by the websocket branch of core.asgi, not by Django (which would say 404).
    assert client.recv(64).startswith(b"HTTP/1.1 101")
    client.close()
