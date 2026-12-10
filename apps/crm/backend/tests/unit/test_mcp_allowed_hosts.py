"""The agent reaches MCP servers by the compose service name: the Host check must let it through."""

import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from app.config import Settings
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
