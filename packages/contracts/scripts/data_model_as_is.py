"""As-is реестр физической модели данных (MODEL-ASIS-2): схемы и поля, извлечённые из контрактов автоматически.

Источники: openapi/*.yaml (components.schemas; 3.0.3 и 3.1) и events/** (конверт один раз, общие $defs доменов,
схемы data каждого типа события). Результат — data-model/as-is/*.json: ключи отсортированы, порядок стабилен,
ни времени, ни абсолютных путей; повторный запуск даёт те же байты (проверяет tests/test_data_model_as_is.py).

Правила: $ref даёт только имя цели (не разворачивается); nullable из 3.0 (`nullable: true`) и 3.1 (`type: [x, 'null']`,
`anyOf`/`oneOf` с null) сводится к одному `nullable: true`; allOf/oneOf/anyOf записываются как есть (без null-члена).

Запуск: uv run python scripts/data_model_as_is.py [--check]   (--check — только сверка с закоммиченным).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import yaml
from contracts_events import CONTRACTS, ENVELOPE, EVENTS, event_types, load_json

OPENAPI = CONTRACTS / "openapi"
OUT = CONTRACTS / "data-model" / "as-is"
COMPOSITIONS = ("allOf", "oneOf", "anyOf")
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _is_null(node: Any) -> bool:
    return isinstance(node, dict) and (node.get("type") == "null" or node.get("const", 0) is None and "const" in node)


def describe(node: Any) -> dict[str, Any]:
    """Единый дескриптор узла схемы (тип, формат, nullable, ссылка, состав, вложенные свойства)."""
    if not isinstance(node, dict):
        return {"any": True} if node is True else {"never": True}
    out: dict[str, Any] = {}
    nullable = node.get("nullable") is True
    if "$ref" in node:
        ref, _, frag = node["$ref"].partition("#")
        out["ref"] = frag.rsplit("/", 1)[-1] if frag else Path(ref).name
        if ref:
            out["ref_file"] = Path(ref).name
    t = node.get("type")
    if isinstance(t, list):
        if "null" in t:
            nullable = True
        t = [x for x in t if x != "null"]
        t = t[0] if len(t) == 1 else (sorted(t) or None)
    if t is not None:
        out["type"] = t
    for key in ("format", "const", "enum"):
        if key in node:
            out[key] = node[key]
    for comp in COMPOSITIONS:
        if comp in node:
            members = [m for m in node[comp] if not _is_null(m)]
            if len(members) != len(node[comp]):
                nullable = True
            if comp != "allOf" and len(members) == 1 and len(node[comp]) == 2:
                # `anyOf: [X, null]` — это X nullable: сливаем дескриптор
                out.update({k: v for k, v in describe(members[0]).items() if k != "nullable"})
                nullable = nullable or describe(members[0]).get("nullable", False)
            else:
                out[comp] = [describe(m) for m in members]
    if "discriminator" in node:
        d = node["discriminator"]
        out["discriminator"] = d.get("propertyName") if isinstance(d, dict) else d
    if "properties" in node:
        required = set(node.get("required", []))
        props = {}
        for name, sub in node["properties"].items():
            d = describe(sub)
            d["required"] = name in required
            props[name] = d
        out["properties"] = props
    if "required" in node and "properties" not in node:
        out["required_names"] = sorted(node["required"])
    if "items" in node:
        out["items"] = describe(node["items"])
    ap = node.get("additionalProperties")
    if ap is not None:
        out["additionalProperties"] = ap if isinstance(ap, bool) else describe(ap)
    if nullable:
        out["nullable"] = True
    return out


def count_props(d: dict[str, Any]) -> int:
    """Все свойства дескриптора, включая вложенные (объекты, элементы массивов, члены состава)."""
    n = 0
    for sub in d.get("properties", {}).values():
        n += 1 + count_props(sub)
    if isinstance(d.get("items"), dict):
        n += count_props(d["items"])
    if isinstance(d.get("additionalProperties"), dict):
        n += count_props(d["additionalProperties"])
    for comp in COMPOSITIONS:
        for m in d.get(comp, []):
            n += count_props(m)
    return n


def signature(d: dict[str, Any]) -> str:
    shape = {n: (p.get("type"), p.get("ref"), p.get("format")) for n, p in sorted(d.get("properties", {}).items())}
    blob = json.dumps([d.get("type"), shape, [c for c in COMPOSITIONS if c in d]], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:10]  # noqa: S324 — не криптография, отпечаток формы


def extract_openapi() -> dict[str, dict[str, Any]]:
    result = {}
    for path in sorted(OPENAPI.glob("*.yaml")):
        doc = yaml.load(path.read_text(encoding="utf-8"), Loader=LOADER)  # noqa: S506 — SafeLoader
        schemas = (doc.get("components") or {}).get("schemas") or {}
        result[path.stem] = {
            "openapi": str(doc["openapi"]),
            "source": f"openapi/{path.name}",
            "schemas": {name: describe(s) for name, s in schemas.items()},
        }
    return result


def extract_events() -> dict[str, Any]:
    envelope = load_json(ENVELOPE)
    defs: dict[str, Any] = {}
    for p in sorted(EVENTS.glob("*/_defs.v*.json")):
        doc = load_json(p)
        defs[f"{p.parent.name}/{p.stem}"] = {n: describe(s) for n, s in doc.get("$defs", {}).items()}
    events = {}
    for t in event_types():
        events[t.name] = {
            "domain": t.domain,
            "entity": t.entity,
            "action": t.action,
            "version": t.version,
            "source": t.source,
            "data": describe(load_json(t.path)),
        }
    return {
        "envelope": {"source": ENVELOPE.relative_to(CONTRACTS).as_posix(), **describe(envelope)},
        "defs": defs,
        "events": events,
    }


def concept_key(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def summarize(openapi: dict[str, Any], events: dict[str, Any]) -> dict[str, Any]:
    named: list[tuple[str, str, dict[str, Any]]] = []  # (концепт, источник:имя, дескриптор)
    for stem, doc in openapi.items():
        named += [(concept_key(n), f"openapi/{stem}:{n}", d) for n, d in doc["schemas"].items()]
    for dom, defs in events["defs"].items():
        named += [(concept_key(n), f"events/{dom}:{n}", d) for n, d in defs.items()]
    concepts: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for key, where, d in named:
        concepts.setdefault(key, []).append((where, d))
    multi = {
        key: {
            "definitions": sorted(w for w, _ in items),
            "distinct_structures": len({signature(d) for _, d in items}),
        }
        for key, items in sorted(concepts.items())
        if len(items) > 1
    }
    hist: dict[str, int] = {}
    for items in concepts.values():
        hist[str(len(items))] = hist.get(str(len(items)), 0) + 1
    top_props = sum(len(d.get("properties", {})) for _, _, d in named)
    event_props = sum(len(e["data"].get("properties", {})) for e in events["events"].values())
    nested = sum(count_props(d) for _, _, d in named) + sum(count_props(e["data"]) for e in events["events"].values())
    return {
        "counts": {
            "openapi_files": len(openapi),
            "openapi_schemas": sum(len(d["schemas"]) for d in openapi.values()),
            "event_defs": sum(len(d) for d in events["defs"].values()),
            "event_types": len(events["events"]),
            "envelope_properties": len(events["envelope"].get("properties", {})),
            "schemas_total": len(named) + len(events["events"]),
            "properties_top_level_named": top_props,
            "properties_top_level_events": event_props,
            "properties_all_nested": nested + len(events["envelope"].get("properties", {})),
            "concepts": len(concepts),
            "concepts_with_variants": len(multi),
        },
        "concepts_by_variant_count": dict(sorted(hist.items(), key=lambda kv: int(kv[0]))),
        "concept_variants": multi,
    }


def dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def build() -> dict[str, str]:
    """Имя файла (относительно data-model/as-is) → содержимое."""
    openapi = extract_openapi()
    events = extract_events()
    files = {f"openapi/{stem}.json": dump(doc) for stem, doc in openapi.items()}
    files["events.json"] = dump(events)
    files["summary.json"] = dump(summarize(openapi, events))
    return files


def main(argv: list[str]) -> int:
    files = build()
    if "--check" in argv:
        stale = [n for n, c in files.items() if not (OUT / n).is_file() or (OUT / n).read_text(encoding="utf-8") != c]
        known = {p.relative_to(OUT).as_posix() for p in OUT.rglob("*.json")}
        stale += sorted(known - set(files))
        if stale:
            print(f"data-model/as-is устарел: {stale}; выполните make -C packages/contracts generate", file=sys.stderr)
            return 1
        return 0
    (OUT / "openapi").mkdir(parents=True, exist_ok=True)
    for old in OUT.rglob("*.json"):
        if old.relative_to(OUT).as_posix() not in files:
            old.unlink()
    for name, content in files.items():
        (OUT / name).write_text(content, encoding="utf-8")
    c = json.loads(files["summary.json"])["counts"]
    print(json.dumps(c, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
