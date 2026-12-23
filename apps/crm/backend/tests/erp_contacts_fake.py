"""ERP вместо HTTP для правки контактов (PTY-16): запоминает запросы или отказывает."""

from typing import Any


class FakeErpContacts:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.edits: list[dict[str, Any]] = []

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
        if self.error is not None:
            raise self.error
        self.edits.append(
            {
                "company": erp_company_id,
                "contact": crm_contact_id,
                "name": name,
                "changes": changes,
                "previous_email": previous_email,
                "key": idempotency_key,
            }
        )
