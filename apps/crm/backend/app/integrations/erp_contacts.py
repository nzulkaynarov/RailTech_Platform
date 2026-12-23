"""Связи «человек — компания» из ERP (PTY-16, срез 3): только чтение.

`GET /api/integration/v1/companies/{erp_company_id}/contacts` → `CompanyContact[]` (CONTRACTS §2).
Читатель терпимый: лишние поля игнорируются.
"""

from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from app.domain.errors import Reason, UpstreamUnavailableError
from app.integrations.erp_http import ErpIntegrationHttp, bad_response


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
