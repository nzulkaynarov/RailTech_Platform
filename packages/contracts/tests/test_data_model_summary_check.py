"""`data_model_summary.py --check` fails when summary.json is behind the registers (MODEL-ASIS-1)."""

import shutil
import sys

import data_model_summary as summary
import pytest
from contracts_events import CONTRACTS

sys.path.insert(0, str(CONTRACTS / "scripts"))


@pytest.fixture
def as_is(tmp_path, monkeypatch):
    target = tmp_path / "as-is"
    shutil.copytree(summary.AS_IS, target)
    monkeypatch.setattr(summary, "AS_IS", target)
    return target


def test_check_passes_on_a_fresh_summary(as_is, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["data_model_summary.py", "--check"])
    assert summary.main() == 0


def test_check_fails_when_a_register_moved_ahead_of_summary(as_is, monkeypatch, capsys):
    crm = as_is / "crm.tables.yaml"
    text = crm.read_text(encoding="utf-8")
    assert '"tables": ' in text
    # the counts header changes by a regeneration, summary.json stays behind
    crm.write_text(text.replace('"tables": ', '"tables": 1', 1), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["data_model_summary.py", "--check"])
    assert summary.main() == 1
    assert "data-model-as-is-tables" in (lambda c: c.out + c.err)(capsys.readouterr())
