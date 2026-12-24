"""D2-2: заказы поставщикам и приёмка (`/api/v1/stock/orders*`, `supply.services.orders`).

Нумерация ЗП-ГГГГ-NNN без пропусков; статусы черновик → отправлен → подтверждён → получен, недопустимые переходы — 409;
письмо поставщику с журналом; частичная и полная приёмка растят остаток; цены поставщика — только с `quote.view_cost_margin`
или зоной товаров; объектная проверка строк; негативные тесты прямого вызова ERP без права.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.utils import timezone
from inventory.models import Reservation, StockBalance, StockMovement
from inventory.tests.support import api, complete_order, make_deal
from supply.models import SupplierOrder, SupplierOrderLine

from notifications.emails import SIGNATURE_TEXT_CLOSE, SIGNATURE_TEXT_OPEN
from notifications.models import EmailLog, Notification

pytestmark = pytest.mark.django_db

STOCK = "/api/v1/stock/"


@pytest.fixture(autouse=True)
def locmem_mail(settings):
    """Письма — только в локальный backend почты Django: ни одной настоящей отправки."""
    channel = {
        "backend": "django.core.mail.backends.locmem.EmailBackend",
        "host": "",
        "port": 25,
        "username": "",
        "password": "",
        "use_tls": False,
        "from_email": "erp@demo.example",
    }
    settings.EMAIL_CHANNELS = {name: dict(channel) for name in ("transactional", "marketing", "system")}
    mail.outbox.clear()


def _line(product, quantity=10, **extra):
    return {"product_id": product.pk, "quantity": quantity, **extra}


def _create(world, lines=None, *, who="supply", supplier="vendor", **extra):
    body = {"supplier_id": world[supplier].pk, "lines": lines or [_line(world["rail"], 10)], **extra}
    return api(world[who]).post(f"{STOCK}orders/", body, format="json")


def _act(world, order_id, action, body=None, who="supply", *, complete=True):
    if action == "send" and complete:
        complete_order(order_id)  # СЦ-10: эти тесты проверяют путь после отправки, а не полноту заказа
    return api(world[who]).post(f"{STOCK}orders/{order_id}/{action}/", body or {}, format="json")


def _tomorrow():
    return (timezone.localdate() + timedelta(days=1)).isoformat()


def _confirmed(world, lines=None, **extra):
    order_id = _create(world, lines, **extra).json()["id"]
    assert _act(world, order_id, "send").status_code == 200
    assert _act(world, order_id, "confirm", {"expected_date": _tomorrow()}).status_code == 200
    return order_id


# ── создание, номер, состав ─────────────────────────────────────────────────────────────────────────────────────────


def test_orders_get_gapless_numbers_per_year(world):
    first = _create(world)
    assert first.status_code == 201, first.json()
    year = timezone.localdate().year
    assert first.json()["number"] == f"PO-{year}-001" and first.json()["status"] == "draft"
    assert _create(world).json()["number"] == f"PO-{year}-002"
    # откат создания номер возвращает: отказавший запрос не сжигает NNN
    assert _create(world, [_line(world["mounting"], 1)]).status_code == 400
    assert _create(world).json()["number"] == f"PO-{year}-003"
    log = first.json()["log"]
    assert [(entry["kind"], entry["by_name"]) for entry in log] == [("created", "Supply")]


def test_create_validates_supplier_lines_and_services(world):
    assert _create(world, supplier="seller").status_code == 404, "своя компания — не поставщик"
    assert _create(world, supplier="client").status_code == 404, "клиент — не поставщик"
    missing_product = api(world["supply"]).post(
        f"{STOCK}orders/", {"supplier_id": world["vendor"].pk, "lines": [{"quantity": 1}]}, format="json"
    )
    assert missing_product.status_code == 400
    assert (
        api(world["supply"])
        .post(f"{STOCK}orders/", {"supplier_id": world["vendor"].pk, "lines": []}, format="json")
        .status_code
        == 400
    )
    service = _create(world, [_line(world["mounting"], 1)])
    assert service.status_code == 400 and service.json()["detail"] == "SERVICE_NOT_STOCKED"
    assert SupplierOrder.objects.count() == 0


def test_line_with_project_link_must_belong_to_the_deal(world):
    deal, _q, (item,) = make_deal(world, [(world["rail"], 5)])
    other, _q2, _items = make_deal(world, [(world["bolt"], 1)])
    mismatch = _create(world, [_line(world["rail"], 5, deal_id=other.pk, quote_item_id=item.pk)])
    assert mismatch.status_code == 400 and mismatch.json()["detail"] == "LINE_NOT_IN_DEAL"
    ok = _create(world, [_line(world["rail"], 5, deal_id=deal.pk, quote_item_id=item.pk)])
    assert ok.status_code == 201
    deal.refresh_from_db()
    assert ok.json()["projects"] == [
        {"id": deal.pk, "number": deal.number, "client_name": "ООО Пример Логистик", "stage_code": deal.stage.code}
    ]


def test_line_for_another_product_than_the_calc_line_is_refused(world):
    """Строка заказа «болт» с привязкой к строке расчёта «стрелочный перевод»: резерв ушёл бы чужому товару."""
    deal, _q, (item,) = make_deal(world, [(world["rail"], 5)])
    mismatch = _create(world, [_line(world["bolt"], 5, deal_id=deal.pk, quote_item_id=item.pk)])
    assert mismatch.status_code == 400 and mismatch.json()["detail"] == "LINE_PRODUCT_MISMATCH"
    assert SupplierOrder.objects.count() == 0


def test_receiving_a_line_whose_product_card_was_deleted_is_refused(world):
    order_id = _confirmed(world)
    line = api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()["lines"][0]["id"]
    SupplierOrderLine.objects.filter(pk=line).update(product=None)  # карточку удалили (SET_NULL)
    refused = _act(world, order_id, "receipts", {"lines": [{"order_line_id": line, "quantity": 1}]})
    assert refused.status_code == 409 and refused.json() == {"detail": "PRODUCT_REQUIRED"}
    assert not StockBalance.objects.exists()


def test_editing_a_line_keeps_its_project_link_unless_it_is_resent(world):
    deal, _q, (item,) = make_deal(world, [(world["rail"], 5)])
    created = _create(world, [_line(world["rail"], 5, deal_id=deal.pk, quote_item_id=item.pk)]).json()
    line = created["lines"][0]["id"]
    kept = api(world["supply"]).patch(
        f"{STOCK}orders/{created['id']}/",
        {"lines": [{"id": line, "product_id": world["rail"].pk, "quantity": 4}]},
        format="json",
    )
    assert kept.status_code == 200 and kept.json()["lines"][0]["quote_item_id"] == item.pk
    assert kept.json()["lines"][0]["item"]["id"] == world["rail"].pk  # ЕД-4: позиция строкой заказа
    unlinked = api(world["supply"]).patch(
        f"{STOCK}orders/{created['id']}/",
        {
            "lines": [
                {"id": line, "product_id": world["rail"].pk, "quantity": 4, "deal_id": None, "quote_item_id": None}
            ]
        },
        format="json",
    )
    assert unlinked.json()["lines"][0]["quote_item_id"] is None and unlinked.json()["projects"] == []


def test_edit_in_draft_replaces_lines_and_keeps_prices_that_are_not_resent(world):
    created = _create(world, [_line(world["rail"], 2, unit_price="90000.00"), _line(world["bolt"], 10)])
    body = created.json()
    order_id, first, second = body["id"], body["lines"][0], body["lines"][1]
    patched = api(world["engineer"]).patch(
        f"{STOCK}orders/{order_id}/",
        {"lines": [{"id": first["id"], "product_id": world["rail"].pk, "quantity": 3}], "note": "Срочно"},
        format="json",
    )
    assert patched.status_code == 200, patched.json()
    lines = SupplierOrderLine.objects.filter(order_id=order_id)
    assert [(row.pk, row.quantity, row.unit_price) for row in lines] == [
        (first["id"], 3, Decimal("90000.00"))
    ], "цена не пересылалась — не стёрта; строка без id в теле удалена"
    assert second["id"] not in {row.pk for row in lines}
    foreign_line = _create(world).json()["lines"][0]["id"]
    foreign = api(world["supply"]).patch(
        f"{STOCK}orders/{order_id}/",
        {"lines": [{"id": foreign_line, "product_id": world["rail"].pk, "quantity": 1}]},
        format="json",
    )
    assert foreign.status_code == 404, "строка чужого заказа не правится"


def test_supplier_prices_follow_the_price_rule(world):
    refused = _create(world, [_line(world["rail"], 1, unit_price="100.00")], who="engineer")
    assert refused.status_code == 403 and refused.json() == {"detail": "PRICES_FORBIDDEN"}
    created = _create(world, [_line(world["rail"], 4, unit_price="250.50")])
    assert created.json()["total"] == "1002.00"
    order_id = created.json()["id"]
    for who in ("engineer", "reader"):
        seen = api(world[who]).get(f"{STOCK}orders/{order_id}/").json()
        assert (
            seen["total"] is None and seen["lines"][0]["unit_price"] is None and seen["lines"][0]["line_total"] is None
        ), who
        listed = api(world[who]).get(f"{STOCK}orders/").json()["results"][0]
        assert listed["total"] is None, who
    engineer_edit = api(world["engineer"]).patch(
        f"{STOCK}orders/{order_id}/",
        {
            "lines": [
                {
                    "id": created.json()["lines"][0]["id"],
                    "product_id": world["rail"].pk,
                    "quantity": 4,
                    "unit_price": "1.00",
                }
            ]
        },
        format="json",
    )
    assert engineer_edit.status_code == 403
    assert SupplierOrderLine.objects.get(order_id=order_id).unit_price == Decimal("250.50")


# ── статусы и письмо ────────────────────────────────────────────────────────────────────────────────────────────────


def test_send_mails_the_supplier_and_writes_the_journal(world):
    order = _create(world, [_line(world["rail"], 2, unit_price="90000.00")], expected_date=_tomorrow()).json()
    sent = _act(world, order["id"], "send")
    assert sent.status_code == 200, sent.json()
    body = sent.json()
    assert body["status"] == "sent" and body["sent_to"] == "sales@vendor.example"
    assert [entry["kind"] for entry in body["log"]] == ["created", "sent"]
    (message,) = mail.outbox
    assert message.to == ["sales@vendor.example"] and order["number"] in message.subject
    assert message.reply_to == ["supply@demo.test"], "ответ поставщика придёт снабженцу"
    assert "Перевод стрелочный Р65 1/11" in message.body and "90\u00a0000,00" in message.body
    log = EmailLog.objects.get(template="supplier_order")
    # W18A-P1: письмо передано почтовому сервису CRM — «В очереди» до итога доставки
    assert log.status == "QUEUED" and log.to_emails == ["sales@vendor.example"]
    # SIG-1: подпись строит CRM по отправителю заказа; метки не попадают в журнал
    assert message.extra_headers["X-RT-Signature-Kind"] == "document"
    assert "rt-signature" not in log.body_text and "rt-signature" not in log.body_html
    assert SIGNATURE_TEXT_OPEN not in log.body_text and SIGNATURE_TEXT_CLOSE not in log.body_text


def test_supplier_mail_shows_quantity_and_money_like_screens(world):
    """СЦ-7: «20,000» и «9500000.00» в письме поставщику — теперь «20 000» и «9 500 000,00 UZS», дата — ДД.ММ.ГГГГ."""
    from notifications.tests.human_text import assert_human_text

    order = _create(
        world, [_line(world["rail"], 20000, unit_price="9500000.00")], expected_date=_tomorrow(), currency="UZS"
    ).json()
    assert _act(world, order["id"], "send").status_code == 200
    (message,) = mail.outbox
    html = message.alternatives[0][0]
    for part in (message.body, html):
        assert_human_text(part)
        assert "20\u00a0000" in part and "9\u00a0500\u00a0000,00" in part
        assert "UZS" in part
    expected = (timezone.localdate() + timedelta(days=1)).strftime("%d.%m.%Y")
    assert expected in message.body


def test_confirm_journal_shows_the_date_not_iso(world):
    from notifications.tests.human_text import assert_human_text

    order_id = _confirmed(world)
    entry = SupplierOrder.objects.get(pk=order_id).log.filter(kind="confirmed").get()
    assert_human_text(entry.detail)
    assert entry.detail == (timezone.localdate() + timedelta(days=1)).strftime("%d.%m.%Y")


def test_internal_note_stays_out_of_the_supplier_mail(world):
    """СЦ-10: в прогоне примечание «Дефицит проекта …» ушло поставщику письмом."""
    order = _create(world, note="Дефицит проекта PRJ-2026-001").json()
    assert order["note"] == "Дефицит проекта PRJ-2026-001", "сотрудник своё примечание видит"
    assert _act(world, order["id"], "send").status_code == 200
    (message,) = mail.outbox
    assert "PRJ-2026-001" not in message.body
    assert "PRJ-2026-001" not in message.alternatives[0][0]


def test_partner_comment_goes_in_the_mail_and_internal_note_does_not(world):
    """СЦ-10: комментарий партнёру — отдельное поле; оно и только оно уходит поставщику."""
    order = _create(world, note="Дефицит проекта PRJ-2026-001", partner_note="Нужна поставка до станции Сергели").json()
    assert order["note"] == "Дефицит проекта PRJ-2026-001"
    assert order["partner_note"] == "Нужна поставка до станции Сергели"
    assert _act(world, order["id"], "send").status_code == 200
    (message,) = mail.outbox
    assert "Нужна поставка до станции Сергели" in message.body
    assert "Нужна поставка до станции Сергели" in message.alternatives[0][0]
    assert "PRJ-2026-001" not in message.body


def test_partner_comment_is_fixed_once_sent(world):
    """Что получил партнёр, не меняется после отправки; внутреннее примечание правится."""
    order = _create(world, partner_note="Первая редакция").json()
    patched = api(world["supply"]).patch(f"{STOCK}orders/{order['id']}/", {"partner_note": "Черновик"}, format="json")
    assert patched.status_code == 200 and patched.json()["partner_note"] == "Черновик"
    assert _act(world, order["id"], "send").status_code == 200

    refused = api(world["supply"]).patch(f"{STOCK}orders/{order['id']}/", {"partner_note": "После"}, format="json")
    note = api(world["supply"]).patch(f"{STOCK}orders/{order['id']}/", {"note": "Своё"}, format="json")

    assert refused.status_code == 409 and refused.json()["detail"] == "ORDER_NOT_DRAFT"
    same = api(world["supply"]).patch(
        f"{STOCK}orders/{order['id']}/", {"partner_note": "Черновик", "note": "С формы"}, format="json"
    )
    assert same.status_code == 200, "тот же комментарий в теле — не правка, форма может слать все поля"
    assert note.status_code == 200 and note.json()["note"] == "Своё"
    assert SupplierOrder.objects.get(pk=order["id"]).partner_note == "Черновик"


def test_order_card_shows_the_real_mail_result_not_sent_in_advance(world):
    """0.10 (FR-12): «отправлено» — только когда почтовый сервис CRM вернул итог; без почты — причина словами."""
    from notifications import mail_bus

    order = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow()).json()
    sent = _act(world, order["id"], "send").json()
    assert sent["mail"] == {"state": "queued", "reason": None}
    log = EmailLog.objects.get(template="supplier_order")

    def result(kind, **extra):
        return {
            "requester": "erp",
            "request_key": f"erp:email_log:{log.pk}",
            "purpose": "erp_mail",
            "ref": {"kind": "supplier_order", "id": str(order["id"])},
            **extra,
        }

    mail_bus.apply_mail_result(
        mail_bus.MAIL_FAILED, result("failed", reason="smtp_not_configured", detail="", attempts=0)
    )
    detail = api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()
    assert detail["mail"] == {"state": "failed", "reason": "smtp_not_configured"}
    # тому, кто отправил заказ, — строка в колокольчике; повтор того же итога второй не добавляет
    mail_bus.apply_mail_result(
        mail_bus.MAIL_FAILED, result("failed", reason="smtp_not_configured", detail="", attempts=0)
    )
    rows = Notification.objects.filter(event_code="supplier_order.email_failed")
    assert [n.user_id for n in rows] == [SupplierOrder.objects.get(pk=order["id"]).sent_by_id]
    assert rows.get().link.startswith("/erp/stock/")
    # повторная отправка тем же письмом после настройки почты — «отправлено»
    mail_bus.apply_mail_result(mail_bus.MAIL_SENT, result("sent"))
    detail = api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()
    assert detail["mail"] == {"state": "sent", "reason": None}


def test_resend_is_offered_only_when_the_partner_mail_failed(world):
    """Б-5: «Отправить ещё раз» — действие отправленного заказа с письмом, которое не ушло; иначе повтор запрещён."""
    from notifications import mail_bus

    order = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow()).json()
    sent = _act(world, order["id"], "send").json()
    assert sent["actions"]["resend"] is False, "письмо в очереди или ушло — повтор не предлагается"
    again = _act(world, order["id"], "send")
    assert again.status_code == 409 and again.json()["detail"] == "TRANSITION_NOT_ALLOWED"

    log = EmailLog.objects.get(template="supplier_order")
    mail_bus.apply_mail_result(
        mail_bus.MAIL_FAILED,
        {
            "requester": "erp",
            "request_key": f"erp:email_log:{log.pk}",
            "purpose": "erp_mail",
            "ref": {"kind": "supplier_order", "id": str(order["id"])},
            "reason": "smtp_not_configured",
            "detail": "",
            "attempts": 0,
        },
    )
    detail = api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()
    assert detail["mail"]["state"] == "failed" and detail["actions"]["resend"] is True

    resent = _act(world, order["id"], "send")
    assert resent.status_code == 200
    body = resent.json()
    assert body["status"] == "sent", "статус не меняется: заказ уже отправлен"
    assert body["mail"] == {"state": "queued", "reason": None}, "новое письмо в очереди"
    assert body["actions"]["resend"] is False
    assert EmailLog.objects.filter(template="supplier_order").count() == 2


def test_send_needs_an_address_and_a_failed_mail_leaves_the_order_a_draft(world, monkeypatch):
    silent = _create(world, supplier="silent").json()
    refused = _act(world, silent["id"], "send")
    assert refused.status_code == 409 and refused.json() == {"detail": "SUPPLIER_EMAIL_REQUIRED"}
    override = _act(world, silent["id"], "send", {"to_email": "orders@silent.example"})
    assert override.status_code == 200 and override.json()["sent_to"] == "orders@silent.example"

    from notifications.emails import EmailDeliveryError

    def broken(*args, **kwargs):
        raise EmailDeliveryError("smtp down (test)")

    monkeypatch.setattr("notifications.emails.send_templated_email", broken)
    draft = _create(world).json()
    failed = _act(world, draft["id"], "send")
    assert failed.status_code == 409 and failed.json() == {"detail": "EMAIL_FAILED"}
    assert SupplierOrder.objects.get(pk=draft["id"]).status == "draft", "статус не сменился"


@pytest.mark.parametrize("body", [{}, {"reason": ""}, {"reason": "   \n\t "}])
def test_cancel_without_a_reason_is_refused_by_the_server(world, body):
    """ЗАКАЗ-2: причина отмены обязательна на сервере, а не только в экране; заказ остаётся как был."""
    order_id = _create(world).json()["id"]
    refused = _act(world, order_id, "cancel", body)
    assert refused.status_code == 409 and refused.json() == {"detail": "CANCEL_REASON_REQUIRED"}
    order = SupplierOrder.objects.get(pk=order_id)
    assert order.status == "draft" and order.cancelled_at is None and order.cancel_reason == ""
    ok = _act(world, order_id, "cancel", {"reason": "  нужна причина  "})
    assert ok.status_code == 200 and ok.json()["cancel_reason"] == "нужна причина"


def test_only_allowed_transitions_and_the_expected_date_gate(world):
    order_id = _create(world).json()["id"]
    for action in ("confirm",):
        assert _act(world, order_id, action).status_code == 409, "черновик нельзя подтвердить"
    assert _act(world, order_id, "receipts", {"lines": [{"order_line_id": 1, "quantity": 1}]}).status_code == 409
    assert _act(world, order_id, "send").status_code == 200
    again = _act(world, order_id, "send")
    assert again.status_code == 409 and again.json()["detail"] == "TRANSITION_NOT_ALLOWED"
    # Отправка требует дату (СЦ-10); защита подтверждения без даты — на случай, если дату стёрли после отправки.
    SupplierOrder.objects.filter(pk=order_id).update(expected_date=None)
    no_date = _act(world, order_id, "confirm")
    assert no_date.status_code == 409 and no_date.json() == {"detail": "EXPECTED_DATE_REQUIRED"}
    confirmed = _act(world, order_id, "confirm", {"expected_date": _tomorrow()})
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "confirmed"
    # ПАРТНЁР-ЗА-2: повтор с той же датой ничего не меняет, другая дата по подтверждённому — 409
    assert _act(world, order_id, "confirm", {"expected_date": _tomorrow()}).status_code == 200
    assert (
        _act(
            world, order_id, "confirm", {"expected_date": (timezone.localdate() + timedelta(days=5)).isoformat()}
        ).status_code
        == 409
    )
    cancelled = _act(world, order_id, "cancel", {"reason": "Поставщик не успевает"})
    assert cancelled.status_code == 200 and cancelled.json()["cancel_reason"] == "Поставщик не успевает"
    for action in ("send", "confirm"):
        assert _act(world, order_id, action).status_code == 409, action
    assert _act(world, order_id, "cancel", {"reason": "ещё раз"}).status_code == 409
    assert api(world["supply"]).patch(f"{STOCK}orders/{order_id}/", {"note": "x"}, format="json").status_code == 409


def test_edit_of_a_sent_order_is_limited_to_the_date_and_note(world):
    order_id = _create(world).json()["id"]
    _act(world, order_id, "send")
    lines_refused = api(world["supply"]).patch(
        f"{STOCK}orders/{order_id}/", {"lines": [_line(world["rail"], 1)]}, format="json"
    )
    assert lines_refused.status_code == 409 and lines_refused.json()["detail"] == "ORDER_NOT_DRAFT"
    ok = api(world["supply"]).patch(
        f"{STOCK}orders/{order_id}/", {"expected_date": _tomorrow(), "note": "Перенесли"}, format="json"
    )
    assert ok.status_code == 200 and ok.json()["expected_date"] == _tomorrow()


# ── приёмка ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_partial_then_full_receipt_grows_stock_and_closes_the_order(world):
    order_id = _confirmed(world, [_line(world["rail"], 10), _line(world["bolt"], 4)])
    lines = api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()["lines"]
    rail_line, bolt_line = lines[0]["id"], lines[1]["id"]

    partial = _act(
        world,
        order_id,
        "receipts",
        {"lines": [{"order_line_id": rail_line, "quantity": 6, "cell": "B-02"}], "supplier_doc": "НП-77"},
    )
    assert partial.status_code == 200, partial.json()
    body = partial.json()
    assert body["status"] == "confirmed" and body["receipt_state"] == "partial"
    assert body["receipts"][0]["supplier_doc"] == "НП-77" and body["receipts"][0]["lines"][0]["cell"] == "B-02"
    assert StockBalance.objects.get(product=world["rail"]).on_hand == 6
    assert body["actions"]["cancel"] is False, "после приёмки отменить нельзя"
    assert _act(world, order_id, "cancel", {"reason": "поздно"}).json() == {"detail": "ORDER_HAS_RECEIPTS"}

    over = _act(world, order_id, "receipts", {"lines": [{"order_line_id": rail_line, "quantity": 5}]})
    assert over.status_code == 400 and over.json() == {"detail": "QUANTITY_OUT_OF_RANGE", "max": 4}
    assert StockBalance.objects.get(product=world["rail"]).on_hand == 6, "отказ ничего не принял"

    full = _act(
        world,
        order_id,
        "receipts",
        {
            "lines": [
                {"order_line_id": rail_line, "quantity": 4, "cell": "B-02"},
                {"order_line_id": bolt_line, "quantity": 4},
            ]
        },
    )
    assert full.status_code == 200 and full.json()["status"] == "received" and full.json()["receipt_state"] == "full"
    assert StockBalance.objects.get(product=world["rail"], cell="B-02").on_hand == 10
    assert StockBalance.objects.get(product=world["bolt"]).on_hand == 4
    assert StockMovement.objects.filter(kind="receipt").count() == 3
    kinds = [entry["kind"] for entry in full.json()["log"]]
    assert kinds == ["created", "sent", "confirmed", "receipt", "receipt", "received"]
    assert (
        _act(world, order_id, "receipts", {"lines": [{"order_line_id": rail_line, "quantity": 1}]}).status_code == 409
    )


def test_receipt_object_check_and_duplicates(world):
    order_a = _confirmed(world)
    order_b = _confirmed(world)
    line_b = api(world["supply"]).get(f"{STOCK}orders/{order_b}/").json()["lines"][0]["id"]
    foreign = _act(world, order_a, "receipts", {"lines": [{"order_line_id": line_b, "quantity": 1}]})
    assert foreign.status_code == 404 and foreign.json() == {"detail": "LINE_NOT_FOUND"}, "строка чужого заказа"
    line_a = api(world["supply"]).get(f"{STOCK}orders/{order_a}/").json()["lines"][0]["id"]
    dup = _act(world, order_a, "receipts", {"lines": [{"order_line_id": line_a, "quantity": 1}] * 2})
    assert dup.status_code == 400
    assert not StockBalance.objects.exists()


def test_received_goods_are_reserved_for_the_project_line(world):
    deal, _q, (item,) = make_deal(world, [(world["rail"], 3)])
    order_id = _confirmed(world, [_line(world["rail"], 5, deal_id=deal.pk, quote_item_id=item.pk)])
    line = api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()["lines"][0]["id"]
    _act(world, order_id, "receipts", {"lines": [{"order_line_id": line, "quantity": 2}]})
    assert Reservation.objects.get(quote_item=item).quantity == 2
    _act(world, order_id, "receipts", {"lines": [{"order_line_id": line, "quantity": 3}]})
    reservation = Reservation.objects.get(quote_item=item)
    assert reservation.quantity == 3, "резерв не больше количества строки КП; лишнее — свободно на складе"
    row = api(world["supply"]).get(f"{STOCK}balances/", {"q": "стрелочный"}).json()["results"][0]
    assert (row["on_hand"], row["reserved"], row["free"]) == (5, 3, 2)


def test_order_for_a_project_shortage(world):
    from inventory.tests.test_stock import _adjust, _reserve

    deal, _q, (rail, bolt) = make_deal(world, [(world["rail"], 5), (world["bolt"], 8)])
    _adjust(world, world["rail"], 2)
    assert _reserve(world, deal, rail, 2).status_code == 201
    response = api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}, format="json"
    )
    assert response.status_code == 201, response.json()
    assert [(row["name"], row["quantity"]) for row in response.json()["lines"]] == [
        ("Перевод стрелочный Р65 1/11", 3),
        ("Болт путевой М22", 8),
    ], "дефицит = количество строки − резерв"
    again = api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}, format="json"
    )
    covering = [{"number": response.json()["number"], "status": "draft"}]
    assert again.status_code == 409 and again.json() == {"detail": "NO_SHORTAGE", "orders": covering}


def _archive(card):
    from catalog.models import ProductStatus

    card.status = ProductStatus.objects.get_or_create(code="ARCHIVED", defaults={"name": "Архив", "sort_order": 90})[0]
    card.save(update_fields=["status"])


def test_a_card_archived_after_the_quote_still_goes_into_the_project_shortage_order(world):
    """Карточку из КП не удалить, её убирают в архив: «Заказ по дефициту» всё равно берёт строки этого КП (CATALOG-ARCHIVE-1)."""
    deal, _q, (rail, bolt) = make_deal(world, [(world["rail"], 5), (world["bolt"], 8)])
    _archive(world["rail"])
    response = api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}, format="json"
    )
    assert response.status_code == 201, response.json()
    assert len(response.json()["lines"]) == 2
    # строка заказа, привязанная к строке КП с той же карточкой, проходит и вручную
    manual = api(world["supply"]).post(
        f"{STOCK}orders/",
        {
            "supplier_id": world["vendor"].pk,
            "lines": [_line(world["rail"], 1, deal_id=deal.pk, quote_item_id=rail.pk)],
        },
        format="json",
    )
    assert manual.status_code == 201, manual.json()


def test_an_archived_card_is_refused_for_a_new_manual_order_line(world):
    _archive(world["rail"])
    response = api(world["supply"]).post(
        f"{STOCK}orders/", {"supplier_id": world["vendor"].pk, "lines": [_line(world["rail"], 1)]}, format="json"
    )
    assert (response.status_code, response.json()) == (400, {"detail": "PRODUCT_ARCHIVED"})


def test_order_for_a_project_keeps_the_calc_unit_and_expects_the_partner_lead_time(world):
    """Plan 0.6 (FR-15): «компл.» of the calculation line reaches the order; the date follows the partner lead time."""
    from sales.models import QuoteItem

    from catalog.models import SupplierOffer
    from master_data.models import Currency

    deal, _q, (rail,) = make_deal(world, [(world["rail"], 2)])
    QuoteItem.objects.filter(pk=rail.pk).update(unit="компл.", frozen_base_price=Decimal("900.00"))
    SupplierOffer.objects.update_or_create(
        product=world["rail"],
        supplier=world["vendor"],
        defaults={
            "base_price": Decimal("900.00"),
            "currency": Currency.objects.get(code="UZS"),
            "order_lead_time_days": 30,
            "in_stock_lead_time_days": 0,
            "stock_quantity": 0,
            "is_active": True,
        },
    )
    response = api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}, format="json"
    )
    assert response.status_code == 201, response.json()
    order = SupplierOrder.objects.get(pk=response.json()["id"])
    assert [line.unit for line in order.lines.all()] == ["компл."]
    assert order.expected_date == timezone.localdate() + timedelta(days=30)
    # СЦ-10: черновик на дефицит сразу с ценой расчёта (здесь она равна цене партнёра) и валютой — без них заказ партнёру не уходит.
    assert [line.unit_price for line in order.lines.all()] == [Decimal("900.00")]
    assert order.currency.code == "UZS"

    dated = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow())
    assert dated.json()["expected_date"] == _tomorrow(), "a date the officer typed is kept"


# ── права ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_role_matrix_on_orders(world):
    order_id = _create(world).json()["id"]
    reader, shipper, outsider = (api(world["reader"]), api(world["shipper"]), api(world["outsider"]))
    for client in (reader, shipper, outsider):
        assert (
            client.post(
                f"{STOCK}orders/", {"supplier_id": world["vendor"].pk, "lines": [_line(world["rail"])]}, format="json"
            ).status_code
            == 403
        )
        assert client.patch(f"{STOCK}orders/{order_id}/", {"note": "x"}, format="json").status_code == 403
        for action in ("send", "confirm", "cancel", "receipts"):
            assert client.post(f"{STOCK}orders/{order_id}/{action}/", {}, format="json").status_code == 403, action
        assert (
            client.post(f"{STOCK}orders/from-deal/", {"deal_id": 1, "supplier_id": 1}, format="json").status_code == 403
        )
    assert reader.get(f"{STOCK}orders/{order_id}/").status_code == 200
    assert reader.get(f"{STOCK}orders/").json()["rights"] == {"manage": False, "ship": False, "prices": False}
    assert outsider.get(f"{STOCK}orders/{order_id}/").status_code == 403
    assert SupplierOrder.objects.get(pk=order_id).status == "draft" and SupplierOrder.objects.count() == 1


def test_listing_filters(world):
    draft = _create(world).json()
    sent = _create(world, supplier="silent").json()
    _act(world, sent["id"], "send", {"to_email": "orders@silent.example"})

    def names(params):
        return [row["number"] for row in api(world["reader"]).get(f"{STOCK}orders/", params).json()["results"]]

    assert names({}) == [sent["number"], draft["number"]]
    assert names({"status": "sent"}) == [sent["number"]]
    assert names({"supplier_id": world["vendor"].pk}) == [draft["number"]]
    assert names({"number": draft["number"]}) == [draft["number"]]
    assert names({"q": "стрелочный"}) == [sent["number"], draft["number"]]
    assert names({"overdue": "1"}) == []
    missing = api(world["reader"]).get(f"{STOCK}orders/999999/")
    assert missing.status_code == 404 and missing.json() == {"detail": "ORDER_NOT_FOUND"}


def test_shortage_draft_with_mixed_currencies_keeps_prices_empty(world):
    """СЦ-10: предложения в разных валютах — цену не угадываем, заказ ждёт цену от сотрудника."""
    from catalog.models import SupplierOffer
    from master_data.models import Currency

    deal, _q, items = make_deal(world, [(world["rail"], 2), (world["bolt"], 3)])
    for item in items:  # закупки в расчёте нет — цена только из предложений партнёра
        item.frozen_base_price = Decimal("0")
        item.save(skip_recalculate=True)
    usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name": "USD", "sort_order": 30})
    for product, currency, price in ((world["rail"], "UZS", "900.00"), (world["bolt"], "USD", "2.50")):
        SupplierOffer.objects.update_or_create(
            product=product,
            supplier=world["vendor"],
            defaults={
                "base_price": Decimal(price),
                "currency": usd if currency == "USD" else Currency.objects.get(code="UZS"),
                "order_lead_time_days": 5,
                "is_active": True,
            },
        )
    response = api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}, format="json"
    )
    assert response.status_code == 201, response.json()
    order = SupplierOrder.objects.get(pk=response.json()["id"])
    assert [line.unit_price for line in order.lines.all()] == [None, None]
    assert order.currency_id is None


# ── СЦ-10: единица строки заказа не меняется при приёмке и правке ─────────────────────────────────────────────────────

NBSP = " "


def _receipt_details(body):
    return [entry["detail"] for entry in body["log"] if entry["kind"] == "receipt"]


def test_receipt_log_keeps_the_order_line_unit(world):
    """«30 т, 1,5 шт.» — в единице строки заказа, а не «31.500 шт.»; разные единицы не складываются."""
    order_id = _confirmed(world, [_line(world["rail"], 40, unit="т"), _line(world["bolt"], 4, unit="шт.")])
    rail_line, bolt_line = [
        line["id"] for line in api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()["lines"]
    ]

    mixed = _act(
        world,
        order_id,
        "receipts",
        {"lines": [{"order_line_id": rail_line, "quantity": 30}, {"order_line_id": bolt_line, "quantity": "1.5"}]},
    )
    assert mixed.status_code == 200, mixed.json()
    assert _receipt_details(mixed.json()) == [f"30{NBSP}т, 1,5{NBSP}шт."]

    last = _act(
        world, order_id, "receipts", {"lines": [{"order_line_id": rail_line, "quantity": 10}], "supplier_doc": "НП-1"}
    )
    assert _receipt_details(last.json())[-1] == f"10{NBSP}т · накладная НП-1"


def test_receipt_log_without_a_unit_shows_the_bare_number(world):
    order_id = _confirmed(world, [_line(world["rail"], 1), _line(world["bolt"], 2)])
    ids = [line["id"] for line in api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()["lines"]]
    body = _act(
        world,
        order_id,
        "receipts",
        {"lines": [{"order_line_id": ids[0], "quantity": 1}, {"order_line_id": ids[1], "quantity": 2}]},
    ).json()
    assert _receipt_details(body) == ["3"], "одна (пустая) единица — сумма, без выдуманных «шт.»"


def test_editing_a_draft_line_without_a_unit_keeps_its_unit(world):
    from sales.models import QuoteItem

    deal, _q, (item,) = make_deal(world, [(world["rail"], 5)])
    QuoteItem.objects.filter(pk=item.pk).update(unit="т")
    created = _create(world, [_line(world["rail"], 5, deal_id=deal.pk, quote_item_id=item.pk)]).json()
    url, line = f"{STOCK}orders/{created['id']}/", created["lines"][0]
    assert line["unit"] == "т"

    kept = api(world["supply"]).patch(
        url, {"lines": [{"id": line["id"], "product_id": world["rail"].pk, "quantity": 4}]}, format="json"
    )
    assert kept.status_code == 200, kept.json()
    assert kept.json()["lines"][0]["unit"] == "т", "Платформа шлёт строку без единицы — единица остаётся"

    retyped = api(world["supply"]).patch(
        url, {"lines": [{"id": line["id"], "product_id": world["rail"].pk, "quantity": 4, "unit": "кг"}]}, format="json"
    )
    assert retyped.json()["lines"][0]["unit"] == "кг", "присланная единица меняет строку"


# ── СЦ-10: заказ партнёру не уходит без цены и даты ──────────────────────────────────────────────────────────────────


def test_send_refuses_an_order_without_price_and_date(world):
    order = _create(world, [_line(world["rail"], 2)]).json()
    url = f"{STOCK}orders/{order['id']}/"

    refused = _act(world, order["id"], "send", complete=False)

    assert refused.status_code == 409
    assert refused.json() == {"detail": "ORDER_INCOMPLETE", "missing_prices": 1, "missing_date": True}
    assert SupplierOrder.objects.get(pk=order["id"]).status == "draft"
    assert mail.outbox == []
    detail = api(world["supply"]).get(url).json()
    assert detail["actions"]["send"] is False
    assert detail["send_missing"] == {"prices": 1, "date": True}
    assert not [entry for entry in detail["log"] if entry["kind"] == "sent"]

    line_id = detail["lines"][0]["id"]
    patch = {
        "expected_date": _tomorrow(),
        "lines": [{"id": line_id, "product_id": world["rail"].pk, "quantity": 2, "unit_price": "250.00"}],
    }
    assert api(world["supply"]).patch(url, patch, format="json").status_code == 200
    ready = api(world["supply"]).get(url).json()
    assert ready["actions"]["send"] is True and ready["send_missing"] is None
    assert _act(world, order["id"], "send", complete=False).status_code == 200
    assert api(world["supply"]).get(url).json()["send_missing"] is None


def test_send_refuses_an_order_with_a_date_but_no_price(world):
    order = _create(world, [_line(world["rail"], 2)], expected_date=_tomorrow()).json()

    refused = _act(world, order["id"], "send", complete=False)

    assert refused.json() == {"detail": "ORDER_INCOMPLETE", "missing_prices": 1, "missing_date": False}


def test_incomplete_order_is_refused_before_the_missing_address(world):
    order = _create(world, [_line(world["rail"], 1)], supplier="silent").json()

    refused = _act(world, order["id"], "send", complete=False)

    assert refused.json()["detail"] == "ORDER_INCOMPLETE"


def test_order_mail_carries_the_currency(world):
    order = _create(
        world, [_line(world["rail"], 1, unit_price="100.00")], expected_date=_tomorrow(), currency="UZS"
    ).json()
    assert order["currency"] == "UZS", order

    assert _act(world, order["id"], "send").status_code == 200

    assert "100,00 UZS" in mail.outbox[0].body


# ── СНАБ-1: кто может быть поставщиком заказа ──────────────────────────────────────────────────────────────────────


def _from_deal(world, supplier_id):
    deal, _q, _items = make_deal(world, [(world["rail"], 5)])
    return api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": supplier_id}, format="json"
    )


@pytest.mark.parametrize("path", ["manual", "from_deal"])
def test_partner_with_the_supplier_role_by_any_mark_is_orderable(world, path):
    """Поле выбора показывает «поставщик · изготовитель» по типу изготовителя или по предложению цены; заказ принимает
    ту же компанию, а не только тип SUPPLIER (стенд 2026-11-28: 404 SUPPLIER_NOT_FOUND)."""
    from parties.models import Company, CompanyType

    from catalog.models import SupplierOffer
    from master_data.models import Currency

    maker_type = CompanyType.objects.get_or_create(code="MANUFACTURER", defaults={"name": "Maker", "sort_order": 30})[0]
    maker = Company.objects.create(name="ООО Изготовитель С Очень Длинным Названием", inn="7700000399")
    maker.types.add(maker_type)
    offered = Company.objects.create(name="ООО Только Предложение", inn="7700000398")
    SupplierOffer.objects.create(
        supplier=offered,
        product=world["rail"],
        base_price=Decimal("10.00"),
        currency=Currency.objects.get(code="UZS"),
        is_active=True,
    )
    for partner in (maker, offered):
        if path == "manual":
            response = api(world["supply"]).post(
                f"{STOCK}orders/", {"supplier_id": partner.pk, "lines": [_line(world["rail"], 1)]}, format="json"
            )
        else:
            response = _from_deal(world, partner.pk)
        assert response.status_code == 201, response.json()


def test_supplier_refusals_say_why_in_one_rule(world):
    """Отказ называет одну причину в обоих путях: своя компания, архив, иначе «нет такого партнёра»."""
    from parties.models import Company

    archived = Company.objects.create(name="ООО В Архиве", inn="7700000397", is_active=False)
    archived.types.add(world["vendor"].types.first())
    expected = {
        world["seller"].pk: "SUPPLIER_IS_OWN",
        archived.pk: "SUPPLIER_ARCHIVED",
        world["client"].pk: "SUPPLIER_NOT_FOUND",
        999999: "SUPPLIER_NOT_FOUND",
    }
    for supplier_id, code in expected.items():
        manual = api(world["supply"]).post(
            f"{STOCK}orders/", {"supplier_id": supplier_id, "lines": [_line(world["rail"], 1)]}, format="json"
        )
        assert manual.status_code == 404 and manual.json()["detail"] == code, supplier_id
        deal = _from_deal(world, supplier_id)
        assert deal.status_code == 404 and deal.json()["detail"] == code, supplier_id


@pytest.mark.parametrize("role", ["supplier", "manufacturer"])
def test_picker_offers_only_companies_the_order_accepts(world, role):
    """Строки берутся из самого поля выбора (`GET /parties/organizations/?role=`): каждую принимают и `orders/`, и
    `orders/from-deal/`; архивная и своя компания в выдачу не попадают, хотя тип и связь «партнёр» у них есть."""
    from parties.models import Company, CompanyRelationship, CompanyType
    from parties.models.relationships import RelationshipRole, RelationshipStatus

    vendor = world["vendor"]
    archived = Company.objects.create(name="ООО В Архиве Партнёр", inn="7700000396", is_active=False)
    archived.types.add(*vendor.types.all())
    maker_type = CompanyType.objects.get_or_create(code="MANUFACTURER", defaults={"name": "Maker", "sort_order": 30})[0]
    archived_maker = Company.objects.create(name="ООО Архивный Изготовитель", inn="7700000395", is_active=False)
    archived_maker.types.add(maker_type)
    live_maker = Company.objects.create(name="ООО Живой Изготовитель", inn="7700000394")
    live_maker.types.add(maker_type)
    for company in (archived, archived_maker, live_maker, world["seller"]):
        CompanyRelationship.objects.get_or_create(
            company=company, role=RelationshipRole.PARTNER, defaults={"status": RelationshipStatus.ACTIVE}
        )
        if company is world["seller"]:
            company.types.add(vendor.types.first())

    response = api(world["supply"]).get("/api/v1/parties/organizations/", {"role": role, "limit": 20})
    assert response.status_code == 200, response.content
    rows = [row for row in response.json()["results"] if row["roles"][role]]
    ids = {row["id"] for row in rows}
    assert ids, "поле выбора не пусто"
    assert live_maker.pk in ids or role == "supplier"
    assert not ids & {archived.pk, archived_maker.pk, world["seller"].pk}, "архив и своя компания не предлагаются"
    for row in rows:
        manual = api(world["supply"]).post(
            f"{STOCK}orders/", {"supplier_id": row["id"], "lines": [_line(world["rail"], 1)]}, format="json"
        )
        assert manual.status_code == 201, (row["id"], manual.json())
        deal = _from_deal(world, row["id"])
        assert deal.status_code == 201, (row["id"], deal.json())


# ── СНАБ-1: статус отправленного заказа говорит правду о письме ────────────────────────────────────────────────────


def _mail_result(order_id, kind, **extra):
    from notifications import mail_bus

    log = EmailLog.objects.filter(template="supplier_order").latest("pk")
    mail_bus.apply_mail_result(
        mail_bus.MAIL_FAILED if kind == "failed" else mail_bus.MAIL_SENT,
        {
            "requester": "erp",
            "request_key": f"erp:email_log:{log.pk}",
            "purpose": "erp_mail",
            "ref": {"kind": "supplier_order", "id": str(order_id)},
            **extra,
        },
    )


def _list_row(world, order_id):
    rows = api(world["supply"]).get(f"{STOCK}orders/").json()["results"]
    return next(row for row in rows if row["id"] == order_id)


def test_sent_status_follows_the_mail_result_in_the_row_and_the_card(world):
    order = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow()).json()
    assert order["mail_state"] is None, "черновик письма не имеет"
    sent = _act(world, order["id"], "send").json()
    assert sent["status"] == "sent" and sent["mail_state"] == "queued", "очередь — ещё не «отправлен поставщику»"
    assert _list_row(world, order["id"])["mail_state"] == "queued"

    _mail_result(order["id"], "failed", reason="smtp_not_configured", detail="", attempts=0)
    card = api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()
    assert card["mail_state"] == "failed" and card["mail"]["reason"] == "smtp_not_configured"
    assert card["actions"]["resend"] is True, "следующее действие — отправить ещё раз"
    assert _list_row(world, order["id"])["mail_state"] == "failed"

    _mail_result(order["id"], "sent")
    assert api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()["mail_state"] == "sent"
    assert _list_row(world, order["id"])["mail_state"] == "sent"


def test_mail_state_is_empty_after_the_order_moves_on(world):
    order_id = _confirmed(world)
    assert api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()["mail_state"] is None


def test_confirming_an_order_whose_mail_did_not_go_needs_how_the_partner_got_it(world):
    """ЗАКАЗ-2: письмо не ушло — «Партнёр подтвердил» остаётся, но только с «передан вручную»; предупреждение не стирается."""
    order = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow()).json()
    _act(world, order["id"], "send")
    _mail_result(order["id"], "failed", reason="smtp_not_configured", detail="", attempts=0)

    bare = _act(world, order["id"], "confirm")
    assert bare.status_code == 409 and bare.json() == {"detail": "DELIVERY_REQUIRED"}
    assert SupplierOrder.objects.get(pk=order["id"]).status == "sent"

    done = _act(world, order["id"], "confirm", {"delivery": "manual", "delivery_note": "  по телефону  "})
    body = done.json()
    assert done.status_code == 200 and body["status"] == "confirmed" and body["handed_manually"] is True
    assert body["handed_note"] == "по телефону"
    assert body["log"][-1]["kind"] == "confirmed" and body["log"][-1]["detail"].endswith("передан вручную: по телефону")


def test_confirming_an_order_whose_mail_went_asks_nothing_and_is_not_marked_manual(world):
    order = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow()).json()
    _act(world, order["id"], "send")
    _mail_result(order["id"], "sent")
    done = _act(world, order["id"], "confirm", {"delivery": "manual"})
    assert done.status_code == 200 and done.json()["handed_manually"] is False, "письмо ушло — «вручную» не ставится"
    assert done.json()["handed_note"] is None
    assert "вручную" not in done.json()["log"][-1]["detail"]


def test_mail_failure_row_leaves_the_bell_once_the_order_is_handed_over(world):
    """КОЛОКОЛ-2: «Письмо с заказом не доставлено» ждёт действия, пока заказ не передан вручную."""
    order = _create(world, [_line(world["rail"], 1)], expected_date=_tomorrow()).json()
    _act(world, order["id"], "send")
    _mail_result(order["id"], "failed", reason="smtp_not_configured", detail="", attempts=0)
    sender = SupplierOrder.objects.get(pk=order["id"]).sent_by
    note = Notification.objects.get(event_code="supplier_order.email_failed")

    api(sender).get("/api/v1/notifications/")
    note.refresh_from_db()
    assert note.is_read is False, "заказ не передан — письмо всё ещё нужно отправить"

    _act(world, order["id"], "confirm", {"delivery": "manual", "delivery_note": "лично"})
    api(sender).get("/api/v1/notifications/")
    note.refresh_from_db()
    assert note.is_read is True


# ── ЗАКАЗ-3: строка с закупкой «вручную» попадает в заказ на дефицит с ценой из расчёта ───────────────────────────────


def _from_deal_order(world, deal):
    response = api(world["supply"]).post(
        f"{STOCK}orders/from-deal/", {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}, format="json"
    )
    assert response.status_code == 201, response.json()
    return SupplierOrder.objects.get(pk=response.json()["id"])


def test_shortage_order_takes_the_manual_calc_price_for_lines_without_a_partner_offer(world):
    """Стенд 2026-11-30: 6 строк с закупкой вручную пришли в «На дефицит» «Без цены» — цена из расчёта не переносилась."""
    from sales.models import QuoteItem

    from master_data.models import Currency

    deal, _q, (rail, bolt) = make_deal(world, [(world["rail"], 2), (world["bolt"], 3)])
    QuoteItem.objects.filter(pk=rail.pk).update(frozen_base_price=Decimal("1250.00"))
    QuoteItem.objects.filter(pk=bolt.pk).update(frozen_base_price=Decimal("40.50"))
    order = _from_deal_order(world, deal)
    assert [line.unit_price for line in order.lines.order_by("position")] == [Decimal("1250.00"), Decimal("40.50")]
    assert order.currency == Currency.objects.get(code="UZS"), "валюта не задана в расчёте — валюта компании"


def test_shortage_order_takes_the_calc_price_even_when_the_partner_has_another(world):
    """Закупку ввели вручную (850), у партнёра в каталоге 900: заказ берёт расчёт, а не каталог."""
    from sales.models import QuoteItem

    from catalog.models import SupplierOffer
    from master_data.models import Currency

    deal, _q, (rail, bolt) = make_deal(world, [(world["rail"], 2), (world["bolt"], 3)])
    QuoteItem.objects.filter(pk=bolt.pk).update(frozen_base_price=Decimal("40.50"))
    QuoteItem.objects.filter(pk=rail.pk).update(frozen_base_price=Decimal("850.00"))
    SupplierOffer.objects.update_or_create(
        product=world["rail"],
        supplier=world["vendor"],
        defaults={"base_price": Decimal("900.00"), "currency": Currency.objects.get(code="UZS"), "is_active": True},
    )
    order = _from_deal_order(world, deal)
    assert [line.unit_price for line in order.lines.order_by("position")] == [Decimal("850.00"), Decimal("40.50")]
    assert order.lines.get(quote_item=rail).supplier_offer is not None, "связь с предложением поставщика остаётся"


def test_shortage_order_without_any_calc_price_stays_without_price(world):
    """Закупки в расчёте нет — цену не выдумываем: заказ ждёт цену от сотрудника."""
    from sales.models import QuoteItem

    deal, _q, (rail,) = make_deal(world, [(world["rail"], 2)])
    QuoteItem.objects.filter(pk=rail.pk).update(frozen_base_price=Decimal("0"))
    order = _from_deal_order(world, deal)
    assert [line.unit_price for line in order.lines.all()] == [None]
    assert order.currency_id is None


def test_shortage_order_with_calc_prices_in_two_currencies_keeps_prices_empty(world):
    from sales.models import QuoteItem

    from master_data.models import Currency

    usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name": "USD", "sort_order": 30})
    deal, _q, (rail, bolt) = make_deal(world, [(world["rail"], 2), (world["bolt"], 3)])
    QuoteItem.objects.filter(pk=bolt.pk).update(frozen_currency=usd, frozen_base_price=Decimal("2.50"))
    order = _from_deal_order(world, deal)
    assert [line.unit_price for line in order.lines.order_by("position")] == [None, None]
    assert order.currency_id is None


def _finish(deal):
    """A won and completed project: the invoice is paid and the act is signed."""
    from integration.tests import world as w
    from sales.models import Deal, DealStage

    from crm.constants import ActStatusCode, InvoiceStatusCode

    Deal.objects.filter(pk=deal.pk).update(stage=DealStage.objects.get_or_create(code="CLOSED_WON")[0])
    w.add_invoice(deal, InvoiceStatusCode.PAID, paid="1000000")
    w.add_act(deal, ActStatusCode.SIGNED)


@pytest.mark.parametrize("path", ["from-deal", "manual", "edit"])
@pytest.mark.parametrize("closed", ["lost", "done"])
def test_order_for_a_closed_request_is_refused(world, path, closed):
    """A lost or finished request takes no new partner order; the refusal names the reason (`DEAL_CLOSED`)."""
    from inventory.tests.test_stock import _lose

    deal, _q, (item,) = make_deal(world, [(world["rail"], 5)])
    line = _line(world["rail"], 5, deal_id=deal.pk, quote_item_id=item.pk)
    draft = _create(world, [_line(world["bolt"], 1)]).json() if path == "edit" else None
    if closed == "lost":
        _lose(deal)
    else:
        _finish(deal)
    before = SupplierOrder.objects.count()
    client = api(world["supply"])
    if path == "from-deal":
        body = {"deal_id": deal.pk, "supplier_id": world["vendor"].pk}
        response = client.post(f"{STOCK}orders/from-deal/", body, format="json")
    elif path == "manual":
        response = _create(world, [line])
    else:
        response = client.patch(f"{STOCK}orders/{draft['id']}/", {"lines": [line]}, format="json")
    assert response.status_code == 409 and response.json() == {"detail": "DEAL_CLOSED"}
    assert SupplierOrder.objects.count() == before


def test_draft_already_linked_to_a_request_stays_editable_after_the_request_closes(world):
    from sales.models import Deal, DealStage

    deal, _q, (item,) = make_deal(world, [(world["rail"], 5)])
    order = _create(world, [_line(world["rail"], 5, deal_id=deal.pk, quote_item_id=item.pk)]).json()
    # The stage is set directly: losing through the service also cancels the draft.
    Deal.objects.filter(pk=deal.pk).update(stage=DealStage.objects.get_or_create(code="CLOSED_LOST")[0])
    body = {"lines": [_line(world["rail"], 3, id=order["lines"][0]["id"])]}
    response = api(world["supply"]).patch(f"{STOCK}orders/{order['id']}/", body, format="json")
    assert response.status_code == 200, response.json()
