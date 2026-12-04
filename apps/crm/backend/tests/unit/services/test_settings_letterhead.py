"""MAIL-SIG-1: company name and contacts come only from the ERP letterhead, CRM keeps no copy."""

import pytest
from pydantic import ValidationError

from app.schemas.settings import SETTINGS_MODELS, AppSettings, CompanySettings
from app.services.settings import _merge, _with_letterhead

LETTERHEAD = {
    "company_name": "ООО «Ромашка»",
    "legal_address": "Ташкент",
    "contacts": {"phone": "+998 71 200-00-00", "website": "https://co.test"},
}
GONE = ("name", "phone", "site", "address")


def test_settings_no_longer_carry_the_four_company_fields() -> None:
    """The «Company» section (API, form, `raw()`) has no name, phone, site or address."""
    fields = set(SETTINGS_MODELS["company"].model_fields)
    assert not fields & set(GONE)
    assert not set(CompanySettings().model_dump()) & set(GONE)
    assert "operator" not in SETTINGS_MODELS
    for name in GONE:
        with pytest.raises(ValidationError):
            CompanySettings.model_validate({name: "x"})


def test_a_stored_row_with_the_old_keys_is_read_without_them() -> None:
    cfg = _merge({"company": {"name": "Старое", "phone": "1", "cabinet_url": "https://cab.test"}})
    assert cfg.company.cabinet_url == "https://cab.test"
    assert not set(cfg.company.model_dump()) & set(GONE)
    assert cfg.operator.name == "RailTech"  # the old stored name is not an owner any more


def test_erp_values_fill_the_operator_profile() -> None:
    operator = _with_letterhead(AppSettings(), LETTERHEAD).operator
    assert (operator.name, operator.phone, operator.site, operator.address) == (
        "ООО «Ромашка»",
        "+998 71 200-00-00",
        "https://co.test",
        "Ташкент",
    )


def test_without_a_snapshot_the_defaults_stay() -> None:
    cfg = AppSettings()
    assert _with_letterhead(cfg, None) is cfg
    assert (cfg.operator.name, cfg.operator.phone) == ("RailTech", "")


def test_an_empty_erp_field_does_not_blank_the_name() -> None:
    operator = _with_letterhead(
        AppSettings(), {"company_name": "", "contacts": {"phone": "1"}}
    ).operator
    assert (operator.name, operator.phone) == ("RailTech", "1")
