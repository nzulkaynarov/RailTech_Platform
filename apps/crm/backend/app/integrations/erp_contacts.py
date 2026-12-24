"""Связи «человек — компания» в ERP (PTY-16, срез 3): чтение и правка сотрудником.

`GET /api/integration/v1/companies/{erp_company_id}/contacts` → `CompanyContact[]` (CONTRACTS §2).
Читатель терпимый: лишние поля игнорируются.
"""

import re
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from app.domain.errors import (
    ConflictError,
    Reason,
    UpstreamUnavailableError,
    ValidationFailedError,
)
from app.integrations.erp_http import ErpIntegrationHttp, bad_response

#: Отказы ERP «адрес занят» (`detail` ответа 409)
_ADDRESS_TAKEN = re.compile("CONTACT_EXISTS|CONTACT_EMAIL_AMBIGUOUS")


class ErpContactLink(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    erp_contact_id: int
    crm_contact_id: int | None = None
    name: str
    email: str | None = None
    phone: str | None = None
    position: str | None = None
    archived: bool = False
    updated_at: datetime


_LINKS = TypeAdapter(list[ErpContactLink])


class ErpContactsReader(Protocol):
    async def company_contacts(self, erp_company_id: int) -> list[ErpContactLink] | None: ...


class ErpContacts(ErpContactsReader, Protocol):
    async def prepared(self) -> "ErpContacts": ...

    async def edit_contact(
        self,
        erp_company_id: int,
        crm_contact_id: int,
        *,
        name: str,
        changes: dict[str, str],
        previous_email: str | None,
        idempotency_key: str,
    ) -> None: ...


class HttpxErpContactsClient(ErpIntegrationHttp):
    async def company_contacts(self, erp_company_id: int) -> list[ErpContactLink] | None:
        """Связи компании; `None` — компании в ERP нет."""
        response = await self._send("GET", f"/companies/{int(erp_company_id)}/contacts")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise bad_response(response)
        try:
            return _LINKS.validate_json(response.content)
        except ValidationError as exc:
            raise UpstreamUnavailableError(
                f"bad json from erp: {exc.error_count()} errors", reason=Reason.ERP_BAD_RESPONSE
            ) from exc

    async def edit_contact(
        self,
        erp_company_id: int,
        crm_contact_id: int,
        *,
        name: str,
        changes: dict[str, str],
        previous_email: str | None,
        idempotency_key: str,
    ) -> None:
        """Правка сотрудником: ERP принимает только изменённые поля."""
        response = await self._send(
            "PUT",
            f"/companies/{int(erp_company_id)}/contacts/{int(crm_contact_id)}",
            json={"name": name, "changes": changes, "previous_email": previous_email or ""},
            extra_headers={"Idempotency-Key": idempotency_key},
        )
        if response.status_code == 409 and _ADDRESS_TAKEN.search(response.text):
            raise ConflictError(
                "email is used by another contact", reason=Reason.EMAIL_TAKEN, field="email"
            )
        if response.status_code == 409 and "CONTACT_IN_OTHER_COMPANY" in response.text:
            # `failure_code`, а не `Reason`: новое значение перечня — ломающее изменение контракта
            raise ConflictError(
                "erp keeps this contact under another company",
                failure_code="contact_other_company",
            )
        if response.status_code == 422:
            raise ValidationFailedError("erp refused the edit", failure_code="contact_refused")
        if response.status_code != 200:
            raise bad_response(response)
