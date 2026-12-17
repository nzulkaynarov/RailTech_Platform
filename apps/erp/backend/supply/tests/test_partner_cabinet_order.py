"""ДК-5: заказ поставщику у партнёра с Кабинетом — одно письмо со ссылкой и «подтверждён» только когда подтвердил он сам.

* уходит одно письмо — уведомление со ссылкой на заказ; письмо «подтвердите ответом» тем, кто подтверждает в Кабинете, не шлём;
* партнёр без Кабинета (или без контакта с правом подтверждать) — прежнее письмо, и сотрудник записывает его подтверждение;
* ПАРТНЁР-ЗА-2: с Кабинетом сотрудник тоже записывает подтверждение и отгрузку партнёра — с источником, автором и тем же эффектом;
* подтвердил сам партнёр в Кабинете — статус `confirmed` и в журнале «Подтверждён поставщиком».
"""

from __future__ import annotations

import datetime

import pytest
from django.core import mail
from django.utils import timezone
from inventory.tests.support import api
from parties.models import CompanyRelationship, Contact
from portal.models import PortalNotice
from supply.models import SupplierOrder
from supply.tests.test_orders import (  # noqa: F401 — autouse: только локальная почта
    _act,
    _create,
    _tomorrow,
    locmem_mail,
)

from notifications.models import EmailLog

pytestmark = pytest.mark.django_db

STOCK = "/api/v1/stock/"


def _cabinet_partner(world, *, can_act=True, invited=True, modules=("my_products",)):
    CompanyRelationship.objects.create(
        company=world["vendor"], role="partner", status="active", modules=list(modules), activated_at=timezone.now()
    )
    return Contact.objects.create(
        company=world["vendor"],
        name="Dilshod",
        email="dilshod@vendor.example",
        language="ru",
        can_act=can_act,
        invited_at=timezone.now() if invited else None,
    )


def _draft(world):
    return _create(
        world,
        expected_date=_tomorrow(),
        lines=[{"product_id": world["rail"].pk, "quantity": 3, "unit_price": "100.00"}],
    ).json()


def _letters_about(order) -> list:
    """Все письма, которые партнёр получает по этому заказу: письмо процесса и письма-уведомления контактам."""
    process = list(EmailLog.objects.filter(template="supplier_order"))
    notices = list(PortalNotice.objects.filter(kind="partner_order_sent", object_id=order["id"], channel="email"))
    return process + notices


def test_cabinet_partner_gets_one_letter_with_the_link(world):
    contact = _cabinet_partner(world)
    order = _draft(world)
    assert _act(world, order["id"], "send", {"to_email": "dilshod@vendor.example"}).status_code == 200

    letters = _letters_about(order)
    assert len(letters) == 1, "одно письмо на заказ"
    notice = letters[0]
    assert isinstance(notice, PortalNotice) and notice.contact_id == contact.pk
    assert notice.link == f"/partner/orders?orderId={order['id']}"
    assert not EmailLog.objects.filter(
        template="supplier_order"
    ).exists(), "письма «ответьте на это» партнёру с Кабинетом нет"
    assert mail.outbox == [] or all("supplier_order" not in m.subject for m in mail.outbox)


def test_partner_without_a_cabinet_gets_the_old_letter_and_staff_records_the_confirmation(world):
    order = _draft(world)
    assert _act(world, order["id"], "send").status_code == 200
    assert len(_letters_about(order)) == 1 and EmailLog.objects.filter(template="supplier_order").count() == 1
    confirmed = _act(world, order["id"], "confirm", {"expected_date": _tomorrow()})
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "confirmed"


def _send_to(world, order, address):
    from inventory.tests.support import complete_order

    complete_order(order["id"])
    sent = api(world["supply"]).post(f"{STOCK}orders/{order['id']}/send/", {"to_email": address}, format="json")
    assert sent.status_code == 200, sent.json()


def test_explicit_contact_address_gets_the_link_letter_only(world):
    _cabinet_partner(world)
    order = _draft(world)
    _send_to(world, order, "dilshod@vendor.example")
    letters = _letters_about(order)
    assert len(letters) == 1 and isinstance(letters[0], PortalNotice), "тот же адрес — одно письмо со ссылкой"
    assert not EmailLog.objects.filter(template="supplier_order").exists()


def test_explicit_foreign_address_never_asks_to_reply_while_the_cabinet_confirms(world):
    _cabinet_partner(world)
    order = _draft(world)
    _send_to(world, order, "office@vendor.example")
    assert EmailLog.objects.filter(template="supplier_order").count() == 1
    letter = next(m for m in mail.outbox if m.to == ["office@vendor.example"])
    assert "ответом на это письмо" not in letter.body
    assert "личном кабинете партнёра" in letter.body
    assert api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()["actions"]["confirm"] is True


def test_contact_who_turned_order_mail_off_does_not_trigger_the_reply_letter(world):
    contact = _cabinet_partner(world)
    contact.notification_settings = {"partner_products": {"email": False}}
    contact.save()
    order = _draft(world)
    assert _act(world, order["id"], "send", {"to_email": "dilshod@vendor.example"}).status_code == 200
    assert not EmailLog.objects.filter(
        template="supplier_order"
    ).exists(), "письма «ответьте» нет, пока подтверждает Кабинет"
    assert api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()["actions"]["confirm"] is True


def test_contact_without_the_right_gets_no_confirm_notice(world):
    _cabinet_partner(world, can_act=False)
    order = _draft(world)
    assert _act(world, order["id"], "send").status_code == 200
    assert not PortalNotice.objects.filter(kind="partner_order_sent", object_id=order["id"]).exists()
    assert EmailLog.objects.filter(template="supplier_order").count() == 1, "подтверждает сотрудник — прежнее письмо"


def test_mail_state_of_a_cabinet_partner_comes_from_the_notice(world):
    from portal.models import NoticeEmailState

    _cabinet_partner(world)
    order = _draft(world)
    assert _act(world, order["id"], "send", {"to_email": "dilshod@vendor.example"}).status_code == 200
    url = f"{STOCK}orders/{order['id']}/"
    notice = PortalNotice.objects.get(kind="partner_order_sent", object_id=order["id"])
    for state, expected in (
        (NoticeEmailState.PENDING, "queued"),
        (NoticeEmailState.FAILED, "failed"),
    ):
        PortalNotice.objects.filter(pk=notice.pk).update(email_state=state, email_reason="rejected: no mailbox")
        mail_state = api(world["supply"]).get(url).json()["mail"]
        assert mail_state and mail_state["state"] == expected, (state, mail_state)


def test_handed_to_the_mail_service_is_not_reported_as_sent(world):
    """ФРОНТ-1.6 (находка стенда 4): строка уведомления «передано» не значит «доставлено» — «отправлено» только по итогу почты."""
    from datetime import timedelta

    from django.utils import timezone
    from portal.models import NoticeEmailState

    _cabinet_partner(world)
    order = _draft(world)
    assert _act(world, order["id"], "send", {"to_email": "dilshod@vendor.example"}).status_code == 200
    url = f"{STOCK}orders/{order['id']}/"
    notice = PortalNotice.objects.select_related("contact").get(kind="partner_order_sent", object_id=order["id"])
    handed = timezone.now()
    PortalNotice.objects.filter(pk=notice.pk).update(email_state=NoticeEmailState.SENT, email_sent_at=handed)

    def state() -> dict:
        return api(world["supply"]).get(url).json()["mail"]

    assert state()["state"] == "queued", "передано почте, итога нет — не «отправлено»"
    log = EmailLog.objects.create(
        template="partner_document_sent",
        subject="Заказ",
        from_email="x@x.test",
        to_emails=[notice.contact.email.strip().lower()],
        status=EmailLog.STATUS_FAILED,
        error="smtp_not_configured: no server",
        created_at=handed,
    )
    assert state() == {"state": "failed", "reason": "smtp_not_configured"}
    EmailLog.objects.filter(pk=log.pk).update(status=EmailLog.STATUS_SENT, error="")
    assert state()["state"] == "sent"
    EmailLog.objects.filter(pk=log.pk).update(created_at=handed - timedelta(hours=1))
    assert state()["state"] == "queued", "письмо другого времени не считается итогом этой передачи"


def _cabinet_sent(world):
    _cabinet_partner(world)
    order = _draft(world)
    assert _act(world, order["id"], "send").status_code == 200
    return order


def _who(day=None, **extra):
    """Атрибуция «за партнёра»: кто у партнёра сообщил и когда (прошлая дата допустима)."""
    return {"person": "Петров П.", "occurred_on": (day or timezone.localdate()).isoformat(), **extra}


def test_staff_confirms_for_a_cabinet_partner_with_the_source(world):
    """ПАРТНЁР-ЗА-2: открытый Кабинет — не причина отказа; в карточке и журнале — канал, человек, дата и кто записал."""
    order = _cabinet_sent(world)
    detail = api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()
    assert detail["actions"]["confirm"] is True

    past = timezone.localdate() - timezone.timedelta(days=3)
    body_in = {"expected_date": _tomorrow(), "source": "phone", **_who(past, comment="обещал к пятнице")}
    done = _act(world, order["id"], "confirm", body_in)
    assert done.status_code == 200, done.json()
    body = done.json()
    assert body["status"] == "confirmed" and body["confirm_source"] == "phone" and body["confirmed_by"]
    assert body["confirm_person"] == "Петров П." and body["confirm_occurred_on"] == past.isoformat()
    assert body["confirm_comment"] == "обещал к пятнице"
    # метка времени приходит в UTC, «сегодня» — по местному поясу: сравнивать в одном поясе
    confirmed_on = timezone.localtime(datetime.datetime.fromisoformat(body["confirmed_at"])).date()
    assert confirmed_on == timezone.localdate(), "время записи не подменяется датой события"
    assert body["actions"]["ship"] is True
    entry = [e["detail"] for e in body["log"] if e["kind"] == "confirmed"][0]
    assert "телефон" in entry and "Петров П." in entry and "обещал к пятнице" in entry


def test_confirm_on_behalf_requires_person_and_a_date_not_in_the_future(world):
    order = _cabinet_sent(world)
    base = {"expected_date": _tomorrow(), "source": "email"}
    future = (timezone.localdate() + timezone.timedelta(days=1)).isoformat()
    for bad in (
        {"source": "bogus", **_who()},
        {"source": "letter", **_who()},  # прежние каналы заказа больше не принимаются
        {"person": "", "occurred_on": timezone.localdate().isoformat()},
        {"person": "   ", "occurred_on": timezone.localdate().isoformat()},
        {"person": "Петров П."},
        {**_who(), "occurred_on": future},
        {**_who(), "comment": "я" * 2001},
    ):
        resp = _act(world, order["id"], "confirm", {**base, **bad})
        assert resp.status_code in (400, 422), (bad, resp.json())
    assert SupplierOrder.objects.get(pk=order["id"]).status == "sent"


def test_staff_confirm_equals_the_cabinet_confirm_in_effect(world):
    from portal.services.partner_orders import confirm_partner_order

    first = _cabinet_sent(world)
    second = _draft(world)
    assert _act(world, second["id"], "send").status_code == 200
    day = timezone.localdate() + timezone.timedelta(days=1)
    assert (
        _act(world, first["id"], "confirm", {"expected_date": day.isoformat(), "source": "email", **_who()}).status_code
        == 200
    )
    confirm_partner_order(world["vendor"], None, second["id"], day)
    mine, theirs = SupplierOrder.objects.get(pk=first["id"]), SupplierOrder.objects.get(pk=second["id"])
    assert (mine.status, mine.expected_date) == (theirs.status, theirs.expected_date)
    assert mine.confirmed_at and theirs.confirmed_at and theirs.confirm_source == "cabinet"
    assert (theirs.confirm_person, theirs.confirm_occurred_on, theirs.confirm_comment) == ("", None, "")
    assert mine.log.filter(kind="confirmed").count() == theirs.log.filter(kind="confirmed").count() == 1


def test_staff_then_partner_and_partner_then_staff_confirm_is_idempotent(world):
    from portal.services.partner_orders import confirm_partner_order

    day = timezone.localdate() + timezone.timedelta(days=1)
    one = _cabinet_sent(world)
    first = {"expected_date": day.isoformat(), "source": "paper", **_who()}
    assert _act(world, one["id"], "confirm", first).status_code == 200
    assert confirm_partner_order(world["vendor"], None, one["id"], day)["status"] == "confirmed"
    two = _draft(world)
    assert _act(world, two["id"], "send").status_code == 200
    confirm_partner_order(world["vendor"], None, two["id"], day)
    again = _act(world, two["id"], "confirm", {"expected_date": day.isoformat(), "source": "phone", **_who()})
    assert again.status_code == 200 and again.json()["confirm_source"] == "cabinet"
    assert again.json()["confirm_person"] is None
    for pk in (one["id"], two["id"]):
        assert SupplierOrder.objects.get(pk=pk).log.filter(kind="confirmed").count() == 1


def _ship(world, order_id, **extra):
    body = {"supplier_doc": "TN-1", "source": "messenger", "carrier": "DHL", "tracking_number": "X1", **_who(), **extra}
    return api(world["supply"]).post(f"{STOCK}orders/{order_id}/ship/", body, format="json")


def test_staff_shipment_notice_equals_the_partner_one_and_hides_internals(world):
    from portal.services.partner_orders import get_partner_order, ship_partner_order
    from supply.models import SupplierOrderShipmentNotice

    day = (timezone.localdate() + timezone.timedelta(days=1)).isoformat()
    order = _cabinet_sent(world)
    assert _ship(world, order["id"]).status_code == 409, "пока не подтверждён — отгрузки нет"
    assert _act(world, order["id"], "confirm", {"expected_date": day, "source": "phone", **_who()}).status_code == 200

    past = timezone.localdate() - timezone.timedelta(days=2)
    shipped = _ship(world, order["id"], shipped_on=day, note="для партнёра", **_who(past, comment="секрет-комментарий"))
    assert shipped.status_code == 200, shipped.json()
    row = shipped.json()["shipments"][0]
    assert row["source"] == "messenger" and row["recorded_by"] and row["shipped_on"] == day
    assert (row["source_person"], row["occurred_on"], row["comment"]) == (
        "Петров П.",
        past.isoformat(),
        "секрет-комментарий",
    )
    entry = [e["detail"] for e in shipped.json()["log"] if "Накладная" in (e["detail"] or "")][0]
    assert "Петров П." in entry and "секрет-комментарий" in entry
    assert _ship(world, order["id"]).json()["detail"] == "SHIPMENT_NOTICE_DUPLICATE"
    assert _ship(world, order["id"], supplier_doc="TN-2", source="cabinet").status_code == 422
    assert _ship(world, order["id"], supplier_doc="TN-3", person="").status_code in (400, 422)
    future = (timezone.localdate() + timezone.timedelta(days=1)).isoformat()
    assert _ship(world, order["id"], supplier_doc="TN-4", occurred_on=future).status_code == 422

    # то же, что партнёр отправил бы сам: запись, журнал и уведомление снабжению
    other = _draft(world)
    assert _act(world, other["id"], "send").status_code == 200
    _act(world, other["id"], "confirm", {"expected_date": day, "source": "phone", **_who()})
    ship_partner_order(world["vendor"], None, other["id"], "TN-1", carrier="DHL", tracking_number="X1")
    a, b = (SupplierOrderShipmentNotice.objects.get(order_id=i) for i in (order["id"], other["id"]))
    assert (a.supplier_doc, a.carrier, a.tracking_number) == (b.supplier_doc, b.carrier, b.tracking_number)
    assert (
        b.source == "cabinet"
        and b.recorded_by_id is None
        and (b.source_person, b.occurred_on, b.comment) == ("", None, "")
    )
    assert a.note == "для партнёра" and a.comment == "секрет-комментарий", "комментарий не смешивается с note"

    # партнёру: ни канала, ни человека, ни даты, ни внутреннего комментария — ни в уведомлениях, ни в журнале, ни в заказе
    seen = get_partner_order(world["vendor"], order["id"])
    assert all(
        set(n) == {"id", "supplier_doc", "carrier", "tracking_number", "note", "created_at"}
        for n in seen["shipment_notices"]
    )
    assert [n["note"] for n in seen["shipment_notices"]] == ["для партнёра"]
    flat = str(seen)
    for secret in ("телефон", "messenger", "Петров", "секрет-комментарий", "confirm_person", "occurred_on"):
        assert secret not in flat, secret


def test_confirm_and_shipment_on_behalf_need_the_supply_right(world):
    order = _cabinet_sent(world)
    assert (
        api(world["reader"])
        .post(f"{STOCK}orders/{order['id']}/confirm/", {"source": "phone", **_who()}, format="json")
        .status_code
        == 403
    )
    assert (
        api(world["reader"])
        .post(f"{STOCK}orders/{order['id']}/ship/", {"supplier_doc": "A", "source": "phone", **_who()}, format="json")
        .status_code
        == 403
    )


def test_staff_channels_are_the_on_behalf_channels_of_the_quote():
    """Один список каналов на «за контрагента» в КП и в заказе поставщику; дрейф ловит этот тест."""
    from supply.models import SOURCE_WORDS, STAFF_SOURCES

    from crm.services.quotes.on_behalf import CHANNEL_WORDS, CHANNELS

    assert STAFF_SOURCES == CHANNELS and SOURCE_WORDS == CHANNEL_WORDS


@pytest.mark.parametrize(
    "kwargs",
    [{"can_act": False}, {"invited": False}, {"modules": ("catalog_requests",)}],
    ids=["no-right", "not-invited", "no-orders-section"],
)
def test_partner_who_cannot_confirm_in_the_cabinet_is_confirmed_by_staff(world, kwargs):
    _cabinet_partner(world, **kwargs)
    order = _draft(world)
    assert _act(world, order["id"], "send").status_code == 200
    assert api(world["supply"]).get(f"{STOCK}orders/{order['id']}/").json()["actions"]["confirm"] is True
    assert _act(world, order["id"], "confirm", {"expected_date": _tomorrow()}).status_code == 200
