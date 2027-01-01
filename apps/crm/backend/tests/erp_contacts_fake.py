"""ERP вместо HTTP для правки контактов (PTY-16): запоминает запросы или отказывает."""

from collections.abc import Awaitable, Callable
from typing import Any

from app.integrations.erp_contacts import ErpContactLink


class FakeErpContacts:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.edits: list[dict[str, Any]] = []
        #: Связи, которые отдаёт чтение; `error` отказывает и ему
        self.links: list[ErpContactLink] | None = []
        #: Что происходит, пока ERP отвечает на первую правку: чужие записи в CRM
        self.during_first_edit: Callable[[], Awaitable[None]] | None = None

    async def prepared(self) -> "FakeErpContacts":
        return self

    async def company_contacts(self, erp_company_id: int) -> list[ErpContactLink] | None:
        if self.error is not None:
            raise self.error
        return self.links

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
        hook, self.during_first_edit = self.during_first_edit, None
        if hook is not None:
            await hook()
