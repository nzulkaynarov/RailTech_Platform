"""The agent reaches MCP servers by the compose service name: the Host check must let it through."""

import importlib
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.config import Settings, get_settings
from app.mcp.common import build_app

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


def status(app_url: str | None, host: str) -> int:
    app = build_app(MCPServer("crm-mcp"), "crm-mcp", 8102, app_url)
    with TestClient(app, base_url=f"http://{host}") as client:
        return client.post("/mcp", json=INIT, headers=HEADERS).status_code


def test_configured_service_host_passes_the_host_check() -> None:
    assert status("http://crm-mcp-crm:8102/mcp", "crm-mcp-crm:8102") == 200


def test_unknown_host_is_still_rejected() -> None:
    assert status("http://crm-mcp-crm:8102/mcp", "evil.example:8102") == 421


COMPOSE = Path(__file__).resolve().parents[5] / "infra" / "compose" / "base.yml"


@pytest.mark.parametrize("name", ["KB_MCP_URL", "CRM_MCP_URL", "DOCS_MCP_URL"])
def test_compose_urls_pass_the_host_check(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The servers read the same env as the bot (one compose anchor), so the compose URL passes."""
    match = re.search(rf"^\s+{name}: (\S+)$", COMPOSE.read_text(encoding="utf-8"), re.MULTILINE)
    assert match is not None
    url = match.group(1)
    monkeypatch.setenv(name, url)
    configured = str(getattr(Settings(), name.lower()))
    host = urlsplit(url).netloc
    app = build_app(MCPServer("x"), "x", urlsplit(url).port or 80, configured)
    with TestClient(app, base_url=f"http://{host}") as client:
        assert client.post("/mcp", json=INIT, headers=HEADERS).status_code == 200


SERVERS = {"kb": "KB_MCP_URL", "crm": "CRM_MCP_URL", "docs": "DOCS_MCP_URL"}
HOSTS = {"kb": "svc-kb:8101", "crm": "svc-crm:8102", "docs": "svc-docs:8103"}


@pytest.mark.parametrize("name", sorted(SERVERS))
def test_each_server_main_allows_its_own_configured_host(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`main()` of every server passes its own URL; the neighbour's host stays rejected."""
    module = importlib.import_module(f"app.mcp.{name}_server")
    for server, env in SERVERS.items():
        monkeypatch.setenv(env, f"http://{HOSTS[server]}/mcp")
    get_settings.cache_clear()
    captured: list[Starlette] = []
    monkeypatch.setattr(module, "create_server", lambda: MCPServer(name))
    monkeypatch.setattr(module, "serve", lambda app, _port: captured.append(app))
    try:
        module.main()
    finally:
        get_settings.cache_clear()
    (app,) = captured
    neighbour = HOSTS["kb" if name != "kb" else "crm"]
    with TestClient(app) as client:  # one lifespan per app: the session manager runs once
        own = client.post(f"http://{HOSTS[name]}/mcp", json=INIT, headers=HEADERS)
        other = client.post(f"http://{neighbour}/mcp", json=INIT, headers=HEADERS)
    assert own.status_code == 200
    assert other.status_code == 421
