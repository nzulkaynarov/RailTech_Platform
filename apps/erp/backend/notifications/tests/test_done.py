"""КОЛОКОЛ-3: строка колокольчика уходит, когда причина снята; пока причина есть — остаётся; подписал сам автор — строки нет."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from integration.models import CommercialSigningRequest as Request
from rest_framework.test import APIClient
from sales.models import DeliveryLine, DeliveryLineStatus

from crm.models import DealStage, Invoice, InvoiceStatus, QuoteItem
from crm.tests.test_commercial_signing import _contract, _pending, _seller, _signed
from crm.tests.test_permission_guards import _sent_quote, buyer_company, deal, lookups, seller_company  # noqa: F401
from notifications import done
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def _row(user, deal, code, **params):  # noqa: F811
    return Notification.objects.create(
        user=user, deal=deal, title=code, message="", event_code=code, event_params=params
    )


def _unread(row) -> bool:
    row.refresh_from_db()
    return not row.is_read


def test_calc_assignment_leaves_when_the_calculation_is_done(lookups, deal, seller_company):  # noqa: F811
    user = _seller(seller_company, "calc@seller.test")
    row = _row(user, deal, "deal.calc_assigned", deal_id=deal.pk)
    assert done.reconcile(user) == 0 and _unread(row), "расчёт идёт — задание ждёт"
    deal.stage = DealStage.objects.get(code="QUOTE_SENT")
    deal.save(update_fields=["stage"])
    assert done.reconcile(user) == 1 and not _unread(row)


def test_draft_invoice_row_leaves_when_the_invoice_is_issued(lookups, deal, seller_company):  # noqa: F811
    user = _seller(seller_company, "acc@seller.test")
    invoice = Invoice.objects.create(
        deal=deal,
        contract=_contract(deal, _sent_quote(deal, prepared_by=user)),
        number="INV-B3-1",
        status=InvoiceStatus.objects.get(code="DRAFT"),
        subtotal_excl_vat=Decimal("100"),
        vat_amount=Decimal("12"),
        total_incl_vat=Decimal("112"),
    )
    row = _row(user, deal, "invoice.draft_created", number=invoice.number)
    assert done.reconcile(user) == 0 and _unread(row), "черновик не выставлен — ждёт"
    invoice.status = InvoiceStatus.objects.get(code="ISSUED")
    invoice.save(update_fields=["status"])
    assert done.reconcile(user) == 1 and not _unread(row)


def test_dispute_row_leaves_when_the_claim_is_settled(lookups, deal, seller_company):  # noqa: F811
    user = _seller(seller_company, "mgr@seller.test")
    item = QuoteItem.objects.create(
        quote=_sent_quote(deal, prepared_by=user),
        imported_raw_name="Контактор",
        quantity=1,
        frozen_base_price=Decimal("5"),
    )
    line = DeliveryLine.objects.create(
        deal=deal, quote_item=item, line_no=1, title="Контактор", status=DeliveryLineStatus.DISPUTED
    )
    row = _row(user, deal, "delivery.line_disputed", line_no=1)
    other = _row(user, deal, "delivery.line_disputed", line_no=2)  # строки 2 нет: причину не снимаем
    assert done.reconcile(user) == 0 and _unread(row)
    line.status = DeliveryLineStatus.ACCEPTED
    line.save(update_fields=["status"])
    assert done.reconcile(user) == 1 and not _unread(row) and _unread(other)


def test_only_own_unread_rows_are_touched(lookups, deal, seller_company):  # noqa: F811
    mine = _seller(seller_company, "me@seller.test")
    theirs = _seller(seller_company, "they@seller.test")
    deal.stage = DealStage.objects.get(code="QUOTE_SENT")
    deal.save(update_fields=["stage"])
    row = _row(theirs, deal, "deal.calc_assigned")
    assert done.reconcile(mine) == 0 and _unread(row)


def test_list_view_reconciles(lookups, deal, seller_company):  # noqa: F811
    user = _seller(seller_company, "view@seller.test")
    deal.stage = DealStage.objects.get(code="QUOTE_SENT")
    deal.save(update_fields=["stage"])
    row = _row(user, deal, "deal.calc_assigned")
    client = APIClient()
    client.force_authenticate(user)
    assert client.get("/api/v1/notifications/").status_code == 200
    assert not _unread(row)


@pytest.mark.parametrize(("signer_is_author", "told"), [(True, 0), (False, 1)])
def test_signed_notice_goes_only_to_somebody_else_than_the_signer(
    lookups, deal, seller_company, signer_is_author, told  # noqa: F811
):
    from integration.services.eds_inbound import apply_signing_decided

    author = _seller(seller_company, "author@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=author))
    _pending("contract", contract, author)
    data = _signed("contract", contract, "DOG-B3-0001")
    data["signer"] = {**data["signer"], "crm_user_id": author.pk + 5000 if signer_is_author else 3}
    with patch("crm.services.contracts._render_contract_pdf"):
        assert apply_signing_decided(data).applied
    assert Notification.objects.filter(user=author, title__startswith="Подписан:").count() == told
    assert Request.objects.get(object_id=contract.pk).status == "signed"
