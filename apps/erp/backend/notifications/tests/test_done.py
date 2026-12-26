"""КОЛОКОЛ-3: строка колокольчика уходит, когда причина снята; пока причина есть — остаётся; подписал сам автор — строки нет."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from integration.models import CommercialSigningRequest as Request
from rest_framework.test import APIClient
from sales.models import DeliveryLine, DeliveryLineStatus

from crm.models import Deal, DealStage, Invoice, InvoiceStatus, QuoteItem
from crm.services import outbox
from crm.tests.test_calc import _api, _priced, _url, world  # noqa: F401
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


def _calc_rows(world):  # noqa: F811
    return {u: Notification.objects.get(user=world[u], event_code="deal.calc_assigned") for u in ("supply", "engineer")}


def test_calc_row_stays_when_the_deal_was_not_in_calculation_at_assignment(world):  # noqa: F811
    """Пересчёт по новому письму при сделке на «КП отправлено»: стадия не меняется, расчёт не сделан — строка ждёт."""
    import uuid
    from datetime import date, datetime, timezone

    from crm.services import calc_tasks

    other = Deal.objects.create(
        title="Пересчёт", company=world["deal"].company, stage=DealStage.objects.get(code="QUOTE_SENT")
    )
    calc_tasks.apply_resolution(
        other,
        eds_letter_id=uuid.UUID("0b1f5c0e-9a51-4c43-8a0e-3c1f0a2d5e77"),
        letter_number="ВХ-205/26",
        letter_subject="Пересчёт",
        text="Пересчитать",
        due=date(2026, 11, 30),
        min_margin_pct=None,
        decided_by_crm_user_id=3,
        decided_by_name="Директор",
        decided_at=datetime(2026, 11, 29, 6, 30, tzinfo=timezone.utc),
        assignees=[calc_tasks.Assignment(11, "goods")],
    )
    row = Notification.objects.get(user=world["supply"], deal=other, event_code="deal.calc_assigned")
    assert row.event_params["calc_open"] is False
    assert done.reconcile(world["supply"]) == 0 and _unread(
        row
    ), "стадия при назначении не «Расчёт» — строку не снимаем"
    # старая строка без признака: тот же ответ по записи журнала «стадия не изменена резолюцией»
    row.event_params = {k: v for k, v in row.event_params.items() if k != "calc_open"}
    row.save(update_fields=["event_params"])
    assert done.reconcile(world["supply"]) == 0 and _unread(row)


def test_calc_row_leaves_on_visas_and_on_ready_not_on_sending_the_quote(world):  # noqa: F811
    goods_id, service_id = _priced(world)
    rows = _calc_rows(world)
    assert done.reconcile(world["supply"]) == 0 and done.reconcile(world["engineer"]) == 0, "расчёт идёт"
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert done.reconcile(world["supply"]) == 1 and not _unread(rows["supply"]), "визы зоны снабженца стоят"
    assert _unread(rows["engineer"]), "виза услуг ещё не стоит"
    assert _api(world["engineer"]).post(_url(world, f"lines/{service_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, "ready/")).status_code == 200
    world["deal"].refresh_from_db()
    assert world["deal"].stage.code == "CALCULATING", "КП директору, клиенту не отправлено"
    assert done.reconcile(world["engineer"]) == 1 and not _unread(rows["engineer"])


def test_calc_row_stays_while_a_visa_is_withdrawn(world):  # noqa: F811
    goods_id, _ = _priced(world)
    row = _calc_rows(world)["supply"]
    _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/"))
    _api(world["supply"]).patch(
        _url(world, f"lines/{goods_id}/"), {"quantity": 3}, format="json"
    )  # правка снимает визу
    assert done.reconcile(world["supply"]) == 0 and _unread(row)


def test_partner_shipment_row_leaves_when_the_order_is_received_or_cancelled(
    lookups, deal, seller_company  # noqa: F811
):  # noqa: F811
    from supply.models import OrderStatus, SupplierOrder

    user = _seller(seller_company, "po@seller.test")
    order = SupplierOrder.objects.create(
        supplier=seller_company, number="PO-B3-1", number_year=2026, number_seq=1, status=OrderStatus.CONFIRMED
    )
    row = _row(user, deal, "supplier_order.partner_shipped", number=order.number)
    unknown = _row(user, deal, "supplier_order.partner_shipped", number="PO-NONE")  # заказа нет: причину не снимаем
    assert done.reconcile(user) == 0 and _unread(row), "заказ ещё в пути — ждёт приёмки"
    for status in (OrderStatus.RECEIVED, OrderStatus.CANCELLED):
        Notification.objects.filter(pk=row.pk).update(is_read=False)
        SupplierOrder.objects.filter(pk=order.pk).update(status=status)
        assert done.reconcile(user) == 1 and not _unread(row), status
    assert _unread(unknown)


def test_shipment_row_leaves_only_when_the_dispute_is_lifted(lookups, deal, seller_company):  # noqa: F811
    from sales.models import Fulfillment, FulfillmentStatus

    user = _seller(seller_company, "ful@seller.test")
    fulfillment = Fulfillment.objects.create(deal=deal, status=FulfillmentStatus.objects.get(code="DISPUTED"))
    disputed = _row(user, deal, "fulfillment.status_changed", status_code="DISPUTED")
    shipped = _row(user, deal, "fulfillment.status_changed", status_code="SHIPPED")
    accepted = _row(user, deal, "fulfillment.status_changed", status_code="ACCEPTED")
    assert done.reconcile(user) == 0 and _unread(disputed), "спор идёт — ждёт"
    fulfillment.status = FulfillmentStatus.objects.get(code="ACCEPTED")
    fulfillment.save(update_fields=["status"])
    assert done.reconcile(user) == 1 and not _unread(disputed)
    assert _unread(shipped) and _unread(accepted), "«Отгружен» и «Принят» — сообщения, сверка их не трогает"


def _resolve_again(world):  # noqa: F811
    """Новое письмо по сделке, что уже в расчёте и с КП: КП существовало до назначения."""
    import uuid
    from datetime import date, datetime, timezone

    from crm.services import calc_tasks

    calc_tasks.apply_resolution(
        world["deal"],
        eds_letter_id=uuid.UUID("0b1f5c0e-9a51-4c43-8a0e-3c1f0a2d5e99"),
        letter_number="ВХ-300/26",
        letter_subject="Пересчёт",
        text="Пересчитать",
        due=date(2026, 12, 5),
        min_margin_pct=None,
        decided_by_crm_user_id=3,
        decided_by_name="Директор",
        decided_at=datetime(2026, 11, 30, 6, 30, tzinfo=timezone.utc),
        assignees=[calc_tasks.Assignment(11, "goods"), calc_tasks.Assignment(12, "services")],
    )
    return {
        u: Notification.objects.filter(user=world[u], event_code="deal.calc_assigned").order_by("-pk").first()
        for u in ("supply", "engineer")
    }


def test_calc_row_leaves_on_visas_and_ready_when_the_quote_existed_before_the_assignment(world):  # noqa: F811
    goods_id, service_id = _priced(world)
    rows = _resolve_again(world)
    assert done.reconcile(world["supply"]) == 0 and done.reconcile(world["engineer"]) == 0, "старые визы не в счёт"
    assert _api(world["supply"]).post(_url(world, f"lines/{goods_id}/visa/")).status_code == 200
    assert done.reconcile(world["supply"]) == 2 and not _unread(rows["supply"]), "визы зоны на месте (и старая строка)"
    assert _unread(rows["engineer"])
    assert _api(world["engineer"]).post(_url(world, f"lines/{service_id}/visa/")).status_code == 200
    assert _api(world["engineer"]).post(_url(world, "ready/")).status_code == 200
    world["deal"].refresh_from_db()
    assert world["deal"].stage.code == "CALCULATING"
    assert done.reconcile(world["engineer"]) == 2 and not _unread(rows["engineer"])


def test_calc_row_leaves_on_ready_alone_when_the_quote_existed_before_the_assignment(world):  # noqa: F811
    goods_id, service_id = _priced(world)
    api_s, api_e = _api(world["supply"]), _api(world["engineer"])
    rows = _resolve_again(world)
    api_s.post(_url(world, f"lines/{goods_id}/visa/"))
    api_e.post(_url(world, f"lines/{service_id}/visa/"))
    assert api_e.post(_url(world, "ready/")).status_code == 200
    assert done.reconcile(world["supply"]) == 2 and not _unread(rows["supply"])
    assert done.reconcile(world["engineer"]) == 2 and not _unread(rows["engineer"])


def test_calc_row_leaves_on_ready_when_quote_and_visas_were_before_the_assignment(world):  # noqa: F811
    """КП и визы были до назначения, после назначения «Расчёт готов» без новых виз: строки закрыты (журнал КП)."""
    from crm.models import ActivityLog

    goods_id, service_id = _priced(world)
    api_s, api_e = _api(world["supply"]), _api(world["engineer"])
    api_s.post(_url(world, f"lines/{goods_id}/visa/"))
    api_e.post(_url(world, f"lines/{service_id}/visa/"))
    rows = _resolve_again(world)
    assert api_e.post(_url(world, "ready/")).status_code == 200
    assert not ActivityLog.objects.filter(event_code="quote.submitted_for_review").exists()
    assert ActivityLog.objects.filter(event_code="quote.sent_to_director").exists()
    world["deal"].refresh_from_db()
    assert world["deal"].stage.code == "CALCULATING"
    assert done.reconcile(world["supply"]) >= 1 and not _unread(rows["supply"])
    assert done.reconcile(world["engineer"]) >= 1 and not _unread(rows["engineer"])


def test_calc_row_leaves_on_ready_when_the_executor_zone_has_no_lines(world):  # noqa: F811
    """У исполнителя в КП нет строк своей зоны: строка закрывается, когда расчёт готов (КП ушло директору)."""
    goods_id, service_id = _priced(world)
    QuoteItem.objects.filter(pk=goods_id).delete()  # зона снабженца пуста
    api_e = _api(world["engineer"])
    api_e.post(_url(world, f"lines/{service_id}/visa/"))
    rows = _resolve_again(world)
    assert done.reconcile(world["supply"]) == 0 and _unread(rows["supply"]), "расчёт не готов — ждёт"
    assert api_e.post(_url(world, "ready/")).status_code == 200
    assert done.reconcile(world["supply"]) >= 1 and not _unread(rows["supply"])


def test_signature_request_leaves_once_our_side_has_signed(lookups, deal, seller_company):  # noqa: F811
    user = _seller(seller_company, "director@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=user))
    row = _row(user, deal, "contract.signature_required", number=contract.number)
    assert done.reconcile(user) == 0 and _unread(row), "our signature is still awaited"
    contract.manager_signed_at = timezone.now()
    contract.save(update_fields=["manager_signed_at"])
    assert done.reconcile(user) == 1 and not _unread(row)


@pytest.mark.parametrize(("signed", "asked"), [(True, 0), (False, 1)])
def test_who_has_signed_is_not_asked_when_the_contract_goes_to_the_client(
    lookups, deal, seller_company, signed, asked  # noqa: F811
):
    from crm.services.contracts import _notify_contract_pending

    user = _seller(seller_company, "director2@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=user))
    if signed:
        contract.manager_signed_at = timezone.now()
        contract.save(update_fields=["manager_signed_at"])
    with (
        outbox.permit("contract", contract.pk),
        patch("portal.services.notice_sources.contract_sent"),
        patch("crm.services.document_letters.email_document"),
    ):
        _notify_contract_pending(contract)
    assert Notification.objects.filter(user=user, event_code="contract.signature_required").count() == asked


@pytest.mark.parametrize("code", ["invoice.draft_created", "deal.calc_assigned"])
def test_a_lost_deal_closes_the_rows_the_project_step_no_longer_closes(
    lookups, deal, seller_company, code  # noqa: F811
):
    """CLAIM-LATE-2: the BFF leaves a row with a done-rule open on any project step, so the rule closes it here."""
    user = _seller(seller_company, "lost@seller.test")
    row = _row(user, deal, code, deal_id=deal.pk, number="INV-NONE")
    assert done.reconcile(user) == 0 and _unread(row)
    assert done.open_work(row, done.ClaimAnswer()) is True
    deal.stage = DealStage.objects.get(code="CLOSED_LOST")
    deal.save(update_fields=["stage"])
    assert done.reconcile(user) == 1 and not _unread(row)


def test_a_row_without_a_rule_of_its_own_says_so(lookups, deal, seller_company):  # noqa: F811
    user = _seller(seller_company, "mail@seller.test")
    assert done.open_work(_row(user, deal, "act.email_failed"), done.ClaimAnswer()) is None
    assert (
        done.open_work(_row(user, deal, "fulfillment.status_changed", status_code="DELIVERED"), done.ClaimAnswer())
        is None
    )
