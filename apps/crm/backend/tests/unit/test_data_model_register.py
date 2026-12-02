"""As-is data model register of CRM (MODEL-ASIS-1): the extractor on a small model, the drift check.

The SQLAlchemy extractor is shared with EDS (`packages/contracts/scripts/data_model_sqlalchemy.py`).
The CRM job `crm-unit` runs this file: a model change without a regenerated register fails it.
"""

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ROOT = Path(__file__).resolve().parents[5]
SCRIPTS = ROOT / "packages/contracts/scripts"
sys.path.insert(0, str(SCRIPTS))

from data_model_common import STALE_HINT, render, write_or_check  # type: ignore[import-not-found]  # noqa: E402
from data_model_sqlalchemy import tables_from_metadata  # type: ignore[import-not-found]  # noqa: E402


class _Base(DeclarativeBase):
    pass


class Owner(_Base):
    """Owner of things.

    Second line is not part of the register.
    """

    __tablename__ = "fx_owners"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(sa.String(120))
    # A record typed as text (no `manager_id` next to it) — counted by the register.
    manager_name: Mapped[str | None] = mapped_column(sa.String(120))
    # A label of a referenced record (`signer_id` is its pair) — not counted.
    signer_id: Mapped[int | None] = mapped_column()
    signer_name: Mapped[str | None] = mapped_column(sa.String(120))
    is_active: Mapped[bool] = mapped_column(server_default=sa.true())


class Thing(_Base):
    __tablename__ = "fx_things"
    __table_args__ = (
        sa.UniqueConstraint("code", name="uq_fx_things_code"),
        sa.CheckConstraint("amount >= 0", name="ck_fx_things_amount"),
        sa.Index("ix_fx_things_open", "code", postgresql_where=sa.text("amount > 0")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(sa.String(20))
    amount: Mapped[float] = mapped_column(sa.Numeric(12, 2), default=0)
    owner_id: Mapped[int] = mapped_column(sa.ForeignKey("fx_owners.id", ondelete="CASCADE"))
    note: Mapped[str | None] = mapped_column(sa.Text)


class ThingEvent(_Base):
    __tablename__ = "fx_thing_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    thing_id: Mapped[int] = mapped_column(sa.ForeignKey("fx_things.id"))


def _tables() -> dict[str, dict[str, Any]]:
    return {t["name"]: t for t in tables_from_metadata(_Base.metadata, _Base.registry)}


def test_extractor_reads_columns_constraints_indexes_and_foreign_keys() -> None:
    things = _tables()["fx_things"]
    cols = {c["name"]: c for c in things["columns"]}
    assert cols["id"]["pk"] is True
    assert (cols["code"]["type"], cols["code"]["native"], cols["code"]["null"]) == (
        "string(20)",
        "VARCHAR(20)",
        False,
    )
    assert cols["amount"]["type"] == "decimal(12,2)"
    assert cols["note"]["type"] == "text"
    assert cols["note"]["null"] is True
    assert cols["owner_id"]["fk"] == {"table": "fx_owners", "column": "id", "on_delete": "CASCADE"}
    assert {(c["kind"], c["name"]) for c in things["constraints"]} == {
        ("unique", "uq_fx_things_code"),
        ("check", "ck_fx_things_amount"),
    }
    assert things["indexes"][0]["condition"] == "amount > 0"


def test_extractor_gives_doc_soft_delete_and_history() -> None:
    tables = _tables()
    assert tables["fx_owners"]["doc"] == "Owner of things."
    assert tables["fx_thing_events"]["kind"] == "history"
    assert tables["fx_thing_events"]["extra"]["history_of"] == "fx_things"
    assert tables["fx_things"]["extra"]["history"] == ["fx_thing_events"]
    text = render("x", "s", list(tables.values()))
    assert 'soft_delete: ["is_active"]' in text
    assert '"text_record_columns": 1' in text  # fx_owners.manager_name; signer_name has its pair


def test_check_fails_on_a_register_that_is_behind_the_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "x.tables.yaml"
    text = render("x", "s", list(_tables().values()))
    assert write_or_check(text, target, check=False, label="x") == 0
    assert write_or_check(text, target, check=True, label="x") == 0
    ahead_tables = tables_from_metadata(
        _Base.metadata, _Base.registry
    )  # the code moved on: one more column
    next(t for t in ahead_tables if t["name"] == "fx_things")["columns"].append(
        {"name": "added_later", "type": "int", "native": "INTEGER", "null": True}
    )
    ahead = render("x", "s", ahead_tables)
    assert write_or_check(ahead, target, check=True, label="x") == 1
    assert STALE_HINT in capsys.readouterr().err


def test_committed_register_matches_the_models() -> None:
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(ROOT / "apps/crm/scripts/export_data_model.py"), "--check"],
        cwd=ROOT / "apps/crm/backend",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
