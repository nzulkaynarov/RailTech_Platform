"""data_model_check.py: единая модель данных против реестра as-is (DATA-MODEL-1).

Каждый «красный» тест — мутация: сломал модель или as-is так, как ломает разработчик, и проверка должна покраснеть
с понятным текстом. Зелёный базовый тест доказывает, что мутация, а не окружение, делает его красным.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import data_model_check as check
import pytest
import yaml


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Копия модели во временной папке; as-is — ссылки на настоящие файлы (подменяется только то, что мутируется)."""
    dm = tmp_path / "data-model"
    shutil.copytree(check.DATA_MODEL, dm, ignore=shutil.ignore_patterns("as-is"))
    as_is = dm / "as-is"
    as_is.mkdir()
    for item in check.AS_IS.iterdir():
        (as_is / item.name).symlink_to(item)
    monkeypatch.setattr(check, "DATA_MODEL", dm)
    monkeypatch.setattr(check, "AS_IS", as_is)
    return dm


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"в {path.name} нет фрагмента для мутации: {old!r}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def mutate(path: Path, entity_id: str, change) -> None:
    """Меняет одну сущность главы на уровне данных (YAML перезаписывается целиком, это временная копия)."""
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    entity = next(e for e in doc["entities"] if e["id"] == entity_id)
    change(entity)
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


def errors() -> list[str]:
    return check.run_checks()[0]


def test_baseline_is_green_and_deviations_are_current(ws: Path) -> None:
    assert errors() == []
    assert check.main() == 0


def test_table_removed_from_model_turns_red(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", "      record: [erp.parties_company]\n", "      record: []\n")
    found = errors()
    assert any("erp.parties_company" in e and "не отнесена" in e and "service_tables" in e for e in found), found


def test_new_table_in_as_is_without_entry_turns_red(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = ws / "as-is/crm.tables.yaml"
    target.unlink()
    shutil.copy(check.CONTRACTS / "data-model/as-is/crm.tables.yaml", target)
    new_table = (
        '  - name: "lead_scores_v2"\n    kind: "table"\n    origin: "project"\n    columns:\n'
        '      - {"name": "id", "type": "bigint", "native": "bigint", "null": false, "pk": true}\n'
    )
    text = target.read_text(encoding="utf-8")
    marker = "\ntables:\n"
    target.write_text(text.replace(marker, marker + new_table, 1), encoding="utf-8")
    monkeypatch.setattr(
        check, "reconcile_with_summary", lambda _as_is: []
    )  # summary.json пересоберёт другой инструмент
    found = errors()
    assert any("crm.lead_scores_v2" in e and "не отнесена ни к одной сущности" in e for e in found), found


def test_table_renamed_in_code_is_reported_for_the_model(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", "record: [crm.leads]", "record: [crm.leads_old]")
    found = errors()
    assert any("crm.leads_old" in e and "нет в as-is" in e for e in found), found
    assert any("crm.leads" in e and "не отнесена" in e for e in found), found


def test_same_table_in_two_entities_turns_red(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", "record: [crm.telegram_identities]", "record: [crm.telegram_identities, crm.leads]")
    assert any("crm.leads отнесена дважды" in e for e in errors())


def test_table_both_in_entity_and_service_list_turns_red(ws: Path) -> None:
    edit(
        ws / "model.yaml",
        "  - {table: crm.casbin_rule, category: framework}\n",
        "  - {table: crm.leads, category: framework}\n",
    )
    found = errors()
    assert any("crm.leads" in e and "service_tables" in e for e in found), found


def test_entity_without_key_turns_red(ws: Path) -> None:
    mutate(ws / "model/CAT.yaml", "CAT-09", lambda e: e.pop("key"))
    assert any("CAT-09" in e and "key" in e for e in errors())


def test_entity_without_source_system_turns_red(ws: Path) -> None:
    mutate(ws / "model/CAT.yaml", "CAT-09", lambda e: e.pop("system_of_record"))
    assert any("CAT-09" in e and "system_of_record" in e for e in errors())


def test_unresolved_source_needs_an_open_question(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", '    since: "0.2.0"\n    open_question: Q-03\n', '    since: "0.2.0"\n')
    assert any("PTY-15" in e and "open_question" in e for e in errors())


def test_unknown_column_in_attributes_turns_red(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", "          trust_score: restricted", "          trust_score_v2: restricted")
    assert any("parties_company.trust_score_v2" in e and "нет в as-is" in e for e in errors())


def test_bad_access_class_turns_red(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", "          trust_score: restricted", "          trust_score: internal+restricted")
    assert any("несовместимы" in e for e in errors())
    edit(ws / "model/PTY.yaml", "          trust_score: internal+restricted", "          trust_score: sensitive")
    assert any("model.schema.json" in e for e in errors())


def test_complete_block_without_default_must_list_every_column(ws: Path) -> None:
    edit(
        ws / "model/SAL.yaml",
        "        default: restricted\n        columns:\n          id: internal\n",
        "        columns:\n          id: internal\n",
    )
    found = errors()
    assert any("complete" in e and "sales_calcline" in e for e in found), found


def test_unknown_event_and_schema_turn_red(ws: Path) -> None:
    edit(
        ws / "model/PTY.yaml",
        "events: [erp.company.updated.v1, erp.company.client_role_removed.v1]",
        "events: [erp.company.renamed.v1]",
    )
    edit(ws / "model/PTY.yaml", '"erp-portal:Company"', '"erp-portal:CompanyV9"')
    found = errors()
    assert any("erp.company.renamed.v1" in e for e in found)
    assert any("erp-portal:CompanyV9" in e for e in found)


def test_dictionary_copy_that_moved_turns_red(ws: Path) -> None:
    edit(ws / "model/dictionaries.yaml", "apps/cabinet/src/lib/countries.ts", "apps/cabinet/src/lib/countries-gone.ts")
    assert any("DIC-country" in e and "countries-gone.ts" in e for e in errors())


def test_copy_without_source_turns_red(ws: Path) -> None:
    edit(ws / "model/COM.yaml", "    copy_of: [COM-02]\n", "    copy_of: [COM-99]\n")
    assert any("COM-03" in e and "copy_of" in e for e in errors())


def test_changelog_must_lead_with_the_model_version(ws: Path) -> None:
    edit(ws / "model.yaml", 'model_version: "0.2.0"', 'model_version: "0.3.0"')
    assert any("CHANGELOG.md" in e and "0.3.0" in e for e in errors())


def test_stale_deviations_turn_the_check_red(ws: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # источник сущности стал «unresolved»: deviations.yaml перестал быть актуальным
    def unresolve(entity: dict) -> None:
        entity["system_of_record"] = "unresolved"
        entity["open_question"] = "Q-01"

    mutate(ws / "model/PTY.yaml", "PTY-04", unresolve)
    assert errors() == []
    assert check.main() == 1
    assert "make -C packages/contracts data-model-deviations" in capsys.readouterr().out


def test_write_refreshes_deviations(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "deviations.yaml").write_text("устарело\n", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["data_model_check.py", "--write"])
    assert check.main() == 0
    monkeypatch.setattr("sys.argv", ["data_model_check.py"])
    assert check.main() == 0


def test_numbers_match_the_as_is_summary(ws: Path) -> None:
    errs, deviations = check.run_checks()
    assert errs == [] and deviations is not None
    summary = check.json.loads((check.AS_IS / "summary.json").read_text(encoding="utf-8"))["total"]
    counts = deviations["counts"]
    assert counts["as_is"]["tables"] == summary["tables"]
    assert counts["as_is"]["columns"] == summary["columns"]
    assert counts["model"]["tables_assigned_to_entities"] + counts["model"]["tables_service"] == summary["tables"]
    assert counts["deviations"]["text_instead_of_ref_db_columns"] == summary["text_record_columns"]
    assert counts["model"]["tables_unassigned"] == 0
