"""Миграция documents/0010 на данных (SET-01, DM-NUMBERING-1): схемы нумерации ERP не теряются ни вверх, ни вниз;
`registry_settings` появляется пустым, а при откате заданные значения реестра уходят вместе с колонкой."""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db

BEFORE = [("documents", "0009_osn1_base_role")]
AFTER = [("documents", "0010_set01_registry_numbering")]


def _migrate(targets):
    connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


def test_schemes_survive_both_ways_and_registry_settings_starts_empty():
    old = _migrate(BEFORE)
    Scheme = old.get_model("documents", "DocumentNumberingScheme")
    Scheme.objects.create(company=None, pattern="{type}-{YYYY}/{seq}", padding=4, type_labels={"KP": "RFQ", "CT": "CT"})

    new = _migrate(AFTER)
    Scheme = new.get_model("documents", "DocumentNumberingScheme")
    row = Scheme.objects.get()
    assert (row.pattern, row.padding, row.type_labels) == ("{type}-{YYYY}/{seq}", 4, {"KP": "RFQ", "CT": "CT"})
    assert row.registry_settings == {}
    row.registry_settings = {"outgoing": {"label": "ISX"}}
    row.save()

    back = _migrate(BEFORE)
    row = back.get_model("documents", "DocumentNumberingScheme").objects.get()
    assert (row.pattern, row.padding, row.type_labels) == ("{type}-{YYYY}/{seq}", 4, {"KP": "RFQ", "CT": "CT"})

    again = _migrate(AFTER)
    assert again.get_model("documents", "DocumentNumberingScheme").objects.get().registry_settings == {}


def test_migration_refuses_two_platform_rows_instead_of_merging_them_silently():
    import importlib

    module = importlib.import_module("documents.migrations.0010_set01_registry_numbering")
    old = _migrate(BEFORE)
    Scheme = old.get_model("documents", "DocumentNumberingScheme")
    Scheme.objects.create(company=None)
    module.refuse_duplicate_platform_rows(old, None)  # одна — можно
    Scheme.objects.create(company=None)  # до индекса дубль возможен

    with pytest.raises(RuntimeError, match="2 платформенных строк"):
        module.refuse_duplicate_platform_rows(old, None)
