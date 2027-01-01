"""RESP-OWNER-1: the ERP superuser is asked for in the places listed here and nowhere else (DECISIONS 2026-12-21, RESP-3).

Sections, settings, the granting of rights and what a person sees belong to him. An action on an object (request,
calculation, quote, contract, payment, card) asks for a right of his roles, as for everyone: use
`accounts.services.permissions.member_has_permission` / `holds_by_role`, never `is_superuser`. A new place that really
is a section or a setting is added to the list in the same PR; a lower count is written down too.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {"tests", "migrations", "management", ".venv", "node_modules"}

ALLOWED = {
    "accounts/admin.py": 4,
    "accounts/serializers.py": 2,
    "accounts/services/auth.py": 1,
    "accounts/services/document_profile.py": 2,
    "accounts/services/members.py": 1,
    "accounts/services/permissions.py": 5,
    "accounts/services/roles.py": 2,
    "accounts/services/sso.py": 1,
    "accounts/views/clients.py": 1,
    "accounts/views/company.py": 4,
    "accounts/views/company_team.py": 6,
    "accounts/views/setup.py": 1,
    "accounts/views/users.py": 2,
    "ai/services/budget.py": 1,
    "ai/views_imports.py": 1,
    "catalog/desk/access.py": 1,
    "catalog/merging.py": 1,
    "catalog/publishing.py": 1,
    "catalog/serializers.py": 2,
    "catalog/views/category_requests.py": 1,
    "catalog/views/lookups.py": 2,
    "catalog/views/offers.py": 3,
    "catalog/views/products.py": 3,
    "core/admin.py": 1,
    "core/admin_mixins.py": 6,
    "core/admin_site.py": 1,
    "core/dashboard.py": 1,
    "core/permissions.py": 12,
    "core/views/exchange_rates.py": 1,
    "core/views/settings.py": 1,
    "core/views/stats.py": 3,
    "crm/serializers/item.py": 1,
    "crm/services/ai_diff.py": 1,
    "crm/services/calculation.py": 1,
    "crm/services/contracts.py": 2,
    "crm/services/dashboard_analytics.py": 1,
    "crm/services/deal_recipients.py": 1,
    "crm/services/document_search.py": 1,
    "crm/services/fulfillment.py": 1,
    "crm/services/generated_documents.py": 1,
    "crm/services/quotes/lifecycle.py": 1,
    "crm/services/quotes/lifecycle_gates.py": 1,
    "crm/services/recent_documents.py": 1,
    "crm/views/activity_logs.py": 1,
    "crm/views/analytics.py": 1,
    "crm/views/deals/core.py": 1,
    "crm/views/documents.py": 3,
    "crm/views/quotes/charges.py": 1,
    "crm/views/wording.py": 1,
    "finance/views_receivables.py": 1,
    "integration/bus_journal_views.py": 1,
    "integration/services/provision.py": 4,
    "inventory/access.py": 1,
    "master_data/views.py": 1,
    "notifications/mail_failure.py": 1,
    "notifications/views.py": 2,
    "portal/desk/service_bank_changes.py": 1,
    "portal/desk/service_partner_contract.py": 1,
    "portal/desk/views_legal.py": 1,
    "sourcing/ai_jobs.py": 1,
    "sourcing/views_ai.py": 1,
    "sourcing/views_attachments.py": 2,
    "sourcing/views_imports.py": 4,
}


def _asks(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr == "is_superuser"
    if isinstance(node, ast.Constant):
        return node.value == "is_superuser"  # getattr(user, "is_superuser", …), update_fields
    if isinstance(node, ast.keyword):
        return bool(node.arg) and (node.arg == "is_superuser" or node.arg.endswith("__is_superuser"))
    return False


def test_the_superuser_is_asked_for_only_in_the_listed_places():
    found = {}
    for path in ROOT.rglob("*.py"):
        relative = path.relative_to(ROOT)
        if SKIP.intersection(relative.parts) or path.name.startswith("test_") or path.name == "conftest.py":
            continue
        count = sum(_asks(node) for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
        if count:
            found[relative.as_posix()] = count
    assert found == ALLOWED
