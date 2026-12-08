"""CLIENT-TRUTH F7: письмо партнёру о заказе ведёт в Кабинет, если у адресата он есть, и не обещает его, если нет."""

from __future__ import annotations

import pytest
from django.core import mail
from portal.models import DocumentLink
from supply.tests.test_orders import locmem_mail  # noqa: F401 — autouse: только локальная почта
from supply.tests.test_partner_cabinet_order import _cabinet_partner, _draft, _send_to

pytestmark = pytest.mark.django_db


def _letter_to(address):
    return next(m for m in mail.outbox if m.to == [address])


def test_contact_without_the_right_to_confirm_gets_the_old_letter_with_a_cabinet_link(world, settings):
    settings.CABINET_URL = "https://cabinet.example.uz"
    contact = _cabinet_partner(world, can_act=False)
    order = _draft(world)
    _send_to(world, order, contact.email)

    letter = _letter_to(contact.email)
    link = DocumentLink.objects.get(kind="supplier_order", supplier_order_id=order["id"])
    assert link.contact_id == contact.pk and link.recipient_email == contact.email
    url = next(word for word in letter.body.split() if word.startswith("https://cabinet.example.uz/d/"))
    assert url.startswith("https://cabinet.example.uz/d/")
    assert "https://cabinet.example.uz/d/" in letter.alternatives[0][0]


def test_partner_without_a_cabinet_gets_no_link(world):
    order = _draft(world)
    _send_to(world, order, "office@vendor.example")

    letter = _letter_to("office@vendor.example")
    assert "/d/" not in letter.body and "/d/" not in letter.alternatives[0][0]
    assert not DocumentLink.objects.filter(kind="supplier_order").exists()


def test_address_that_is_not_a_contact_gets_no_link_even_when_the_partner_has_a_cabinet(world):
    _cabinet_partner(world)
    order = _draft(world)
    _send_to(world, order, "office@vendor.example")

    assert "/d/" not in _letter_to("office@vendor.example").body
    assert not DocumentLink.objects.filter(kind="supplier_order").exists()


def test_contact_never_invited_to_the_cabinet_gets_no_link(world):
    contact = _cabinet_partner(world, can_act=False, invited=False)
    order = _draft(world)
    _send_to(world, order, contact.email)

    assert "/d/" not in _letter_to(contact.email).body
