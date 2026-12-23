"""Отказы ERP на правку контакта (PTY-16): по существу — своей причиной, не «ERP недоступна»."""

from typing import Any

import httpx
import pytest

from app.domain.errors import ConflictError, Reason, ValidationFailedError
from app.integrations.erp_contacts import HttpxErpContactsClient


class Answering(HttpxErpContactsClient):
    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.sent: dict[str, Any] = {}

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self.sent = kwargs
        return self.response


async def edit(client: Answering) -> None:
    await client.edit_contact(
        1,
        2,
        name="A",
        changes={"email": "new@example.test"},
        previous_email="old@example.test",
        idempotency_key="k",
    )


@pytest.mark.parametrize(
    ("status", "detail", "error", "details"),
    [
        (409, "CONTACT_IN_OTHER_COMPANY", ConflictError, {"failure_code": "contact_other_company"}),
        (422, "VALIDATION_ERROR", ValidationFailedError, {"failure_code": "contact_refused"}),
        (409, "CONTACT_EXISTS", ConflictError, {"reason": Reason.EMAIL_TAKEN, "field": "email"}),
    ],
)
async def test_refusals_keep_their_own_reason(
    status: int, detail: str, error: type[Exception], details: dict[str, str]
) -> None:
    with pytest.raises(error) as caught:
        await edit(Answering(httpx.Response(status, json={"detail": detail})))
    assert caught.value.details == details  # type: ignore[attr-defined]


async def test_the_previous_address_goes_to_erp() -> None:
    client = Answering(httpx.Response(200, json={"erp_contact_id": 7}))
    await edit(client)
    assert client.sent["json"]["previous_email"] == "old@example.test"
