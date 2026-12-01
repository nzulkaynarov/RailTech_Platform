"""Ответы ERP на «Создать заявку» (шов 0.9.0): 409 — постоянная ошибка, не временная (W16-D1-2)."""

import httpx
import pytest

from app.domain.errors import (
    ConflictError,
    NotFoundError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.integrations.erp_requests import _result


def test_idempotency_conflict_is_a_permanent_conflict_with_a_reason() -> None:
    response = httpx.Response(409, json={"detail": "IDEMPOTENCY_CONFLICT"})
    with pytest.raises(ConflictError) as caught:
        _result(response)
    assert caught.value.details["reason"] == Reason.ERP_REQUEST_CONFLICT
    assert caught.value.details["erp_detail"] == "IDEMPOTENCY_CONFLICT"
    assert "другими данными" in caught.value.message


def test_company_do_not_work_is_its_own_reason_not_a_changed_request() -> None:
    """Х-8: отказ ERP по отметке «Не работать» не выдаётся за «данные заявки изменились»."""
    response = httpx.Response(409, json={"detail": "COMPANY_DO_NOT_WORK"})
    with pytest.raises(ConflictError) as caught:
        _result(response)
    assert caught.value.details["failure_code"] == "erp_company_do_not_work"
    assert "reason" not in caught.value.details
    assert "не работаем" in caught.value.message


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (404, NotFoundError),
        (422, ValidationFailedError),
        (401, UpstreamUnavailableError),
        (503, UpstreamUnavailableError),
    ],
)
def test_other_statuses(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        _result(httpx.Response(status, json={"detail": "X"}))


def test_created_request() -> None:
    result = _result(
        httpx.Response(
            201, json={"erp_company_id": 1, "erp_request_id": 2, "number": "ЗВ-2026-001"}
        )
    )
    assert (result.erp_request_id, result.number) == (2, "ЗВ-2026-001")


def test_the_failure_code_of_a_refused_request_reaches_the_deal() -> None:
    """Х-8: код заявки `failed` — `failure_code` отказа без `reason`; `Reason` не растёт."""
    from app.services.erp_requests import _code

    response = httpx.Response(409, json={"detail": "COMPANY_DO_NOT_WORK"})
    with pytest.raises(ConflictError) as caught:
        _result(response)
    assert _code(caught.value) == "erp_company_do_not_work"


def test_payload_without_a_decision_has_no_contact_decision_key() -> None:
    """Old rows (no decision) go out as before: the key is absent, ERP keeps its e-mail matching."""
    from app.integrations.erp import HandoffContactPayload
    from app.integrations.erp_requests import ClientRequestPayload, payload_to_dict

    contact = HandoffContactPayload(
        crm_contact_id=1,
        name="А",
        phone="",
        email="a@example.test",
        telegram_user_id=None,
        language="ru",
        is_primary=True,
        preferred_channel="email",
    )
    base = ClientRequestPayload(
        crm_client_id=1,
        crm_request_id=2,
        summary="s",
        owner_crm_user_id=3,
        owner_name="М",
        contact=contact,
    )
    assert "contact_decision" not in payload_to_dict(base)
