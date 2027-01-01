"""BFF route guards → `web/src/app/routeGates.generated.ts` (TEMPLATE-DOOR-1).

A page is opened by the rule of the data it reads, so the web takes that rule from the server
instead of writing it down again. Only the operations the web names are written: the reads of
every section (`web/src/app/pageReads.json`) and of the template tabs (`templateTabReads.json`).

Run from `apps/platform/bff`: `uv run python ../scripts/gen_route_gates.py [--check]`.
"""

import json
import sys
from pathlib import Path
from typing import Any

from fastapi.routing import APIRoute

PLATFORM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLATFORM / "bff"))

from app.deps import GUARD_ATTR  # noqa: E402
from app.main import app  # noqa: E402

WEB = PLATFORM / "web" / "src" / "app"
OUT = WEB / "routeGates.generated.ts"


def _guards(dependant: Any, found: list[Any]) -> None:
    guard = getattr(dependant.call, GUARD_ATTR, None)
    if guard is not None:
        found.append(guard)
    for sub in dependant.dependencies:
        _guards(sub, found)


def _routes(router: Any, inherited: list[Any]) -> Any:
    for route in router.routes:
        if isinstance(route, APIRoute):
            yield route, inherited
        elif hasattr(route, "original_router"):
            extra = [d.dependency for d in route.include_context.dependencies]
            yield from _routes(route.original_router, inherited + extra)


def route_gates() -> dict[str, list[Any]]:
    """operationId of every GET route → its guards, `[mode, [[resource, level], ...]]`."""
    table: dict[str, list[Any]] = {}
    for route, inherited in _routes(app.router, []):
        if "GET" not in (route.methods or ()) or route.operation_id is None:
            continue
        found: list[Any] = []
        _guards(route.dependant, found)
        found += [g for g in (getattr(d, GUARD_ATTR, None) for d in inherited) if g is not None]
        table[route.operation_id] = [[mode, [list(r) for r in rules]] for mode, rules in found]
    return table


def named_operations() -> list[str]:
    pages = json.loads((WEB / "pageReads.json").read_text(encoding="utf-8"))
    tabs = json.loads((WEB / "templateTabReads.json").read_text(encoding="utf-8"))
    return sorted({op for ops in pages.values() for op in ops} | set(tabs.values()))


def render() -> str:
    gates = route_gates()
    missing = [op for op in named_operations() if op not in gates]
    if missing:
        raise SystemExit(f"no GET route with operationId: {', '.join(missing)}")
    lines = [
        "// Generated from the BFF route guards by apps/platform/scripts/gen_route_gates.py",
        "// (`make -C apps/platform rbac`). Do not edit by hand.",
        "",
        "export type GateRule = readonly [resource: string, level: string];",
        "export type Gate = readonly (readonly ["
        '"any" | "all" | "any_section", readonly GateRule[]])[];',
        "",
        "export const ROUTE_GATES = {",
    ]
    for op in named_operations():
        parts = []
        for mode, rules in gates[op]:
            body = ", ".join(f'["{resource}", "{level}"]' for resource, level in rules)
            parts.append(f'["{mode}", [{body}]]')
        lines.append(f"  {op}: [{', '.join(parts)}],")
    lines += [
        "} as const satisfies Record<string, Gate>;",
        "",
        "export type ReadOperation = keyof typeof ROUTE_GATES;",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            raise SystemExit(f"{OUT.name} is stale: make -C apps/platform rbac")
    else:
        OUT.write_text(text, encoding="utf-8")
