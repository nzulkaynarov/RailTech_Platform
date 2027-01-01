"""As-is реестр физической модели данных, слой интерфейсов (MODEL-ASIS-2): схемы и поля, извлечённые из контрактов.

Источники: openapi/*.yaml (components.schemas, paths; 3.0.3 и 3.1), events/** (конверт один раз, общие $defs доменов,
схемы data каждого типа) и bus/subscriptions.yaml (издатель и подписчики типа).
Результат — data-model/as-is (каталог общий с реестром таблиц MODEL-ASIS-1, чужих файлов не трогаем):

    interfaces.<контракт>.yaml   по одному на openapi/<контракт>.yaml: версия OpenAPI, число операций, схемы
                                 (поля по строке; used_by — operationId, где схема в запросе и в ответе)
    events.yaml                  конверт, общие $defs, схемы data каждого типа события, publisher и subscribers
    interfaces.summary.json      понятия (имена свойств), формы, значения enum не в lower_case, версии OpenAPI

Изменчивых счётчиков в git нет (GEN-REGISTRY-1): любое новое свойство меняло бы одну и ту же строку и давало конфликт
параллельных PR. Все числа считаются из контрактов на месте — summary(), печать: --report.

Строки — flow-YAML (валидный JSON, удобный diff); ключи отсортированы, ни времени, ни абсолютных путей: повторный
запуск даёт те же байты. Поле: type, format, nullable, required, enum, const, max_length, min_length, pattern, minimum,
maximum, default, description (первая строка), x (расширения x-*; все x-* документа — ещё и в разделе extensions).
`$ref` пишется только именем цели; nullable 3.0 и 3.1 сводится к одному `nullable: true`; allOf/oneOf/anyOf
записываются как есть (без null-члена).

Таблица «понятие -> шаблон имени свойства» (CONCEPT_PATTERNS ниже) единственная, её же печатает summary: по ней
считаются различные имена свойств каждого понятия (вход стандарта наименований). Шаблон применяется к имени целиком
без учёта регистра; имена-флаги (has_/is_/can_/show_/allow_) в понятия не попадают; имя может попасть в несколько
понятий. Формы (money, ссылки на человека и товар, error, pagination) и регистр значений enum — разделы summary.

Запуск: uv run python scripts/data_model_as_is.py [--check | --report]   (--check — только сверка с закоммиченным;
--report — полная сводка со счётчиками, ничего не пишет;
make -C packages/contracts data-model-as-is-interfaces — запись).
"""

from __future__ import annotations

import fnmatch
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from contracts_events import BUS, CONTRACTS, ENVELOPE, EVENTS, event_types, load_json

OPENAPI = CONTRACTS / "openapi"
OUT = CONTRACTS / "data-model" / "as-is"
COMPOSITIONS = ("allOf", "oneOf", "anyOf")
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
STALE_HINT = "реестр интерфейсов устарел — выполните make data-model-as-is-interfaces"
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
OWN_GLOBS = ("interfaces.*.yaml", "interfaces.summary.json", "events.yaml")  # только эти файлы мы создаём и удаляем

# Понятие -> шаблон имени свойства (регистр не важен, имя целиком). Единственная таблица понятий.
CONCEPT_PATTERNS: dict[str, str] = {
    "person_ref": r"(person|employee|user|manager|owner|author|assignee|contact|client_contact|responsible|signer|"
    r"signatory|deputy|member|staff|worker)(_?(id|ids|uuid|ref|name))?",
    "company_ref": r"(company|counterparty|client|customer|supplier|vendor|partner|organization|organisation|org|"
    r"seller|buyer|payer|consignee|shipper)(_?(id|ids|uuid|ref|name))?",
    "product_ref": r"(product|goods|good|item|sku|nomenclature|commodity|cargo|position|line)"
    r"(_?(id|ids|uuid|ref|name|code))?",
    "document_ref": r"(document|doc|contract|invoice|act|quote|offer|order|deal|request|file|attachment)"
    r"(_?(id|ids|uuid|ref))",
    "inn": r"(.*_)?(inn|tin|tax_id|taxpayer_id)(_.*)?",
    "phone": r"(.*_)?(phone|tel|telephone|mobile|msisdn)(_.*)?",
    "email": r"(.*_)?(e_?mail)(_.*)?",
    "amount": r"(.*_)?(amount|sum|total|price|cost|summa|margin|balance|fee|tax|vat|debt|paid)(_.*)?",
    "currency": r"(.*_)?(currency|ccy|cur)(_.*)?",
    "quantity": r"(.*_)?(quantity|qty|count|volume|weight|tonnage|mass)(_.*)?",
    "unit": r"(.*_)?(unit|uom|units)(_.*)?",
    "created": r"(created|create_date|creation_date|date_created)(_(at|on|date))?|.*_created_at",
    "updated": r"(updated|modified|update_date|date_updated)(_(at|on|date))?|.*_(updated|modified)_at",
    "status": r"(.*_)?(status|state|stage)(_.*)?",
    "number": r"(number|num|no|numero)(_.*)?|.*_(number|num|no)",
    "comment": r"(.*_)?(comment|comments|note|notes|remark|remarks|memo)(_.*)?",
}
_CONCEPTS = {k: re.compile(v, re.IGNORECASE) for k, v in CONCEPT_PATTERNS.items()}
_ERROR_WORDS = ("error", "problem")
_PAGE_KEYS = {
    "limit", "offset", "page", "page_size", "pagesize", "per_page", "size", "cursor", "after", "before", "next",
    "previous", "next_cursor", "has_more", "total", "count", "results", "items", "data", "total_count",
}  # fmt: skip
_PAGE_PARAMS = {
    "limit", "offset", "page", "page_size", "pagesize", "per_page", "size", "cursor", "after", "before", "next_cursor",
    "starting_after", "skip", "take",
}  # fmt: skip
_MONEY_NAME = re.compile(r"(.*_)?(amount|price|sum|total|cost|summa|fee|balance|debt)(_.*)?", re.IGNORECASE)
_NOT_MONEY = re.compile(r".*(percent|pct|rate|_at|_date|_count|_days)(_.*)?$", re.IGNORECASE)
_FLAG = re.compile(r"(has|is|can|show|allow)_", re.IGNORECASE)  # булевы флаги не относятся к понятию по имени
_MINOR = re.compile(r".*(minor|cents|tiyin|kopek)", re.IGNORECASE)


def _is_null(node: Any) -> bool:
    return isinstance(node, dict) and (node.get("type") == "null" or node.get("const", 0) is None and "const" in node)


def _matches(rx: re.Pattern[str], name: str) -> bool:
    return not _FLAG.match(name) and rx.fullmatch(name) is not None


def _first_line(text: Any) -> str | None:
    for line in str(text).splitlines():
        if line.strip():
            return line.strip()
    return None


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
    for key in ("format", "const", "enum", "pattern", "minimum", "maximum", "default"):
        if key in node:
            out[key] = node[key]
    for key, name in (("maxLength", "max_length"), ("minLength", "min_length")):
        if key in node:
            out[name] = node[key]
    for key in ("readOnly", "writeOnly", "deprecated"):
        if node.get(key) is True:
            out[key] = True
    if node.get("description") is not None and _first_line(node["description"]):
        out["description"] = _first_line(node["description"])
    ext = {k: v for k, v in node.items() if isinstance(k, str) and k.startswith("x-")}
    if ext:
        out["x"] = ext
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


def iter_props(d: dict[str, Any]):  # noqa: ANN201 — генератор пар (имя, дескриптор) по всем уровням вложенности
    for name, sub in d.get("properties", {}).items():
        yield name, sub
        yield from iter_props(sub)
    for key in ("items", "additionalProperties"):
        if isinstance(d.get(key), dict):
            yield from iter_props(d[key])
    for comp in COMPOSITIONS:
        for m in d.get(comp, []):
            yield from iter_props(m)


def iter_nodes(d: dict[str, Any]):  # noqa: ANN201 — сам дескриптор и все вложенные (для enum)
    yield d
    for _, sub in iter_props(d):
        yield sub
    if isinstance(d.get("items"), dict):
        yield from iter_nodes(d["items"])


def form_of(d: dict[str, Any]) -> str:
    """Короткая форма поля: ссылка, объект с именами свойств, массив, тип/формат."""
    if "ref" in d:
        return f"ref:{d['ref']}"
    t = d.get("type")
    if t == "array":
        return f"array<{form_of(d['items'])}>" if isinstance(d.get("items"), dict) else "array"
    if t == "object" or "properties" in d:
        return "object{" + ",".join(sorted(d.get("properties", {}))) + "}"
    for comp in COMPOSITIONS:
        if comp in d:
            return comp
    if t is None:
        return "untyped"
    t = "|".join(t) if isinstance(t, list) else t
    return f"{t}/{d['format']}" if "format" in d else str(t)


# --- OpenAPI -------------------------------------------------------------------------------------------------------


def _resolve(doc: dict[str, Any], ref: str) -> Any:
    node: Any = doc
    for part in ref.removeprefix("#/").split("/"):
        node = node.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
    return node


def schema_refs(doc: dict[str, Any], node: Any, seen: set[str] | None = None) -> set[str]:
    """Имена components.schemas, достижимые из узла напрямую (через parameters/responses/requestBodies — насквозь)."""
    seen = set() if seen is None else seen
    found: set[str] = set()
    if isinstance(node, list):
        for x in node:
            found |= schema_refs(doc, x, seen)
    elif isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.rsplit("/", 1)[-1])
        elif isinstance(ref, str) and ref.startswith("#/") and ref not in seen:
            seen.add(ref)
            found |= schema_refs(doc, _resolve(doc, ref), seen)
        for k, v in node.items():
            if k != "$ref":
                found |= schema_refs(doc, v, seen)
    return found


def collect_operations(doc: dict[str, Any]) -> list[dict[str, Any]]:
    ops = []
    for path, item in sorted((doc.get("paths") or {}).items()):
        shared = item.get("parameters", []) if isinstance(item, dict) else []
        for method in HTTP_METHODS:
            op = item.get(method) if isinstance(item, dict) else None
            if not isinstance(op, dict):
                continue
            params = [p for p in [*shared, *op.get("parameters", [])]]
            resolved = [_resolve(doc, p["$ref"]) if "$ref" in p else p for p in params]
            responses = {}
            for code, resp in (op.get("responses") or {}).items():
                resp = _resolve(doc, resp["$ref"]) if isinstance(resp, dict) and "$ref" in resp else resp
                responses[str(code)] = sorted(schema_refs(doc, resp)) if isinstance(resp, dict) else []
            ops.append(
                {
                    "id": op.get("operationId") or f"{method.upper()} {path}",
                    "has_id": bool(op.get("operationId")),
                    "request": schema_refs(doc, [op.get("requestBody"), params]),
                    "response": schema_refs(doc, list((op.get("responses") or {}).values())),
                    "query": sorted(p["name"] for p in resolved if isinstance(p, dict) and p.get("in") == "query"),
                    "responses": responses,
                }
            )
    return ops


def used_by(doc: dict[str, Any], schemas: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    direct = {n: schema_refs(doc, s) - {n} for n, s in schemas.items()}
    closure: dict[str, set[str]] = {}

    def reach(name: str) -> set[str]:
        if name in closure:
            return closure[name]
        out, todo = {name}, [name]
        while todo:
            for nxt in direct.get(todo.pop(), ()):
                if nxt not in out:
                    out.add(nxt)
                    todo.append(nxt)
        closure[name] = out
        return out

    result: dict[str, dict[str, set[str]]] = {n: {"request": set(), "response": set()} for n in schemas}
    for op in ops:
        for side in ("request", "response"):
            hit: set[str] = set()
            for name in op[side]:
                hit |= reach(name)
            for name in hit & set(schemas):
                result[name][side].add(op["id"])
    return {n: {k: sorted(v) for k, v in sides.items()} for n, sides in result.items()}


def collect_extensions(node: Any, path: str = "") -> dict[str, dict[str, Any]]:
    """Все x-* расширения документа: путь узла -> {имя: значение} (в значения не заходим)."""
    found: dict[str, dict[str, Any]] = {}
    if isinstance(node, dict):
        own = {k: v for k, v in node.items() if isinstance(k, str) and k.startswith("x-")}
        if own:
            found[path or "/"] = own
        for k, v in node.items():
            if not (isinstance(k, str) and k.startswith("x-")):
                found |= collect_extensions(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            found |= collect_extensions(v, f"{path}/{i}")
    return found


def extract_openapi() -> dict[str, dict[str, Any]]:
    result = {}
    for path in sorted(OPENAPI.glob("*.yaml")):
        doc = yaml.load(path.read_text(encoding="utf-8"), Loader=LOADER)
        schemas = (doc.get("components") or {}).get("schemas") or {}
        ops = collect_operations(doc)
        usage = used_by(doc, schemas, ops)
        result[path.stem] = {
            "openapi": str(doc["openapi"]),
            "source": f"openapi/{path.name}",
            "operations": {"total": len(ops), "with_operation_id": sum(o["has_id"] for o in ops)},
            "extensions": dict(sorted(collect_extensions(doc).items())),
            "schemas": {name: {**describe(s), "used_by": usage[name]} for name, s in schemas.items()},
            "_ops": ops,  # для summary; в файл не пишется
        }
    return result


# --- события -------------------------------------------------------------------------------------------------------


def _subscribers(type_name: str, publisher: str) -> list[str]:
    subs = yaml.load((BUS / "subscriptions.yaml").read_text(encoding="utf-8"), Loader=LOADER)["subscribers"]
    return sorted(
        s["name"]
        for s in subs
        if s["name"] != publisher and any(fnmatch.fnmatchcase(type_name, mask) for mask in s["types"])
    )


def extract_events() -> dict[str, Any]:
    envelope = load_json(ENVELOPE)
    defs: dict[str, Any] = {}
    for p in sorted(EVENTS.glob("*/_defs.v*.json")):
        doc = load_json(p)
        defs[f"{p.parent.name}/{p.stem}"] = {n: describe(s) for n, s in doc.get("$defs", {}).items()}
    events = {}
    for t in event_types():
        publisher = t.source.removeprefix("rt://")
        events[t.name] = {
            "domain": t.domain,
            "entity": t.entity,
            "action": t.action,
            "version": t.version,
            "source": t.source,
            "publisher": publisher,
            "subscribers": _subscribers(t.name, publisher),
            "data": describe(load_json(t.path)),
        }
    return {
        "envelope": {"source": ENVELOPE.relative_to(CONTRACTS).as_posix(), **describe(envelope)},
        "defs": defs,
        "events": events,
    }


# --- сводка --------------------------------------------------------------------------------------------------------


def concept_key(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _enum_family(value: Any) -> str:
    v = str(value)
    if re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*", v):
        return "lower"
    if re.fullmatch(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)*", v):
        return "UPPER"
    if re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", v):
        return "kebab"
    if re.fullmatch(r"[a-z]+([A-Z][a-z0-9]*)+", v):
        return "camel"
    if re.fullmatch(r"([A-Z][a-z0-9]*)+", v):
        return "Pascal"
    return "other"


def _tally(counter: Counter[str]) -> dict[str, int]:
    return dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])))


def summarize(openapi: dict[str, Any], events: dict[str, Any]) -> dict[str, Any]:
    named: list[tuple[str, str, dict[str, Any]]] = []  # (источник, имя, дескриптор)
    for stem, doc in openapi.items():
        named += [(stem, n, d) for n, d in doc["schemas"].items()]
    for dom, defs in events["defs"].items():
        named += [(f"events/{dom}", n, d) for n, d in defs.items()]
    roots: list[tuple[str, dict[str, Any]]] = [(src, d) for src, _, d in named]
    roots += [("events", e["data"]) for e in events["events"].values()]
    roots.append(("events", events["envelope"]))

    all_props = [(src, n, p) for src, root in roots for n, p in iter_props(root)]

    concepts = {}
    for key, rx in _CONCEPTS.items():
        names = Counter(n for _, n, _ in all_props if _matches(rx, n))
        concepts[key] = {
            "pattern": CONCEPT_PATTERNS[key],
            "distinct_names": len(names),
            "occurrences": sum(names.values()),
            "names": _tally(names),
        }

    def forms(rx: re.Pattern[str], money: bool = False) -> dict[str, int]:
        hit = (p for _, n, p in all_props if _matches(rx, n) and not (money and _NOT_MONEY.fullmatch(n)))
        return _tally(Counter(form_of(p) for p in hit))

    money_objects = Counter()
    for _, _n, d in named:
        props = set(d.get("properties", {}))
        is_small = 0 < len(props) <= 8  # денежный объект мал; большие схемы с суммой и валютой среди прочего — не он
        if (
            is_small
            and any(_MONEY_NAME.fullmatch(x) for x in props)
            and any(_matches(_CONCEPTS["currency"], x) for x in props)
        ):
            money_objects[",".join(sorted(props))] += 1
    error_shapes = Counter(
        ",".join(sorted(d.get("properties", {}))) or "(без свойств)"
        for _, n, d in named
        if any(w in concept_key(n) for w in _ERROR_WORDS)
    )
    error_refs, page_params, page_shapes = Counter(), Counter(), Counter()
    for doc in openapi.values():
        for op in doc["_ops"]:
            for code, refs in op["responses"].items():
                if code[:1] in "45" or code == "default":
                    error_refs[",".join(refs) or "(без схемы)"] += 1
            combo = sorted(set(op["query"]) & _PAGE_PARAMS)
            if combo:
                page_params["+".join(combo)] += 1
    for _, _n, d in named:
        keys = sorted(set(d.get("properties", {})) & _PAGE_KEYS)
        if len(keys) >= 2 and ({"results", "items", "data"} & set(keys)):
            page_shapes["+".join(keys)] += 1

    enum_values, enum_families, enum_by_source = Counter(), Counter(), {}
    not_lower: dict[str, set[str]] = {}
    for src, root in roots:
        for node in iter_nodes(root):
            vals = [v for v in node.get("enum", []) if isinstance(v, str)]
            if not vals:
                continue
            fams = {_enum_family(v) for v in vals}
            fam = fams.pop() if len(fams) == 1 else "mixed"
            enum_values.update(_enum_family(v) for v in vals)
            for v in vals:
                if _enum_family(v) != "lower":
                    not_lower.setdefault(_enum_family(v), set()).add(v)
            enum_families[fam] += 1
            enum_by_source.setdefault(src.split("/")[0] if src.startswith("events") else src, Counter())[fam] += 1

    per_contract = {}
    for stem, doc in openapi.items():
        per_contract[stem] = {
            "openapi": doc["openapi"],
            "operations": doc["operations"]["total"],
            "operations_with_operation_id": doc["operations"]["with_operation_id"],
            "schemas": len(doc["schemas"]),
            "extensions": sum(len(e) for e in doc["extensions"].values()),
            "properties_top_level": sum(len(d.get("properties", {})) for d in doc["schemas"].values()),
            "properties_all_nested": sum(sum(1 for _ in iter_props(d)) for d in doc["schemas"].values()),
        }
    props_events = sum(sum(1 for _ in iter_props(e["data"])) for e in events["events"].values())
    return {
        "counts": {
            "openapi_files": len(openapi),
            "operations": sum(c["operations"] for c in per_contract.values()),
            "operations_with_operation_id": sum(c["operations_with_operation_id"] for c in per_contract.values()),
            "openapi_schemas": sum(c["schemas"] for c in per_contract.values()),
            "openapi_extensions": sum(c["extensions"] for c in per_contract.values()),
            "event_defs": sum(len(d) for d in events["defs"].values()),
            "event_types": len(events["events"]),
            "envelope_properties": len(events["envelope"].get("properties", {})),
            "properties_all_nested": len(all_props),
            "properties_all_nested_events": props_events,
            "properties_with_max_length": sum(1 for _, _, p in all_props if "max_length" in p),
            "properties_with_pattern": sum(1 for _, _, p in all_props if "pattern" in p),
            "properties_with_description": sum(1 for _, _, p in all_props if "description" in p),
            "properties_with_extension": sum(1 for _, _, p in all_props if "x" in p),
            "events_without_subscribers": sum(1 for e in events["events"].values() if not e["subscribers"]),
        },
        "openapi_versions": {stem: c["openapi"] for stem, c in per_contract.items()},
        "per_contract": per_contract,
        "concepts": concepts,
        "forms": {
            "money": {
                "property_forms": forms(_MONEY_NAME, money=True),
                "schemas_with_amount_and_currency": _tally(money_objects),
            },
            "person_ref": {"property_forms": forms(_CONCEPTS["person_ref"])},
            "product_ref": {"property_forms": forms(_CONCEPTS["product_ref"])},
            "error": {"schema_shapes": _tally(error_shapes), "error_response_schemas": _tally(error_refs)},
            "pagination": {"query_parameter_combinations": _tally(page_params), "response_shapes": _tally(page_shapes)},
        },
        "enum_case": {
            "enums_by_family": _tally(enum_families),
            "values_by_family": _tally(enum_values),
            "enums_by_family_per_source": {k: _tally(v) for k, v in sorted(enum_by_source.items())},
            "values_not_lower_case": {k: sorted(v) for k, v in sorted(not_lower.items())},
        },
    }


def committed_summary(full: dict[str, Any]) -> dict[str, Any]:
    """Часть сводки, которая хранится в git: только множества (имена, формы), без чисел и порядка по частоте."""
    return {
        "openapi_versions": full["openapi_versions"],
        "concepts": {k: {"pattern": c["pattern"], "names": sorted(c["names"])} for k, c in full["concepts"].items()},
        "forms": {name: {k: sorted(v) for k, v in section.items()} for name, section in full["forms"].items()},
        "enum_case": {"values_not_lower_case": full["enum_case"]["values_not_lower_case"]},
    }


def summary() -> dict[str, Any]:
    """Полная сводка со счётчиками, посчитанная из контрактов (в git лежит только committed_summary)."""
    return summarize(extract_openapi(), extract_events())


# --- запись --------------------------------------------------------------------------------------------------------


def j(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def emit_list(key: str, items: list[str], indent: int) -> list[str]:
    """Список по элементу в строке: два PR, добавившие разные операции одной схеме, сливаются без конфликта."""
    pad = " " * indent
    if not items:
        return [f"{pad}{key}: []"]
    return [f"{pad}{key}:", *(f"{pad}- {j(item)}" for item in items)]


def emit_schema(
    name: str,
    d: dict[str, Any],
    indent: int,
    extra: dict[str, Any] | None = None,
    used_by: dict[str, list[str]] | None = None,
) -> list[str]:
    pad = " " * indent
    props = d.get("properties", {})
    meta = {k: v for k, v in d.items() if k != "properties"}
    extra = extra or {}
    if not props and not meta and not extra and not used_by:
        return [f"{pad}{j(name)}: {{}}"]
    lines = [f"{pad}{j(name)}:"]
    lines += [f"{pad}  {k}: {j(v)}" for k, v in sorted(extra.items())]
    if used_by:
        lines.append(f"{pad}  used_by:")
        for side in ("request", "response"):
            lines += emit_list(side, used_by[side], indent + 4)
    if meta:
        lines.append(f"{pad}  meta: {j(meta)}")
    if props:
        lines.append(f"{pad}  properties:")
        lines += [f"{pad}    {j(p)}: {j(pd)}" for p, pd in props.items()]
    return lines


HEADER = (
    "# As-is реестр интерфейсов (MODEL-ASIS-2): выгружается из контрактов, руками не правится.\n"
    "# Обновить: make data-model-as-is-interfaces. Формат — packages/contracts/data-model/README.interfaces.md\n"
)


def render_openapi(doc: dict[str, Any]) -> str:
    out = [HEADER.rstrip("\n"), f"openapi: {j(doc['openapi'])}", f"source: {j(doc['source'])}"]
    out.append("extensions:" if doc["extensions"] else "extensions: {}")
    out += [f"  {j(at)}: {j(ext)}" for at, ext in doc["extensions"].items()]
    out.append("schemas:")
    for name, d in doc["schemas"].items():
        schema = {k: v for k, v in d.items() if k != "used_by"}
        out += emit_schema(name, schema, 2, used_by=d["used_by"])
    return "\n".join(out) + "\n"


def render_events(ev: dict[str, Any]) -> str:
    out = [HEADER.rstrip("\n"), "envelope:"]
    env = {k: v for k, v in ev["envelope"].items() if k not in ("properties", "source")}
    out.append(f"  source: {j(ev['envelope']['source'])}")
    out += [f"  meta: {j(env)}"] if env else []
    out.append("  properties:")
    out += [f"    {j(p)}: {j(pd)}" for p, pd in ev["envelope"].get("properties", {}).items()]
    out.append("defs:")
    for dom, defs in ev["defs"].items():
        out.append(f"  {j(dom)}:")
        for name, d in defs.items():
            out += emit_schema(name, d, 4)
    out.append("events:")
    for name, e in ev["events"].items():
        extra = {k: v for k, v in e.items() if k != "data"}
        out += emit_schema(name, e["data"], 2, extra)
    return "\n".join(out) + "\n"


def dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, default=str) + "\n"


def render_all() -> tuple[dict[str, str], dict[str, Any]]:
    """(имя файла относительно data-model/as-is → содержимое, полная сводка со счётчиками)."""
    openapi = extract_openapi()
    events = extract_events()
    files = {f"interfaces.{stem}.yaml": render_openapi(doc) for stem, doc in openapi.items()}
    files["events.yaml"] = render_events(events)
    full = summarize(openapi, events)
    files["interfaces.summary.json"] = dump(committed_summary(full))
    return files, full


def build() -> dict[str, str]:
    return render_all()[0]


def own_files() -> set[str]:
    """Файлы каталога, которые создаёт этот инструмент (чужие — реестр таблиц и др. — не трогаем и не сверяем)."""
    return {p.name for pattern in OWN_GLOBS for p in OUT.glob(pattern)}


def main(argv: list[str]) -> int:
    if "--report" in argv:
        print(dump(summary()), end="")
        return 0
    files, full = render_all()
    if "--check" in argv:
        stale = [n for n, c in files.items() if not (OUT / n).is_file() or (OUT / n).read_text(encoding="utf-8") != c]
        stale += sorted(own_files() - set(files))
        if stale:
            print(f"{STALE_HINT}: {stale}", file=sys.stderr)
            return 1
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for name in own_files() - set(files):
        (OUT / name).unlink()
    for name, content in files.items():
        (OUT / name).write_text(content, encoding="utf-8")
    print(json.dumps(full["counts"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
