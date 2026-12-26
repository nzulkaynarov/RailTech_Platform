"""КП visibility, permission gates and public-link reachability.

Read-side / gate helpers split out of the monolithic ``crm/services/quotes.py``
(ARCH refactor): the company-defaults pre-fill, the send-permission gate, the approval-queue
query and the public no-login link gate. (Every КП belongs to the own company, so there is no
per-seller visibility scope — removed in M1-ERP-02 wave 3.) Depends only on the leaf ``_shared`` helpers.
"""

from decimal import Decimal
from typing import Optional

from accounts.models import Company
from core.currency import BASE_CURRENCY
from crm.constants import QuoteStatusCode
from crm.models import Quote

from ._shared import _quote_owner_company_id


def apply_company_quote_defaults(quote: Quote, company: Optional[Company]) -> Quote:
    """Pre-fill a freshly-CREATED КП from the seller company's CompanySettings.

    Only fills fields the company has actually configured (non-None), and ONLY on a
    brand-new quote — never overwrites a value already set on the quote. Applied to:
    delivery_basis, quote cost_currency_default, vat_rate, margin_percent and
    valid_until (= today + default_offer_validity_days) and payment_terms. No-op when the company has no
    settings configured. Reads settings via a plain filter (no write on read).
    """
    # Every client КП is denominated in the national currency (UZS): the cost engine
    # converts each line (USD/EUR/…) to UZS, so subtotal/vat/total are stored in UZS.
    # Persist quote_currency=UZS so the value is EXPLICIT end-to-end (buyer view, PDF and
    # builder otherwise fall back to a guessed 'UZS'). Best-effort — skip silently if the
    # UZS lookup row isn't present (Currency is a lookup, not guaranteed on every env).
    if quote.quote_currency_id is None:
        from master_data.models import Currency

        uzs = Currency.objects.filter(code=BASE_CURRENCY).first()
        if uzs is not None:
            quote.quote_currency_id = uzs.id
            quote.save(update_fields=["quote_currency", "updated_at"])

    if company is None:
        return quote
    from datetime import timedelta

    from django.utils import timezone

    settings_row = company.settings  # строка настроек создаётся с умолчаниями (РАСЧ-1: наценка по умолчанию)
    if settings_row is None:
        return quote

    changed = []
    if settings_row.default_delivery_basis_id and quote.delivery_basis_id is None:
        quote.delivery_basis_id = settings_row.default_delivery_basis_id
        changed.append("delivery_basis")
    if settings_row.default_cost_currency_id and quote.cost_currency_default_id is None:
        quote.cost_currency_default_id = settings_row.default_cost_currency_id
        changed.append("cost_currency_default")
    # vat_rate / margin_percent have non-null model defaults; only override when the
    # quote still carries the bare model default AND the company configured a value.
    # «Не задано» = значение поля по умолчанию из модели, а не литерал ставки в коде (аудит, задача «Н3b»).
    if settings_row.default_vat_rate is not None and quote.vat_rate == type(quote)._meta.get_field("vat_rate").default:
        quote.vat_rate = settings_row.default_vat_rate
        changed.append("vat_rate")
    if settings_row.default_margin_percent is not None and quote.margin_percent == Decimal("0"):
        quote.margin_percent = settings_row.default_margin_percent
        changed.append("margin_percent")
    if settings_row.default_offer_validity_days is not None and quote.valid_until is None:
        quote.valid_until = timezone.localdate() + timedelta(days=settings_row.default_offer_validity_days)
        changed.append("valid_until")
    if settings_row.default_payment_terms and not quote.payment_terms:
        quote.payment_terms = settings_row.default_payment_terms
        changed.append("payment_terms")

    if changed:
        quote.save(update_fields=[*changed, "updated_at"])
    return quote


def reapply_company_defaults(quote: Quote, company: Optional[Company]) -> list:
    """Re-pull the CURRENT company defaults into an EXISTING КП, OVERWRITING the six
    default-backed fields (Odoo «Update Prices» / Salesforce CPQ «Recalculate» pattern).

    Unlike ``apply_company_quote_defaults`` — a create-time *fill-empties* helper whose
    guards make it a no-op on an already-configured КП — this is an explicit, user-triggered
    OVERWRITE so a seller who changed their CompanySettings after the КП was built can refresh
    it on demand. It touches ONLY: delivery_basis, cost_currency_default, vat_rate,
    margin_percent, valid_until (= today + default_offer_validity_days) and payment_terms. It never touches
    the locked presentation currency (quote_currency = UZS) or the manual FX overrides, and it
    only writes a field when the company has that default configured AND the КП's current value
    differs (so a no-diff reapply is a genuine no-op and reports nothing changed).

    Returns the list of field codes actually changed (for the caller's UI summary). The
    unfrozen/DRAFT gate + the recalc afterwards are the CALLER's responsibility (mirrors the
    ``perform_update`` chain — vat_rate/margin move the totals).
    """
    if company is None:
        return []
    from datetime import timedelta

    from django.utils import timezone

    from accounts.models import CompanySettings

    settings_row = CompanySettings.objects.filter(company=company).first()
    if settings_row is None:
        return []

    changed = []
    if settings_row.default_delivery_basis_id and quote.delivery_basis_id != settings_row.default_delivery_basis_id:
        quote.delivery_basis_id = settings_row.default_delivery_basis_id
        changed.append("delivery_basis")
    if (
        settings_row.default_cost_currency_id
        and quote.cost_currency_default_id != settings_row.default_cost_currency_id
    ):
        quote.cost_currency_default_id = settings_row.default_cost_currency_id
        changed.append("cost_currency_default")
    if settings_row.default_vat_rate is not None and quote.vat_rate != settings_row.default_vat_rate:
        quote.vat_rate = settings_row.default_vat_rate
        changed.append("vat_rate")
    if settings_row.default_margin_percent is not None and quote.margin_percent != settings_row.default_margin_percent:
        quote.margin_percent = settings_row.default_margin_percent
        changed.append("margin_percent")
    if settings_row.default_offer_validity_days is not None:
        new_valid_until = timezone.localdate() + timedelta(days=settings_row.default_offer_validity_days)
        if quote.valid_until != new_valid_until:
            quote.valid_until = new_valid_until
            changed.append("valid_until")
    if settings_row.default_payment_terms and quote.payment_terms != settings_row.default_payment_terms:
        quote.payment_terms = settings_row.default_payment_terms
        changed.append("payment_terms")

    if changed:
        quote.save(update_fields=[*changed, "updated_at"])
    return changed


def compute_default_valid_until(company: Optional[Company]):
    """The КП validity date derived from the company's ``default_offer_validity_days`` (Odoo
    Default Validity), or ``None`` when the company left it unconfigured. PURE — no writes.

    Used on SEND to populate a still-empty ``valid_until`` so every sent КП carries an expiry
    (the create-time pre-fill in ``apply_company_quote_defaults`` may not have run, or the
    setting was added after the КП was created). No hardcoded fallback: an unconfigured company
    yields ``None`` and the КП stays open-ended (today's public-link behaviour)."""
    if company is None:
        return None
    from datetime import timedelta

    from django.utils import timezone

    from accounts.models import CompanySettings

    settings_row = CompanySettings.objects.filter(company=company).first()
    if settings_row is None or settings_row.default_offer_validity_days is None:
        return None
    return timezone.localdate() + timedelta(days=settings_row.default_offer_validity_days)


def fill_revision_terms(quote: Quote, company: Optional[Company]) -> list[str]:
    """Новая редакция КП (копия после «Отозвать и исправить», повторная отправка после возврата директора): условия
    оплаты и «действует до» — из настроек компании. ТОЛЬКО эти два поля: цены, НДС, наценка, базис и валюта остаются как у
    прежней редакции (инвариант QUOTE-REVISE-PRICE: версия 2 начинается с тех же цен). Условия оплаты, введённые вручную,
    остаются; пустые берутся из настроек; срок «действует до» пустой или в прошлом заменяется сроком по умолчанию.
    Нет настройки — поле не трогается (ничего не выдумываем). Возвращает имена изменённых полей; сохраняет вызывающий.
    """
    from django.utils import timezone

    settings_row = company.settings if company is not None else None
    if settings_row is None:
        return []
    changed: list[str] = []
    if settings_row.default_payment_terms and not (quote.payment_terms or "").strip():
        quote.payment_terms = settings_row.default_payment_terms
        changed.append("payment_terms")
    default_until = compute_default_valid_until(company)
    if default_until is not None and (quote.valid_until is None or quote.valid_until < timezone.localdate()):
        quote.valid_until = default_until
        changed.append("valid_until")
    return changed


def can_send_quote_to_client(actor, quote) -> bool:
    """Who may push an internally-approved КП out to the client.

    A member of the КП-owning company (the preparer's company that ran the approval chain) who holds the
    quote.send permission by role. The superuser is not an exception (RESP-3: no administrator in the object
    rules, the same rule as «who acts on the request»). Mirrors
    ADR-0002: the seller team builds AND sends its own quotes; sending is no longer
    platform-admin-only. The READY_TO_SEND status guard stays in send_to_client.

    M1-ERP-05: право роли `quote.send` (объединение ролей сотрудника), без выводов из должности
    или флага `can_sell`.

    B-008 (решение архитектора 2026-10-27, W16-D1-2) — объектная проверка: `quote.send` из раздела «Клиенты» Платформы
    есть у каждого менеджера, поэтому отправляет КП менеджер СВОЕЙ заявки (`deal.manager`, передаётся из CRM при
    «Создать заявку»), а чужое — только тот, у кого есть и `quote.review` (директор и роль с «КП на одобрение» full,
    `eds.drafts`; прежние роли ERP «Расчёт» и «Руководитель» — тоже).
    """
    from accounts.services.permissions import member_holds_by_role

    company_id = _quote_owner_company_id(quote)
    if not company_id:
        return False
    if not member_holds_by_role(actor, company_id, "quote.send"):
        return False
    deal = getattr(quote, "deal", None)
    if deal is not None and deal.manager_id is not None and deal.manager_id == getattr(actor, "pk", None):
        return True
    return member_holds_by_role(actor, company_id, "quote.review")


def quote_senders(quote) -> list[dict]:
    """WAY-TAILS-1: who may send THIS quote — the holders of `quote.send` that `can_send_quote_to_client` accepts (the
    rule itself, no copy of it). Nobody — those who can assign the right (`assign: true`), never an empty answer."""
    from accounts.models import CustomUser
    from crm.services import zone_access

    holders = CustomUser.objects.filter(pk__in=zone_access.holder_ids("quote.send")).order_by(
        "first_name", "last_name", "email"
    )
    senders = [user for user in holders if can_send_quote_to_client(user, quote)]
    if senders:
        return zone_access.people(senders)
    return zone_access.people(zone_access.assigners(), assign=True)


def can_duplicate_quote(actor, quote) -> bool:
    """Who may deep-copy a КП into a new DRAFT version (Odoo «Duplicate»).

    Duplicating BUILDS a new draft КП, so it is gated exactly like building — the superuser
    (platform escalation), or a member of the КП-owning company (the preparer's seller company)
    holding the ``quote.build`` CompanyRole permission. ``member_has_permission`` scopes to that
    owning company, which is the IDOR guard: a member of a different company is not a member of
    the owning company → denied. A platform-admin VIEWER (SystemRole.ADMIN, no membership) is likewise
    denied — creating a КП is a business action they must not perform (ADMIN_VIEWER_CANNOT_ACT).
    """
    from accounts.services.permissions import member_has_permission

    if getattr(actor, "is_superuser", False):
        return True
    company_id = _quote_owner_company_id(quote)
    if not company_id:
        return False
    return member_has_permission(actor, company_id, "quote.build")


def approval_queue_for(user):
    """КП, ждущие визы ЭТОГО пользователя: PENDING_APPROVAL, PENDING-шаг текущей стадии (наименьший order) в его
    компании, и он вправе его закрыть (виза расчёта — назначенный исполнитель). Одобрение директором — очередь
    маршрутов EDS, не здесь (EDS-03)."""
    from crm.models import QuoteApprovalStep
    from crm.models.approvals import StepParticipation, StepStatus
    from crm.services.approvals import may_act_on_step

    company_ids = set(user.memberships.filter(is_active=True).values_list("company_id", flat=True))
    if not company_ids:
        return Quote.objects.none()

    steps = (
        QuoteApprovalStep.objects.filter(
            status=StepStatus.PENDING, quote__status__code=QuoteStatusCode.PENDING_APPROVAL
        )
        .exclude(participation=StepParticipation.INFORMED)
        .select_related("quote", "quote__status", "quote__seller_company", "quote__prepared_by", "approver")
        .order_by("quote_id", "order")
    )
    active_order_by_quote: dict = {}
    actionable_quote_ids: set = set()
    for step in steps:
        quote = step.quote
        company_id = _quote_owner_company_id(quote)
        if company_id not in company_ids:
            continue
        # steps are ordered by order asc → the first seen for a quote is its active (min) order
        active = active_order_by_quote.setdefault(quote.id, step.order)
        if step.order != active:
            continue
        if may_act_on_step(step, user, company_id):
            actionable_quote_ids.add(quote.id)
    return (
        Quote.objects.filter(id__in=actionable_quote_ids)
        .select_related("deal", "deal__company", "status", "prepared_by")
        .order_by("-updated_at")
    )


# EXPIRED is a seeded QuoteStatus row (see the seed migration) but not a QuoteStatusCode
# workflow member — the expire_stale_quotes beat task keys on the same string literal.
_EXPIRED_STATUS_CODE = "EXPIRED"


def public_quote_gate(quote) -> Optional[str]:
    """Decide whether a КП is reachable via its PUBLIC (no-login) token link.

    Audit #17: the emailed public link had no TTL/revoke — it lived forever and ignored
    the КП's own validity. This is the single reachability gate the PublicQuoteView calls.
    Returns an error CODE (mapped to 404/410 by the view) or None when the link is live.

    Order matters: an unknown / not-yet-sent token is indistinguishable (404 NOT_FOUND, no
    info leak); a revoked or lapsed link is a definite 410 GONE.
    """
    from django.utils import timezone

    # Only a real, already-sent (frozen) КП was ever given a token. DRAFTs have none.
    if quote is None or quote.frozen_at is None:
        return "NOT_FOUND"
    if quote.public_token_revoked:
        return "QUOTE_LINK_REVOKED"
    # КП explicitly moved to EXPIRED (by the daily expire_stale_quotes task) → link is dead.
    if quote.status and quote.status.code == _EXPIRED_STATUS_CODE:
        return "QUOTE_LINK_EXPIRED"
    now = timezone.now()
    # valid_until is the КП's own validity date; a passed date closes the public link too.
    if quote.valid_until and quote.valid_until < timezone.localdate(now):
        return "QUOTE_LINK_EXPIRED"
    # Optional token-specific TTL (independent of valid_until); NULL = no separate TTL.
    if quote.public_token_expires_at and quote.public_token_expires_at < now:
        return "QUOTE_LINK_EXPIRED"
    return None
