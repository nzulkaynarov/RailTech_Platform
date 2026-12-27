"""SEC-ERP-1: the refusal about a company already in the Cabinet keeps its administrators' names."""

import httpx

from app.clients.erp_company import erp_error
from app.schemas_partner_applications import to_partner_application


def test_company_has_cabinet_names_who_gives_access() -> None:
    body = {"detail": "COMPANY_HAS_CABINET", "who_can": [{"name": "Anna Admin"}]}

    error = erp_error(httpx.Response(400, json=body))

    assert error.status_code == 422
    assert error.body.details is not None
    assert error.body.details["reason"] == "company_has_cabinet"
    assert error.body.who_can == [{"name": "Anna Admin"}]


def test_access_by_card_reaches_the_screen_as_its_own_reason() -> None:
    error = erp_error(httpx.Response(400, json={"detail": "COMPANY_ACCESS_BY_CARD"}))

    assert error.status_code == 422
    assert error.body.details is not None
    assert error.body.details["reason"] == "company_access_by_card"
    assert error.body.who_can is None


def test_card_carries_why_the_applicant_gets_no_letter() -> None:
    assert to_partner_application({"id": 1, "company_access": "card"}).company_access == "card"
    assert to_partner_application({"id": 1, "company_access": "else"}).company_access is None
