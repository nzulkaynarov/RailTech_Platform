"""MAIL-MISSED-LIST-1: every letter of CRM and ERP is described in the table of kinds."""

from pathlib import Path

from app.domain.mail_kinds import KINDS, SECRET, kind_of
from app.services.mail_templates import TEMPLATES

ERP_TEMPLATES = Path(__file__).resolve().parents[4] / "erp" / "backend" / "templates" / "emails"


def test_every_template_has_a_kind() -> None:
    erp = {
        path.stem
        for path in ERP_TEMPLATES.glob("*.txt")
        if not path.stem.startswith("_") and not path.stem.endswith("_subject")
    }
    assert erp, "the ERP templates are where this test looks"
    assert sorted((erp | set(TEMPLATES)) - set(KINDS)) == []


def test_an_unknown_kind_is_treated_as_a_secret() -> None:
    assert kind_of("a_kind_nobody_described") is SECRET
    assert not kind_of("portal_notice.quote_ready", "portal_notice.quote_ready").secret
