"""MAIL-SIG-1: company name and contacts come only from the ERP letterhead, CRM keeps no copy."""

import pytest
from pydantic import ValidationError

from app.schemas.settings import SETTINGS_MODELS, AppSettings, CompanySettings
from app.services.settings import _merge, _with_letterhead

LETTERHEAD = {
    "company_name": "ООО «Ромашка»",
    "brand_name": "Ромашка",
    "inn": "305123456",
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
        "Ромашка",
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


def test_brand_drives_screens_bot_and_logo_while_the_letter_footer_keeps_the_legal_name() -> None:
    """The legal «ООО «Ромашка»» is only for requisites; the product name is the brand «Ромашка»."""
    from app.domain.mail_signature import footer
    from app.services.company_letterhead import blank_for

    cfg = _with_letterhead(AppSettings(), LETTERHEAD)
    assert cfg.operator.name == "Ромашка"
    assert cfg.texts.greeting.get("ru", company=cfg.operator.name).count("ООО") == 0
    assert "Ромашка" in cfg.texts.greeting.get("ru", company=cfg.operator.name)
    blank = blank_for(LETTERHEAD, "ru")
    assert (blank.brand, blank.name) == ("Ромашка", "ООО «Ромашка»")
    requisites = footer("full", "ru", blank).text
    assert "ООО «Ромашка» · ИНН 305123456" in requisites
    # the legal name is printed once, in the requisites; the header and signature carry the brand
    from app.domain.mail_signature import Staff, attach, sign_off

    block = sign_off("direct", "full", "ru", Staff(name="Анна", position="Менеджер"), blank)
    text, html = attach("x", "<p>Привет</p>", block, blank)
    assert text.count("ООО «Ромашка»") == 1
    assert "Менеджер · Ромашка" in text
    assert html is not None
    assert html.count("ООО «Ромашка»") == 1


def test_snapshot_without_a_brand_falls_back_to_the_legal_name() -> None:
    operator = _with_letterhead(AppSettings(), {"company_name": "ООО «Ромашка»"}).operator
    assert operator.name == "ООО «Ромашка»"
