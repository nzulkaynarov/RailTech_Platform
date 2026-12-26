"""Company Settings service — the КП defaults + document-numbering scheme a selling
company configures once (OWNER-gated, tenant-scoped to the actor's OWN company).

Rule 8: all business logic (the OWNER-of-own-company gate, the get-or-create, the
field whitelist + FK-by-code resolution) lives here. The view is a thin wrapper that
authorizes the request only by handing the object + actor to these functions.
"""

import logging
from decimal import Decimal, InvalidOperation
from typing import Optional, Tuple

from core.contract_term import ContractExpiredAction, ContractTermRule

from ..models import Company, CompanySettings, CustomUser
from .document_profile import is_company_owner

logger = logging.getLogger(__name__)


def _margin_max() -> Decimal:
    from crm.services.quotes.pricing import MARGIN_MAX  # lazy: crm imports accounts

    return MARGIN_MAX


# Scalar fields the OWNER may flat-write. FK fields (delivery_basis / cost_currency)
# are resolved by CODE separately; `company` / timestamps are immutable.
_DECIMAL_FIELDS = (
    "default_vat_rate",
    "default_margin_percent",
    "min_margin_percent",
    "target_margin_percent",
    "price_rounding_step",
)
_TEXT_FIELDS = ("doc_number_prefix",)


def get_company_settings(company: Company) -> CompanySettings:
    """The company's КП-defaults + numbering settings (get-or-create via the accessor)."""
    return company.settings


def _resolve_currency(code: str):
    from master_data.models import Currency

    return Currency.objects.filter(code=(code or "").strip().upper()).first()


def _resolve_basis(code: str):
    from master_data.models import DeliveryBasis

    return DeliveryBasis.objects.filter(code=(code or "").strip().upper()).first()


def update_company_settings(
    user: "CustomUser", company: Company, data: dict
) -> Tuple[Optional[CompanySettings], Optional[str]]:
    """OWNER updates THEIR OWN company's КП defaults + numbering prefix.

    Returns (settings, error_code). Currencies / delivery basis are accepted as CODES
    (e.g. "USD", "FCA"); an empty string clears the FK. Numeric defaults accept null to
    clear. Refuses with NOT_COMPANY_OWNER when the actor doesn't own this company, and
    BAD_* on an unparseable value. Only whitelisted fields are written.
    """
    if not is_company_owner(user, company):
        return None, "NOT_COMPANY_OWNER"
    settings_row = get_company_settings(company)
    changed = []

    if "default_cost_currency" in data:
        code = data.get("default_cost_currency")
        if code in (None, ""):
            settings_row.default_cost_currency = None
        else:
            currency = _resolve_currency(code)
            if currency is None:
                return None, "BAD_CURRENCY"
            settings_row.default_cost_currency = currency
        changed.append("default_cost_currency")

    if "default_delivery_basis" in data:
        code = data.get("default_delivery_basis")
        if code in (None, ""):
            settings_row.default_delivery_basis = None
        else:
            basis = _resolve_basis(code)
            if basis is None:
                return None, "BAD_DELIVERY_BASIS"
            settings_row.default_delivery_basis = basis
        changed.append("default_delivery_basis")

    for field in _DECIMAL_FIELDS:
        if field in data:
            raw = data.get(field)
            if raw in (None, ""):
                if field in ("price_rounding_step", "target_margin_percent"):
                    return None, "BAD_NUMBER"  # РАСЧ-3: поля обязательные; «без округления» — 0
                setattr(settings_row, field, None)
            else:
                try:
                    number = Decimal(str(raw))
                except (InvalidOperation, ValueError):
                    return None, "BAD_NUMBER"
                if not number.is_finite():
                    return None, "BAD_NUMBER"
                if field == "price_rounding_step" and (number < 0 or number > Decimal("1000000000")):
                    return None, "BAD_NUMBER"
                if field == "target_margin_percent" and (number < 0 or number > _margin_max()):
                    return None, "BAD_NUMBER"  # та же граница, что у движка цены и PATCH margin_pct
                setattr(settings_row, field, number)
            changed.append(field)

    # `payment_terms_days` — PositiveSmallIntegerField: потолок 32767 (D2-0, Q-D20-1.1; раньше поле молча игнорировалось).
    for int_field in ("default_offer_validity_days", "default_warranty_months", "payment_terms_days"):
        if int_field in data:
            raw = data.get(int_field)
            if raw in (None, ""):
                setattr(settings_row, int_field, None)
            else:
                try:
                    number = int(raw)
                except (TypeError, ValueError):
                    return None, "BAD_NUMBER"
                if number < 0 or (int_field != "default_offer_validity_days" and number > 32767):
                    return None, "BAD_NUMBER"
                setattr(settings_row, int_field, number)
            changed.append(int_field)

    if "default_payment_terms" in data:
        settings_row.default_payment_terms = (data.get("default_payment_terms") or "").strip()[:255]
        changed.append("default_payment_terms")

    for field in _TEXT_FIELDS:
        if field in data:
            value = (data.get(field) or "").strip()[:16]
            if field == "doc_number_prefix" and value:
                # The prefix is the GLOBAL discriminator that keeps per-company document numbers
                # (ACME-КП-2026/001, ACME-ДОГ-2026/001 …) from colliding on the globally-unique
                # `number`. Two companies sharing a prefix would each mint the same string → an
                # IntegrityError 500 on the second send (audit M1). Enforce case-insensitive
                # uniqueness across companies before accepting it.
                clash = (
                    CompanySettings.objects.filter(doc_number_prefix__iexact=value)
                    .exclude(company_id=company.id)
                    .exists()
                )
                if clash:
                    return None, "DOC_PREFIX_TAKEN"
            setattr(settings_row, field, value)
            changed.append(field)

    # Сообщения клиенту по таймеру (NOTIFY-2, OUT-TIMER-1; DECISIONS 2026-12-16): только `true` / `false`.
    for flag in ("remind_overdue_invoices", "notify_contract_renewal"):
        if flag in data:
            value = data.get(flag)
            if not isinstance(value, bool):
                return None, f"BAD_BOOLEAN:{flag}"
            setattr(settings_row, flag, value)
            changed.append(flag)

    # ДОК-10: правила договора по шаблону — три флага и шаблон по умолчанию на вид контрагента (только утверждённый).
    for flag in (
        "contract_auto_send",
        "contract_sign_before_send",
        "contract_deviations_allowed",
        "contract_four_eyes",
    ):
        if flag in data:
            if not isinstance(data.get(flag), bool):
                return None, f"BAD_BOOLEAN:{flag}"
            setattr(settings_row, flag, data[flag])
            changed.append(flag)
    for field, kind in (
        ("default_client_contract_template", "client"),
        ("default_partner_contract_template", "partner"),
    ):
        if field in data:
            raw = data.get(field)
            if raw in (None, ""):
                setattr(settings_row, field, None)
            else:
                from documents.models.documents import DocumentTemplate, TemplateApproval

                found = DocumentTemplate.objects.filter(
                    pk=raw if isinstance(raw, int) else 0,
                    company=company,
                    kind__code="CONTRACT",
                    approval_status=TemplateApproval.APPROVED,
                    is_active=True,
                    counterparty_kind=kind,
                ).first()
                if found is None:
                    return None, "BAD_CONTRACT_TEMPLATE"
                setattr(settings_row, field, found)
            changed.append(field)

    # РЕЗ-1: резолюция директора перед расчётом — always | never.
    if "request_resolution" in data:
        if data.get("request_resolution") not in ("always", "never"):
            return None, "BAD_REQUEST_RESOLUTION"
        settings_row.request_resolution = data["request_resolution"]
        changed.append("request_resolution")
    # ДС-1: срок договора — правило, продление, дни, граница декабря, что делать после окончания.
    for field, choices in (
        ("contract_term_rule", ContractTermRule.values),
        ("contract_expired_action", ContractExpiredAction.values),
    ):
        if field in data:
            if data.get(field) not in choices:
                return None, "BAD_CHOICE"
            setattr(settings_row, field, data[field])
            changed.append(field)
    for flag in ("contract_auto_renew", "contract_foreign_by_agreement"):
        if flag in data:
            if not isinstance(data.get(flag), bool):
                return None, f"BAD_BOOLEAN:{flag}"
            setattr(settings_row, flag, data[flag])
            changed.append(flag)
    if "contract_gating_kinds" in data:
        kinds = data.get("contract_gating_kinds")
        if not isinstance(kinds, list) or any(k not in ("partner", "supply", "services") for k in kinds):
            return None, "BAD_CHOICE"
        settings_row.contract_gating_kinds = sorted(set(kinds))
        changed.append("contract_gating_kinds")
    if "partner_base_roles" in data:
        roles = data.get("partner_base_roles")
        if not isinstance(roles, list) or any(r not in ("partnership", "nda", "offer") for r in roles):
            return None, "BAD_CHOICE"
        settings_row.partner_base_roles = sorted(set(roles), key=("partnership", "nda", "offer").index)
        changed.append("partner_base_roles")
    for field, low, high in (
        ("contract_notice_days", 0, 365),
        ("contract_next_year_from_day", 1, 31),
        ("contract_remind_first_days", 1, 365),
        ("contract_remind_last_days", 1, 365),
        ("contract_foreign_remind_days", 1, 365),
    ):
        if field in data:
            value = data.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                return None, "BAD_NUMBER"
            setattr(settings_row, field, value)
            changed.append(field)

    # Политики каталога (M1-ERP-07): видимость цен по умолчанию и порог публикации.
    if "catalog_price_visibility" in data:
        from catalog.constants import PriceVisibility

        visibility = data.get("catalog_price_visibility")
        if visibility not in PriceVisibility.values:
            return None, "BAD_PRICE_VISIBILITY"
        settings_row.catalog_price_visibility = visibility
        changed.append("catalog_price_visibility")

    if "catalog_publish_threshold" in data:
        try:
            threshold = int(data.get("catalog_publish_threshold"))
        except (TypeError, ValueError):
            return None, "BAD_NUMBER"
        if not 1 <= threshold <= 100:
            return None, "BAD_PUBLISH_THRESHOLD"
        settings_row.catalog_publish_threshold = threshold
        changed.append("catalog_publish_threshold")

    # X-16: обязательные коды для публикации карточки — только `true` / `false`.
    for flag in ("catalog_require_mxik", "catalog_require_hs_imported"):
        if flag in data:
            if not isinstance(data.get(flag), bool):
                return None, f"BAD_BOOLEAN:{flag}"
            setattr(settings_row, flag, data[flag])
            changed.append(flag)

    # Политика курса валют (M1-ERP-09): допустимый возраст курса ЦБ РУз (1..90 дней).
    if "fx_rate_max_age_days" in data:
        try:
            max_age = int(data.get("fx_rate_max_age_days"))
        except (TypeError, ValueError):
            return None, "BAD_NUMBER"
        if not 1 <= max_age <= 90:
            return None, "BAD_FX_RATE_MAX_AGE_DAYS"
        settings_row.fx_rate_max_age_days = max_age
        changed.append("fx_rate_max_age_days")

    # Сроки (задача «Н3c», 2026-11-13): подтверждение и окончание цен партнёров, пауза напоминаний об акте.
    for field, low, high in (
        ("offer_confirm_days", 1, 365),
        ("offer_expiring_days", 1, 90),
        ("act_reminder_hours", 1, 720),
    ):
        if field in data:
            try:
                number = int(data.get(field))
            except (TypeError, ValueError):
                return None, "BAD_NUMBER"
            if not low <= number <= high:
                return None, "BAD_NUMBER"
            setattr(settings_row, field, number)
            changed.append(field)

    if changed:
        settings_row.save(update_fields=[*changed, "updated_at"])
    return settings_row, None
