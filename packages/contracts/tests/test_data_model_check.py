"""data_model_check.py: единая модель данных против реестра as-is (DATA-MODEL-1).

Каждый «красный» тест — мутация: сломал модель или as-is так, как ломает разработчик, и проверка должна покраснеть
с понятным текстом. Зелёный базовый тест доказывает, что мутация, а не окружение, делает его красным.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import data_model_check as check
import pytest
import yaml

REPO = check.REPO
REAL_READ = lambda rel: (REPO / rel).read_text(encoding="utf-8")  # noqa: E731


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


def add_column(monkeypatch: pytest.MonkeyPatch, table: str, column: str) -> None:
    original = check.load_as_is

    def patched() -> dict:
        as_is = original()
        as_is["tables"][table]["columns"].append({"name": column, "type": "numeric", "native": "numeric", "null": True})
        return as_is

    monkeypatch.setattr(check, "load_as_is", patched)
    monkeypatch.setattr(check, "reconcile_with_summary", lambda _as_is: [])


def mutate_service(ws: Path, old_table: str, table: str | None = None, **change: str) -> None:
    doc = yaml.safe_load((ws / "model.yaml").read_text(encoding="utf-8"))
    item = next(x for x in doc["service_tables"] if x["table"] == old_table)
    if table:
        item["table"] = table
    item.update(change)
    (ws / "model.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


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
    mutate_service(ws, "crm.casbin_rule", table="crm.leads")
    found = errors()
    assert any("crm.leads" in e and "service_tables" in e for e in found), found


def test_entity_without_key_turns_red(ws: Path) -> None:
    mutate(ws / "model/CAT.yaml", "CAT-09", lambda e: e.pop("key"))
    assert any("CAT-09" in e and "key" in e for e in errors())


def test_entity_without_source_system_turns_red(ws: Path) -> None:
    mutate(ws / "model/CAT.yaml", "CAT-09", lambda e: e.pop("system_of_record"))
    assert any("CAT-09" in e and "system_of_record" in e for e in errors())


def test_unresolved_source_needs_an_open_question(ws: Path) -> None:
    mutate(ws / "model/DOC.yaml", "DOC-16", lambda e: e.pop("open_question"))
    assert any("DOC-16" in e and "open_question" in e for e in errors())


def test_unknown_column_in_attributes_turns_red(ws: Path) -> None:
    edit(ws / "model/PTY.yaml", "          trust_score: capability/none", "          trust_score_v2: capability/none")
    assert any("parties_company.trust_score_v2" in e and "нет в as-is" in e for e in errors())


def test_bad_access_class_turns_red(ws: Path) -> None:
    edit(
        ws / "model/PTY.yaml", "          trust_score: capability/none", "          trust_score: capability/none,client"
    )
    assert any("model.schema.json" in e for e in errors())
    edit(ws / "model/PTY.yaml", "          trust_score: capability/none,client", "          trust_score: sensitive")
    assert any("model.schema.json" in e for e in errors())


def test_new_column_in_described_table_has_no_silent_class(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Проба ревью: в erp.sales_quote появилась purchase_cost — класс по умолчанию её молча не получает."""
    add_column(monkeypatch, "erp.sales_quote", "purchase_cost")
    found = errors()
    assert any("erp.sales_quote" in e and "purchase_cost" in e and "назови класс атрибута" in e for e in found), found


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


def test_copy_renamed_to_cache_without_a_source_turns_red(ws: Path) -> None:
    """Лазейка: переименовать `copies` в `caches`, чтобы копия не считалась, — без источника красно."""
    edit(
        ws / "model/dictionaries.yaml",
        "    copies:\n      - {where: apps/cabinet/src/lib/bankAccount.ts",
        "    caches:\n      - {where: apps/cabinet/src/lib/bankAccount.ts",
    )
    found = errors()
    assert any("model.schema.json" in e and "source_operation" in e for e in found)
    assert any("model.schema.json" in e and "storage" in e for e in found)


def test_cache_with_an_operation_that_does_not_exist_turns_red(ws: Path) -> None:
    edit(
        ws / "model/dictionaries.yaml",
        "erp-integration GET /dictionaries/close-reasons",
        "erp-integration GET /dictionaries/nope",
    )
    assert any("DIC-close_reason" in e and "такой операции нет" in e for e in errors())


def test_cache_with_an_unknown_contract_turns_red(ws: Path) -> None:
    edit(
        ws / "model/dictionaries.yaml",
        "erp-integration GET /dictionaries/close-reasons",
        "erp-nothing GET /dictionaries/close-reasons",
    )
    assert any("DIC-close_reason" in e and "erp-nothing.yaml нет" in e for e in errors())


def test_cache_with_a_valid_source_is_not_counted_as_a_copy(ws: Path) -> None:
    assert errors() == []
    built = check.build_deviations(check.load_model(), check.load_as_is())
    close_reason = [d for d in built["D3_dictionaries_in_several_places"] if d["dictionary"] == "DIC-close_reason"]
    assert all(d["copies_in_code"] == 0 for d in close_reason)


def test_copy_without_source_turns_red(ws: Path) -> None:
    edit(ws / "model/COM.yaml", "    copy_of: [COM-02]\n", "    copy_of: [COM-99]\n")
    assert any("COM-03" in e and "copy_of" in e for e in errors())


def test_changelog_must_lead_with_the_model_version(ws: Path) -> None:
    current = yaml.safe_load((ws / "model.yaml").read_text(encoding="utf-8"))["model_version"]
    edit(ws / "model.yaml", f'model_version: "{current}"', 'model_version: "9.9.0"')
    assert any("CHANGELOG.md" in e and "9.9.0" in e for e in errors())


def test_stale_deviations_turn_the_check_red(ws: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # источник сущности стал «unresolved»: deviations.yaml перестал быть актуальным
    def unresolve(entity: dict) -> None:
        entity["system_of_record"] = "unresolved"
        entity["open_question"] = "Q-10"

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


def test_growth_is_red_in_check_then_red_in_ratchet(
    ws: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Связка DM-DEVIATION-RATCHETS: (а) колонка с текстом вместо записи без перегенерации краснит data-model-check,
    (б) после перегенерации deviations.yaml краснит счётчик dm-… в scripts/ratchets."""
    sys.path.insert(0, str(REPO / "scripts/ratchets"))
    try:
        import check as ratchet_check
        import counters as ratchets
    finally:
        sys.path.pop(0)
    original = check.load_as_is

    def patched() -> dict:
        as_is = original()
        as_is["tables"]["erp.catalog_manufacturer"]["columns"].append(
            {"name": "zz_probe_person", "type": "string(64)", "native": "varchar(64)", "null": True}
        )
        return as_is

    monkeypatch.setattr(check, "load_as_is", patched)
    monkeypatch.setattr(check, "reconcile_with_summary", lambda _as_is: [])
    monkeypatch.setattr("sys.argv", ["data_model_check.py"])
    assert check.main() == 1  # (а) файл не перегенерирован
    assert "deviations.yaml устарел" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["data_model_check.py", "--write"])
    assert check.main() == 0
    monkeypatch.setattr("sys.argv", ["data_model_check.py"])
    assert check.main() == 0  # перегенерировали — проверка модели зелёная, расхождение выросло
    regenerated = (ws / "deviations.yaml").read_text(encoding="utf-8")
    assert "erp.catalog_manufacturer.zz_probe_person" in regenerated
    monkeypatch.setattr(
        ratchets, "read", lambda rel: regenerated if rel.endswith("deviations.yaml") else REAL_READ(rel)
    )
    counter = next(c for c in ratchets.COUNTERS if c.name == "dm-text-instead-of-ref-db-columns")
    value, items = counter.compute()
    base = {"counters": {counter.name: ratchet_check.load_baseline()["counters"][counter.name]}}
    red, _ = ratchet_check.compare({counter.name: (value, items)}, base)  # (б)
    assert any("вырос" in line and "erp.catalog_manufacturer.zz_probe_person" in line for line in red), red


def test_numbers_match_the_as_is_summary(ws: Path) -> None:
    errs, deviations = check.run_checks()
    assert errs == [] and deviations is not None
    summary = check.json.loads((check.AS_IS / "summary.json").read_text(encoding="utf-8"))["total"]
    report = deviations["_report"]
    assert report["as_is"]["tables"] == summary["tables"]
    assert report["as_is"]["columns"] == summary["columns"]
    assert report["model"]["tables_assigned_to_entities"] + report["model"]["tables_service"] == summary["tables"]
    assert deviations["counts"]["deviations"]["text_instead_of_ref_db_columns"] == summary["text_record_columns"]
    assert report["model"]["tables_unassigned"] == 0
    assert "columns_total" not in (check.DATA_MODEL / "deviations.yaml").read_text(
        encoding="utf-8"
    )  # общих счётчиков в файле нет


def test_column_given_to_client_by_portal_contract_cannot_be_closed(ws: Path) -> None:
    """Ось «кто видит»: поле, которое erp-portal отдаёт клиенту, в модели не может быть staff/none."""
    edit(ws / "model/PTY.yaml", "          legal_address: staff/client,partner", "          legal_address: staff/none")
    found = errors()
    assert any("legal_address" in e and "erp-portal:Company" in e and "закрыта снаружи" in e for e in found), found


def test_exposed_as_binds_differently_named_column(ws: Path) -> None:
    edit(
        ws / "model/SAL.yaml",
        "          imported_raw_name: staff/none\n",
        "          imported_raw_name: staff/none\n",
    )
    mutate_block(
        ws / "model/SAL.yaml",
        "SAL-05",
        "erp.sales_quoteitem",
        exposed_as={"landed_cost": "erp-portal:QuoteItem.unit_price"},
    )
    found = errors()
    assert any("landed_cost" in e and ("exposed_as" in e or "закрыта снаружи" in e) for e in found), found


def test_inside_and_outside_axes_are_independent(ws: Path) -> None:
    """«Своя цена видна своему партнёру, внутри — только по возможности» выражается одним классом."""
    assert errors() == []
    doc = yaml.safe_load((ws / "model/CAT.yaml").read_text(encoding="utf-8"))
    entity = next(e for e in doc["entities"] if e["id"] == "CAT-04")
    columns = entity["attributes"][0]["columns"]
    assert columns["base_price"] == "capability/partner"


def test_service_table_needs_a_reason(ws: Path) -> None:
    mutate_service(ws, "crm.casbin_rule", why="")
    assert any("why" in e for e in errors())
    mutate_service(ws, "crm.casbin_rule", category="money")
    assert any("model.schema.json" in e or "вне списка" in e for e in errors())


def test_moving_a_table_to_service_list_demands_a_changelog_line(ws: Path) -> None:
    doc = yaml.safe_load((ws / "model/FIN.yaml").read_text(encoding="utf-8"))
    entity = next(e for e in doc["entities"] if "erp.finance_invoice" in (e.get("tables") or {}).get("record", []))
    assert entity
    edit(ws / "CHANGELOG.md", "Служебных таблиц: 39", "Служебных таблиц: 38")
    assert any("Служебных таблиц: 39" in e for e in errors())


def mutate_block(path: Path, entity_id: str, table: str, **fields: object) -> None:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    entity = next(e for e in doc["entities"] if e["id"] == entity_id)
    block = next(b for b in entity["attributes"] if b["table"] == table)
    block.update(fields)
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


def test_reviewer_probe_supplier_price_closed_outside_turns_red(ws: Path) -> None:
    """Проба ревью: base_price уходит через PartnerOffer.price, закрыть её снаружи нельзя."""
    edit(ws / "model/CAT.yaml", "          base_price: capability/partner", "          base_price: capability/none")
    found = errors()
    assert any("base_price" in e and "PartnerOffer.price" in e and "закрыта снаружи" in e for e in found), found


def test_reviewer_probe_quote_line_price_closed_outside_turns_red(ws: Path) -> None:
    edit(
        ws / "model/SAL.yaml",
        "          final_price_excl_vat: staff/client",
        "          final_price_excl_vat: staff/none",
    )
    found = errors()
    assert any("final_price_excl_vat" in e and "QuoteLine.unit_price" in e for e in found), found


def test_signature_stamps_and_manager_name_are_bound_to_portal(ws: Path) -> None:
    edit(ws / "model/SAL.yaml", "          client_signed_at: staff/client", "          client_signed_at: staff/none")
    assert any("client_signed_at" in e and "signed_by_client_at" in e for e in errors())


def test_accepted_decision_needs_an_existing_decisions_row(ws: Path) -> None:
    """Принятое решение (запись о слиянии AUD-06) обязано ссылаться на строку DECISIONS с существующей датой."""
    assert errors() == []
    mutate(ws / "model/AUD.yaml", "AUD-06", lambda e: e["decisions"].append("DECISIONS 2099-01-01 (выдумано)"))
    assert any("AUD-06" in e and "2099-01-01" in e for e in errors())


def test_only_registry_key_question_stays_open() -> None:
    questions = check.OPEN_QUESTIONS.read_text(encoding="utf-8").split("## 2.")[0]
    assert "### Q-10" in questions
    for closed in ("Q-01", "Q-07", "Q-11", "Q-17"):
        assert f"### {closed}" not in questions


def test_deviations_keep_no_volatile_name_totals() -> None:
    """GEN-REGISTRY-1: числа различных имён свойств — в --report, в deviations.yaml они конфликтовали бы у PR."""
    errors, deviations = check.run_checks()
    assert not errors
    assert deviations["_report"]["contract_distinct_property_names"]["person_ref"] > 0
    assert "distinct_property_names" not in check.render_deviations(deviations)
