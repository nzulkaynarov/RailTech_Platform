"""Names of the visa steps as people read them (SIGN-NEXT-2: the same words in every place)."""

from __future__ import annotations

from app.models import ApprovalStep
from app.security.permissions import EdsPermission

FINANCE_VISA_NAME = "Виза: финансы"
LEGAL_VISA_NAME = "Виза: право"
_BY_PERMISSION = {
    EdsPermission.APPROVALS_VISA_FINANCE.value: FINANCE_VISA_NAME,
    EdsPermission.APPROVALS_VISA_LEGAL.value: LEGAL_VISA_NAME,
}


def step_name(step: ApprovalStep) -> str:
    """Routes opened before the rename keep the old label in the database, so visas are named by permission."""
    return _BY_PERMISSION.get(step.assignee_permission or "", step.label)
