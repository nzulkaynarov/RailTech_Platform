"""SEC-ERP-1: the refusal about a company already in the Cabinet keeps its administrators' names."""

import httpx

from app.clients.erp_company import erp_error


def test_company_has_cabinet_names_who_gives_access() -> None:
    body = {"detail": "COMPANY_HAS_CABINET", "who_can": [{"name": "Anna Admin"}]}

    error = erp_error(httpx.Response(400, json=body))

    assert error.status_code == 422
    assert error.body.details is not None
    assert error.body.details["reason"] == "company_has_cabinet"
    assert error.body.who_can == [{"name": "Anna Admin"}]
