"""MAIL-SIG-1: company name and contacts come from the ERP letterhead, stored ones - fallback."""

from app.schemas.settings import AppSettings, CompanySettings
from app.services.settings import _with_letterhead

STORED = AppSettings(company=CompanySettings(name="Старое", phone="1", site="s", address="a"))
LETTERHEAD = {
    "company_name": "ООО «Ромашка»",
    "legal_address": "Ташкент",
    "contacts": {"phone": "+998 71 200-00-00", "website": "https://co.test"},
}


def test_erp_values_replace_the_stored_copies() -> None:
    company = _with_letterhead(STORED, LETTERHEAD).company
    assert (company.name, company.phone, company.site, company.address) == (
        "ООО «Ромашка»",
        "+998 71 200-00-00",
        "https://co.test",
        "Ташкент",
    )


def test_without_a_snapshot_the_stored_values_stay() -> None:
    assert _with_letterhead(STORED, None) is STORED


def test_an_empty_erp_field_does_not_blank_the_fallback() -> None:
    company = _with_letterhead(STORED, {"company_name": "Новое", "contacts": {}}).company
    assert (company.name, company.phone, company.address) == ("Новое", "1", "a")
