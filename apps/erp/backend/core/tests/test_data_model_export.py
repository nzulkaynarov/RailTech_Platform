"""ERP side of the as-is data model register (MODEL-ASIS-1): `column_of`, `constraints_of`, `indexes_of`, `doc_of` on a small model."""

import importlib.util
from pathlib import Path

import pytest
from django.db import models
from django.test.utils import isolate_apps

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/export_data_model.py"


@pytest.fixture(scope="module")
def export():
    spec = importlib.util.spec_from_file_location("export_data_model_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # `main()` runs only under __main__
    return module


@isolate_apps("core")
def test_extractor_reads_columns_constraints_indexes_and_doc(export):
    class Owner(models.Model):
        """Owner of things."""

        class Meta:
            app_label = "core"
            db_table = "fx_owners"

    class Thing(models.Model):
        code = models.CharField(max_length=20)
        amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
        state = models.CharField(max_length=10, choices=[("open", "Open"), ("done", "Done")])
        owner = models.ForeignKey(Owner, on_delete=models.PROTECT)
        note = models.TextField(null=True)

        class Meta:
            app_label = "core"
            db_table = "fx_things"
            constraints = [  # noqa: RUF012
                models.UniqueConstraint(
                    fields=["code"],
                    condition=models.Q(amount__gt=0),
                    name="uq_fx_open_code",
                ),
                models.CheckConstraint(condition=models.Q(amount__gte=0), name="ck_fx_amount"),
            ]
            indexes = [  # noqa: RUF012
                models.Index(
                    fields=["state"],
                    name="ix_fx_state",
                    condition=models.Q(amount__gt=0),
                )
            ]

    cols = {f.column: export.column_of(f) for f in Thing._meta.concrete_fields}
    assert cols["id"]["pk"] is True
    assert (cols["code"]["type"], cols["code"]["native"], cols["code"]["null"]) == (
        "string(20)",
        "varchar(20)",
        False,
    )
    assert cols["amount"]["type"] == "decimal(12,2)" and cols["amount"]["default"] == 0
    assert (cols["state"]["type"], cols["state"]["choices"]) == (
        "enum",
        ["open", "done"],
    )
    assert cols["owner_id"]["fk"] == {
        "table": "fx_owners",
        "column": "id",
        "on_delete": "PROTECT",
    }
    assert cols["note"]["null"] is True

    constraints = export.constraints_of(Thing)
    assert {(c["kind"], c["name"]) for c in constraints} == {
        ("unique", "uq_fx_open_code"),
        ("check", "ck_fx_amount"),
    }
    assert next(c for c in constraints if c["kind"] == "unique")["condition"]
    index = export.indexes_of(Thing)[0]
    assert (index["name"], index["columns"]) == ("ix_fx_state", ["state"]) and index["condition"]

    assert export.doc_of(Owner) == "Owner of things."
    assert export.doc_of(Thing) is None  # Django's generated «Thing(id, code, ...)» is not documentation
