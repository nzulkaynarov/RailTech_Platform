#!/usr/bin/env python3
"""Every web address a server builds must be a screen of the Platform or the Cabinet (LINKS-1).

The servers (CRM, ERP, EDS, Platform BFF) put links into bells, bot buttons, e-mails and list rows. This
check reads their sources, takes every string that is a web address (literals, f-strings, `.format`
templates, Caddy redirects) and compares it with the route maps of the web apps
(`packages/contracts/web-routes/*.json`, generated from the web sources by `gen:routes`). It fails when an
address matches no route, carries a query parameter the screen does not read, or is a retired address that
only works through a temporary redirect. Standard library only; run: `python3 scripts/check_web_links.py`.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAPS = Path("packages/contracts/web-routes")

PLATFORM, CABINET = "platform", "cabinet"
#: Server sources and the web app their links open; a file may narrow or widen it below.
SOURCES: dict[str, tuple[str, ...]] = {
    "apps/platform/bff/app": (PLATFORM,),
    "apps/eds/app": (PLATFORM,),
    "apps/crm/backend/app": (PLATFORM,),
    "apps/erp/backend": (PLATFORM, CABINET),
}
TARGETS: dict[str, tuple[str, ...]] = {
    # buttons of the client bot open the Cabinet
    "apps/crm/backend/app/services/erp_bot_messages.py": (CABINET,),
    # bells and Telegram messages of Cabinet users
    "apps/erp/backend/portal/services/notice_sources.py": (CABINET,),
    # which module opens which Cabinet screen, and where a notice leads instead
    "apps/erp/backend/portal/services/doors.py": (CABINET,),
}
#: A one-off string that is no link: say why on its own line, `# web-links: ignore (reason)`.
MARKER = "web-links: ignore ("
CADDYFILES = ("infra/caddy/Caddyfile.dev", "infra/caddy/Caddyfile.prod")

#: Strings that look like a web address and are not one. Each entry says why; keep the list short.
NOT_WEB: dict[str, tuple[str, ...]] = {
    # the Django console of ERP, not a screen of the web apps
    "apps/erp/backend/core/dashboard.py": ("/admin/",),
    "apps/erp/backend/core/settings/": ("/admin/",),
    "apps/erp/backend/core/console_mount.py": ("/admin",),
    "apps/erp/backend/accounts/wizard.py": ("/admin/",),
    # log masking of paths, not links
    "apps/erp/backend/core/logging.py": ("/auth/magic/", "/public/"),
    # where CRM says a service is fixed: the BFF turns these into its own cards (`fix_card_of`)
    "apps/crm/backend/app/domain/external_registry.py": (
        "/integrations?",
        "/models",
        "/backups",
        "/clients",
        "/settings?",
    ),
    "apps/crm/backend/app/services/external_services/view.py": ("/system",),
    # the step -> place table of the setup checklist: the Platform maps steps by key, the path is not shown
    "apps/crm/backend/app/services/setup_checklist.py": (
        "/settings?",
        "/models",
        "/integrations",
        "/kb",
        "/users",
        "/leads",
    ),
    # paths of the services CRM calls, not of screens
    "apps/crm/backend/app/integrations/": ("/",),
    "apps/crm/backend/app/domain/erp_connector.py": ("/health", "/pairing/"),
    "apps/crm/backend/app/domain/telegram_webhook.py": ("/telegram/webhook",),
    "apps/crm/backend/app/domain/gdrive.py": ("/folders/",),
    # a file path inside the image
    "apps/crm/backend/app/config.py": ("/app/",),
}
#: ERP bell rows keep these tokens of the removed ERP front; the BFF never gives them to the browser
#: (`feeds/notifications.py`, `_PLATFORM_LINK`) and opens the request or the project instead.
ERP_BELL_TOKENS = re.compile(r"^(/crm/deals(/\{\})?|/crm/quotes|/crm/documents|/cabinet/deals)$")

#: Calls whose string arguments are addresses of an API, not of a screen.
API_CALLS = frozenset(
    "get post put patch delete head options request _request _get _post _put _patch _delete call _call send stream "
    "read mock api_route websocket route path re_path reverse include mount api_get api_post "
    "startswith endswith removeprefix removesuffix split partition replace strip lstrip rstrip".split()
)
HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
#: Names that say "this string is a link": a plain `/…` there is checked even if its first segment is unknown.
LINK_NAME = re.compile(r"(^|_)(paths?|links?|href|urls?|screens?)$", re.IGNORECASE)
SKIP_DIRS = {
    ".venv",
    ".venv-tools",
    "tests",
    "test",
    "migrations",
    "node_modules",
    "__pycache__",
    "staticfiles",
}
#: A quoted string that starts like an address: `"/…"`, `"{x}/…"`, `"?…"`.
QUICK = re.compile(r"""["'](\{[^"'\n]*\})?[/?]""")
BRACES = re.compile(r"\{[^{}]*\}")

HINT = (
    "What to do: use an address of packages/contracts/web-routes/{platform,cabinet}.json (a screen that exists and "
    "reads these parameters). New screen or parameter in the web app? Regenerate: `cd apps/platform/web && pnpm "
    "gen:routes` / `cd apps/cabinet && npm run gen:routes`. A string that is not a web address goes to NOT_WEB in "
    "scripts/check_web_links.py with the reason."
)


@dataclass(frozen=True)
class Address:
    file: str
    line: int
    text: str  # placeholders are `{}`
    based: bool  # written after a base address: f"{base}/…"
    marked: bool = False  # the line says `web-links: ignore (reason)`


@dataclass(frozen=True)
class RouteMap:
    routes: dict[str, frozenset[str]]
    retired: tuple[str, ...]

    @property
    def heads(self) -> set[str]:
        return {
            path.split("/")[1] for path in [*self.routes, *(r.split("?")[0] for r in self.retired)]
        } - {""}


def load_maps(root: Path) -> dict[str, RouteMap]:
    maps = {}
    for app in (PLATFORM, CABINET):
        raw = json.loads((root / MAPS / f"{app}.json").read_text(encoding="utf-8"))
        maps[app] = RouteMap(
            {r["path"]: frozenset(r["query"]) for r in raw["routes"]}, tuple(raw["retired"])
        )
    return maps


# --- matching ---------------------------------------------------------------------------------


def _split(address: str) -> tuple[list[str], list[tuple[str, str]]]:
    address = address.split("#", 1)[0]
    path, _, search = address.partition("?")
    pairs = [(k, v) for k, _, v in (p.partition("=") for p in search.split("&") if p)]
    return [s for s in path.split("/") if s], pairs


def _path_matches(segments: list[str], pattern: str) -> bool:
    wanted = [s for s in pattern.split("/") if s]
    if len(wanted) != len(segments):
        return False
    return all(w.startswith(":") or w == s for w, s in zip(wanted, segments))


def _retired(address: str, patterns: tuple[str, ...]) -> str | None:
    segments, pairs = _split(address)
    given = dict(pairs)
    for pattern in patterns:
        path, _, conditions = pattern.partition("?")
        if not _path_matches(segments, path):
            continue
        wanted = [c.partition("=") for c in conditions.split("&") if c]
        # a literal route wins over a retired `:id` (`/eds/drafts` is retired, `/eds/drafts/:id` is not)
        if all(key in given and (not value or given[key] == value) for key, _, value in wanted):
            return pattern
    return None


def problem(address: str, app: RouteMap) -> str | None:
    """Why this address does not open a screen of this web app; None when it does."""
    old = _retired(address, app.retired)
    if old:
        return f"retired address ({old}): it works only through a temporary redirect, build the current one"
    segments, pairs = _split(address)
    # an exact route first, then the ones with parameters
    matches = [p for p in app.routes if _path_matches(segments, p)]
    if not matches:
        return "no such screen (the route map has no route for this path)"
    route = sorted(matches, key=lambda p: p.count(":"))[0]
    unread = sorted({key for key, _ in pairs if "{" not in key} - app.routes[route])
    if unread:
        return f"the screen {route} does not read the parameter(s) {', '.join(unread)}"
    return None


#: `?v=…` after an API file address is a cache key, not a screen parameter.
CACHE_KEYS = frozenset({"v"})


def _query_only_problem(address: str, apps: list[RouteMap]) -> str | None:
    """`f"{path}?focus=…"`: the path is a variable — at least some screen must read each parameter."""
    _, pairs = _split("/x" + address[address.index("?") :])
    known = {name for app in apps for query in app.routes.values() for name in query}
    unread = sorted({key for key, _ in pairs if "{" not in key} - known - CACHE_KEYS)
    return f"no screen reads the parameter(s) {', '.join(unread)}" if unread else None


# --- extraction -------------------------------------------------------------------------------


def _text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return BRACES.sub("{}", node.value)
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(part.value) if isinstance(part, ast.Constant) else "{}" for part in node.values
        )
    return None


def _base_name(node: ast.AST) -> str:
    """The expression an address is written after: `base_url`, `self._platform_url`, `API`."""
    if (
        isinstance(node, ast.JoinedStr)
        and node.values
        and isinstance(node.values[0], ast.FormattedValue)
    ):
        return ast.unparse(node.values[0].value)
    return ""


def _call_name(call: ast.Call) -> str:
    func = call.func
    return (
        func.attr
        if isinstance(func, ast.Attribute)
        else func.id
        if isinstance(func, ast.Name)
        else ""
    )


def _is_api_call(call: ast.Call) -> bool:
    if _call_name(call) in API_CALLS:
        return True
    return any(isinstance(a, ast.Constant) and a.value in HTTP_METHODS for a in call.args)


def _context(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> tuple[bool, bool]:
    """(belongs to an API or a route declaration, sits where a link is expected)."""
    link = False
    child = node
    while child in parents:
        parent = parents[child]
        if isinstance(parent, ast.Call) and child is not parent.func and _is_api_call(parent):
            return True, False
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if child in parent.decorator_list:
                return True, False
            link = link or bool(LINK_NAME.search(parent.name))
            break
        names: list[str] = []
        if isinstance(parent, ast.keyword) and parent.arg == "prefix":
            return True, False  # a router prefix
        if isinstance(parent, ast.keyword) and parent.arg:
            names = [parent.arg]
        elif isinstance(parent, (ast.Assign, ast.AnnAssign)):
            targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            names = [getattr(t, "id", getattr(t, "attr", "")) for t in targets]
        elif isinstance(parent, ast.Dict) and child in parent.values:
            key = parent.keys[parent.values.index(child)]  # type: ignore[arg-type]
            names = [str(key.value)] if isinstance(key, ast.Constant) else []
        link = link or any(LINK_NAME.search(name) for name in names)
        child = parent
    return False, link


def python_addresses(path: Path, relative: str, heads: set[str]) -> list[Address]:
    source = path.read_text(encoding="utf-8")
    if not QUICK.search(source):
        return []  # no quoted text that could be an address: do not parse the file
    tree = ast.parse(source)
    lines = source.splitlines()
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    found = []
    for node in ast.walk(tree):
        if isinstance(parents.get(node), ast.JoinedStr):
            continue
        text = _text(node)
        if text is None or any(c.isspace() for c in text):
            continue
        based = text.startswith("{}/") or text.startswith("{}?")
        if based:
            if "api" in _base_name(node).lower():
                continue  # f"{API}/…" is a request to a service
            text = text[2:]
        if not re.match(r"^/[A-Za-z{?]|^\?[A-Za-z]|^/$", text) or text.startswith("/api/"):
            continue
        api, link = _context(node, parents)
        if api:
            continue
        head = re.split(r"[/?#]", text[1:], maxsplit=1)[0]
        query_only = text.startswith("?") and based
        # a plain address: a known screen segment, or any address in a place that holds links
        if not (
            query_only
            or head in heads
            or (link and text.startswith("/") and head and "{" not in head)
        ):
            continue
        found.append(Address(relative, node.lineno, text, based, MARKER in lines[node.lineno - 1]))
    return found


def caddy_addresses(path: Path, relative: str) -> list[Address]:
    found = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = re.match(r"\s*redir\s+(?:@\S+\s+)?\{args\[0\]\}(/[^\s{]*)", line)
        if match:
            found.append(Address(relative, number, match.group(1), True))
    return found


def _skipped(address: Address) -> bool:
    if address.marked:
        return True
    for prefix, allowed in NOT_WEB.items():
        if address.file.startswith(prefix) and address.text.startswith(allowed):
            return True
    return address.file.startswith("apps/erp/") and bool(ERP_BELL_TOKENS.match(address.text))


def _python_files(directory: Path) -> list[Path]:
    found = []
    for folder, folders, files in os.walk(directory):
        folders[:] = [f for f in folders if f not in SKIP_DIRS]
        found += [
            Path(folder) / f
            for f in files
            if f.endswith(".py") and not f.startswith("test_") and f != "conftest.py"
        ]
    return sorted(found)


def sources(root: Path) -> list[tuple[Address, tuple[str, ...]]]:
    maps = load_maps(root)
    heads = maps[PLATFORM].heads | maps[CABINET].heads
    result: list[tuple[Address, tuple[str, ...]]] = []
    for directory, targets in SOURCES.items():
        for path in _python_files(root / directory):
            relative = path.relative_to(root).as_posix()
            for address in python_addresses(path, relative, heads):
                result.append((address, TARGETS.get(relative, targets)))
    for relative in CADDYFILES:
        if (root / relative).exists():
            result += [(a, (PLATFORM, CABINET)) for a in caddy_addresses(root / relative, relative)]
    return result


def check(root: Path = ROOT) -> list[str]:
    maps = load_maps(root)
    failures = []
    for address, targets in sources(root):
        if _skipped(address):
            continue
        apps = [maps[name] for name in targets]
        if address.text.startswith("?"):
            reason = _query_only_problem(address.text, apps)
        else:
            reasons = [problem(address.text, app) for app in apps]
            reason = None if None in reasons else reasons[0]
        if reason:
            failures.append(f"{address.file}:{address.line}: {address.text} — {reason}")
    return failures


def main() -> int:
    failures = check()
    if failures:
        print("\n".join(failures), HINT, sep="\n\n", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
