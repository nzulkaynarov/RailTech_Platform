"""SQLAlchemy 2.0 side of the as-is data model register (MODEL-ASIS-1), shared by CRM and EDS.

`tables_from_metadata` reads declarative metadata (columns, native PostgreSQL types, nullability, defaults, unique and
check constraints, indexes with their `postgresql_where`, foreign keys with `ondelete`) and returns the table dicts that
`data_model_common.render` writes. Needs sqlalchemy, so it runs in the app's own environment.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from data_model_common import first_doc_line, mark_history, normalise_native
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CheckConstraint, UniqueConstraint

_DIALECT = postgresql.dialect()


def _native(column_type: sa.types.TypeEngine) -> str:
    try:
        return column_type.compile(dialect=_DIALECT)
    except Exception:  # custom type without a PostgreSQL rendering: keep the class name, vocabulary says "other"
        return type(column_type).__name__


def _text(value: Any) -> str:
    return str(getattr(value, "text", value))


def _python_default(column: sa.Column) -> Any:
    default = column.default
    if default is None:
        return None
    if default.is_scalar:
        value = default.arg
        return value if isinstance(value, (str, int, float, bool)) else repr(value)
    fn = getattr(default.arg, "__wrapped__", default.arg)
    return f"callable:{getattr(fn, '__module__', '?')}.{getattr(fn, '__qualname__', type(fn).__name__)}"


def _server_default(column: sa.Column) -> str | None:
    default = column.server_default
    if default is None:
        return None
    if isinstance(default, sa.Identity):
        return "identity"
    if isinstance(default, sa.Computed):
        return f"computed: {_text(default.sqltext)}"
    return _text(getattr(default, "arg", default))


def _column(column: sa.Column) -> dict[str, Any]:
    native = _native(column.type)
    ctype = normalise_native(native)
    choices: list[Any] = []
    if isinstance(column.type, sa.Enum):
        ctype, choices = "enum", list(column.type.enums)
    item: dict[str, Any] = {
        "name": column.name,
        "type": ctype,
        "native": native,
        "null": bool(column.nullable),
        "pk": column.primary_key,
        "default": _python_default(column),
        "db_default": _server_default(column),
        "choices": choices,
    }
    if column.foreign_keys:
        fk = sorted(column.foreign_keys, key=lambda f: f.target_fullname)[0]
        item["fk"] = {
            "table": fk.column.table.name,
            "column": fk.column.name,
            "on_delete": (fk.ondelete or "NO ACTION").upper(),
        }
    return item


def _constraints(table: sa.Table) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for con in table.constraints:
        name = con.name if isinstance(con.name, str) else None
        if isinstance(con, UniqueConstraint):
            where = con.dialect_options["postgresql"].get("where") if "postgresql" in con.dialect_options else None
            found.append({"kind": "unique", "name": name, "columns": [c.name for c in con.columns],
                          "condition": _text(where) if where is not None else None})  # fmt: skip
        elif isinstance(con, CheckConstraint):
            found.append({"kind": "check", "name": name, "columns": [], "condition": _text(con.sqltext)})
    return sorted(found, key=lambda c: (c["kind"], c["name"] or "", c["columns"], c["condition"] or ""))


def _indexes(table: sa.Table) -> list[dict[str, Any]]:
    out = []
    for idx in table.indexes:
        opts = idx.dialect_options["postgresql"]
        where = opts.get("where")
        out.append(
            {
                "name": idx.name,
                "columns": [str(e.name) if isinstance(e, sa.Column) else str(e) for e in idx.expressions],
                "unique": bool(idx.unique) or None,
                "method": opts.get("using") or None,
                "condition": _text(where) if where is not None else None,
            }
        )
    return sorted(out, key=lambda i: i["name"] or "")


def tables_from_metadata(metadata: sa.MetaData, registry: Any, bus_prefix: str = "rt_bus_") -> list[dict[str, Any]]:
    models = {m.local_table.name: m.class_ for m in registry.mappers if hasattr(m.local_table, "name")}
    tables = []
    for table in metadata.sorted_tables:
        cls = models.get(table.name)
        tables.append(
            {
                "name": table.name,
                "kind": "table",
                "origin": "rt_bus" if table.name.startswith(bus_prefix) else "project",
                "extra": {"model": f"{cls.__module__}.{cls.__qualname__}" if cls else None},
                "doc": first_doc_line(cls.__dict__.get("__doc__")) if cls else None,
                "columns": [_column(c) for c in table.columns],
                "constraints": _constraints(table),
                "indexes": _indexes(table),
            }
        )
    mark_history(tables)
    return tables
