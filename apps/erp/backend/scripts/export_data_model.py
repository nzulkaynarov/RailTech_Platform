"""As-is data model register of ERP (MODEL-ASIS-1): every Django model table, read from the code, YAML on stdout.

Run inside the backend image (see `make -C apps/erp data-model`): the Django registry is the single source, nothing is typed
by hand. Covers project apps and third-party apps (lookup tables, through tables, pghistory event tables) and records
`on_delete`, choice codes, unique constraints with conditions, pghistory tracking and the provenance classification.
Output is deterministic: the same code gives the same bytes.
"""

import functools
import importlib
import json
import os
import sys
from pathlib import Path

import django

# In the image the contracts are mounted at /packages/contracts; on the host they sit next to apps/.
_HERE = Path(__file__).resolve()
sys.path.insert(0, str(_HERE.parents[1]))  # backend root (settings package `core`)
for _root in (
    "/packages/contracts",
    *(str(p / "packages/contracts") for p in _HERE.parents),
):
    if Path(_root, "scripts/data_model_common.py").exists():
        sys.path.insert(0, f"{_root}/scripts")
        break

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
django.setup()

# Imports that need `django.setup()` or the contracts path: by name, so that flake8 (E402) and ruff agree.
_common = importlib.import_module("data_model_common")
first_doc_line, normalise_native, render = (
    _common.first_doc_line,
    _common.normalise_native,
    _common.render,
)
apps = importlib.import_module("django.apps").apps
settings = importlib.import_module("django.conf").settings
connection = importlib.import_module("django.db").connection
models = importlib.import_module("django.db").models
ProvenanceMixin = importlib.import_module("core.models").ProvenanceMixin
_provenance = importlib.import_module("core.provenance_models")
NOT_YET_COVERED, SERVICE_MODELS = (
    _provenance.NOT_YET_COVERED,
    _provenance.SERVICE_MODELS,
)

BASE = Path(settings.BASE_DIR).resolve()


def default_of(field):
    if not field.has_default():
        return None
    value = field.default
    if isinstance(value, functools.partial):
        value = value.func
    if callable(value):
        return f"callable:{getattr(value, '__module__', '?')}.{getattr(value, '__qualname__', repr(value))}"
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        value = value.value
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)


def db_default_of(field):
    value = getattr(field, "db_default", models.NOT_PROVIDED)
    if value is models.NOT_PROVIDED:
        return None
    return str(value) if not isinstance(value, (str, int, float, bool)) else value


def choice_codes(field):
    if not field.choices:
        return []
    codes = []
    for key, label in field.flatchoices:
        codes.append(key if isinstance(key, (int, float, bool)) or key is None else str(key))
    return codes


def column_of(field):
    native = field.db_type(connection)
    if native is None:
        return None
    ctype = normalise_native(native)
    choices = choice_codes(field)
    if isinstance(field, models.FileField):
        ctype = "file"
    elif choices:
        ctype = "enum"
    col = {
        "name": field.column,
        "type": ctype,
        "native": native,
        "null": field.null,
        "pk": field.primary_key,
        "default": default_of(field),
        "db_default": db_default_of(field),
        "choices": choices,
    }
    if field.is_relation and field.remote_field is not None and field.concrete:
        target = field.target_field
        col["fk"] = {
            "table": field.related_model._meta.db_table,
            "column": target.column,
            "on_delete": field.remote_field.on_delete.__name__,
            **({} if field.db_constraint else {"db_constraint": False}),
        }
    return col


def cols_of(model, names):
    out = []
    for name in names:
        desc = name.startswith("-")
        field = model._meta.get_field(name.lstrip("-"))
        out.append(("-" if desc else "") + field.column)
    return out


def constraints_of(model):
    meta = model._meta
    found = []
    for field in meta.concrete_fields:
        if field.unique and not field.primary_key and field.column:
            found.append(
                {
                    "kind": "unique",
                    "name": None,
                    "columns": [field.column],
                    "condition": None,
                }
            )
    for group in meta.unique_together:
        found.append(
            {
                "kind": "unique",
                "name": None,
                "columns": cols_of(model, group),
                "condition": None,
            }
        )
    for con in meta.constraints:
        if isinstance(con, models.UniqueConstraint):
            item = {
                "kind": "unique",
                "name": con.name,
                "columns": cols_of(model, con.fields),
                "condition": str(con.condition) if con.condition is not None else None,
                "expressions": [str(e) for e in con.expressions],
                "include": cols_of(model, con.include),
                "deferrable": str(con.deferrable) if con.deferrable else None,
            }
            if con.nulls_distinct is not None:
                item["nulls_distinct"] = con.nulls_distinct
            found.append(item)
        elif isinstance(con, models.CheckConstraint):
            cond = getattr(con, "condition", None) or getattr(con, "check", None)
            found.append(
                {
                    "kind": "check",
                    "name": con.name,
                    "columns": [],
                    "condition": str(cond),
                }
            )
        else:
            found.append(
                {
                    "kind": type(con).__name__.lower(),
                    "name": con.name,
                    "columns": [],
                    "condition": None,
                }
            )
    return sorted(
        found,
        key=lambda c: (c["kind"], c["name"] or "", c["columns"], c["condition"] or ""),
    )


def indexes_of(model):
    out = []
    for idx in model._meta.indexes:
        out.append(
            {
                "name": idx.name,
                "columns": cols_of(model, idx.fields),
                "expressions": [str(e) for e in idx.expressions],
                "method": idx.suffix if idx.suffix != "idx" else None,
                "condition": str(idx.condition) if idx.condition is not None else None,
                "include": cols_of(model, idx.include),
            }
        )
    return sorted(out, key=lambda i: i["name"] or "")


def doc_of(model):
    """First docstring line of the model class itself; Django's auto-generated `Model(field, ...)` text does not count."""
    doc = first_doc_line(model.__dict__.get("__doc__"))
    return None if doc is None or doc.startswith(f"{model.__name__}(") else doc


def main() -> None:
    all_models = [m for m in apps.get_models(include_auto_created=True) if not m._meta.proxy]
    through = {
        f.remote_field.through
        for m in all_models
        for f in m._meta.local_many_to_many
        if f.remote_field.through is not None
    }
    event_tables = {}
    for m in all_models:
        if hasattr(m, "pgh_obj"):
            event_tables.setdefault(m._meta.get_field("pgh_obj").related_model, []).append(m._meta.db_table)
    tables = []
    for m in all_models:
        meta = m._meta
        label = meta.label
        project = Path(apps.get_app_config(meta.app_label).path).resolve().is_relative_to(BASE)
        is_event = hasattr(m, "pgh_obj")
        if not meta.managed:
            kind = "view"  # unmanaged: a database view or an external table, not created by migrations
        elif is_event:
            kind = "history"
        elif m in through or meta.auto_created:
            kind = "through"
        else:
            kind = "table"
        extra = {"model": label}
        if is_event:
            extra["history_of"] = m._meta.get_field("pgh_obj").related_model._meta.db_table
        elif m in event_tables:
            extra["history"] = sorted(event_tables[m])
        if project and kind == "table":
            if issubclass(m, ProvenanceMixin):
                extra["provenance"] = "covered"
            elif label in NOT_YET_COVERED:
                extra["provenance"] = "not_yet_covered"
            elif label in SERVICE_MODELS:
                extra["provenance"] = "service"
            else:
                extra["provenance"] = "unclassified"
        columns = [c for c in (column_of(f) for f in meta.concrete_fields if f.column) if c]
        tables.append(
            {
                "name": meta.db_table,
                "kind": kind,
                "origin": "project" if project else "third_party",
                "extra": extra,
                "doc": doc_of(m),
                "columns": columns,
                "constraints": constraints_of(m),
                "indexes": indexes_of(m),
            }
        )
    names = [t["name"] for t in tables]
    assert len(names) == len(set(names)), "duplicate table names"
    sys.stdout.write(render("erp", "apps/erp/backend (Django model registry)", tables))


if __name__ == "__main__":
    main()
