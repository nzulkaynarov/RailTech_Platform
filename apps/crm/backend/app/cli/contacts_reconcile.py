"""Read-only report: CRM contacts of handed-over clients against ERP links (PTY-16, slice 3).

    python -m app contacts-reconcile

Writes nothing, neither in CRM nor in ERP. Counts and ids only: no names, emails or phones.
"""

import argparse
import sys

from app.container import get_container
from app.domain.errors import DomainError
from app.integrations.erp_contacts import HttpxErpContactsClient
from app.services.contact_reconcile import FIELDS, Report, reconcile


def _ids(ids: list[int]) -> str:
    return f"{len(ids)}" + (f" (id: {', '.join(map(str, ids))})" if ids else "")


def render(report: Report) -> str:
    lines = [
        f"Переданных клиентов: {report.clients}; контактов у них: {report.contacts}.",
        "Контактов без человека ERP: у переданных клиентов "
        f"{report.without_person_handed_over}, "
        f"у остальных {report.without_person_not_handed_over}.",
        f"Сверено со связью ERP: {report.matched}; совпали целиком: {report.equal}.",
        f"Нет связи в ERP: {_ids(report.missing_in_erp)}.",
        f"Связь в ERP в архиве: {_ids(report.archived_in_erp)}.",
        f"Компаний нет в ERP (erp_company_id): {_ids(report.missing_companies)}.",
        f"Связей ERP без контакта CRM: {report.erp_links_without_crm}.",
        "По полям (разные непустые / в ERP пусто / в CRM пусто):",
        *(
            f"  {name}: {report.differ[name]} / {report.erp_empty[name]} / {report.crm_empty[name]}"
            for name in FIELDS
        ),
        f"Расхождения (разные непустые значения): {len(report.mismatches)}.",
        *(
            f"  crm={m.crm_contact_id} erp={m.erp_contact_id}: {', '.join(m.fields)};"
            f" позже правили в {m.newer.upper()}"
            for m in report.mismatches
        ),
    ]
    return "\n".join(lines) + "\n"


async def run(args: argparse.Namespace) -> int:
    del args
    container = get_container()
    try:
        client = HttpxErpContactsClient(
            container.secrets_store,
            container.settings,
            container.settings_service,
            http=container.erp_http,
        )
        report = await reconcile(container.session_factory, client)
    except DomainError as exc:
        # Половина сверки — не числа: при любом отказе ERP отчёта нет
        sys.stderr.write(f"Сверка не выполнена: {exc}\n")
        return 1
    finally:
        await container.aclose()
    sys.stdout.write(render(report))
    return 0
