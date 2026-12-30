"""OUT-A2: приёмка заказа поставщику — отметка в Кабинете партнёра названа до нажатия и записана в журнале заказа."""

import pytest
from django.utils import timezone
from inventory.tests.support import api
from parties.models import CompanyRelationship, Contact, RelationshipRole, RelationshipStatus
from portal.models import PortalNotice
from portal.services.roles import ROLE_DEFAULT_MODULES
from supply.tests.test_orders import STOCK, _act, _confirmed

pytestmark = pytest.mark.django_db


def _card(world, order_id):
    return api(world["supply"]).get(f"{STOCK}orders/{order_id}/").json()


def _receive(world, order_id):
    line = _card(world, order_id)["lines"][0]
    return _act(world, order_id, "receipts", {"lines": [{"order_line_id": line["id"], "quantity": line["quantity"]}]})


def test_the_partner_mark_is_shown_before_receiving_and_written_to_the_order_log(world):
    order_id = _confirmed(world)
    CompanyRelationship.objects.create(
        company=world["vendor"],
        role=RelationshipRole.PARTNER,
        status=RelationshipStatus.ACTIVE,
        modules=list(ROLE_DEFAULT_MODULES["partner"]),
    )
    contact = Contact.objects.create(
        company=world["vendor"], name="Партнёрский Контакт", email="po@vendor.example", invited_at=timezone.now()
    )
    stranger = Contact.objects.create(company=world["vendor"], name="Не Приглашённый", email="no@vendor.example")
    shown = _card(world, order_id)["client_receives"]
    assert stranger.name not in [row["name"] for row in shown["recipients"]]
    assert shown["code"] == "partner_goods_received"
    assert contact.name in [row["name"] for row in shown["recipients"]]
    assert all(row["channels"] == ["cabinet"] for row in shown["recipients"])
    assert not PortalNotice.objects.filter(kind="partner_goods_received").exists()

    response = _receive(world, order_id)
    assert response.status_code == 200, response.content
    # отправка не изменилась: колокольчик получает и неприглашённый, но названы только те, кто его увидит
    told = {n.contact.name for n in PortalNotice.objects.filter(kind="partner_goods_received")}
    assert told - {stranger.name} == {row["name"] for row in shown["recipients"]}
    receipt_log = [row["detail"] for row in response.json()["log"] if row["kind"] == "receipt"]
    assert any("в Кабинет партнёра:" in text and contact.name in text for text in receipt_log)
    assert not any(stranger.name in text for text in receipt_log)
    assert response.json()["client_receives"] is None  # принято всё — повторно сообщать нечего


def test_no_line_when_the_supplier_has_no_cabinet(world):
    order_id = _confirmed(world)
    assert _card(world, order_id)["client_receives"] is None


def test_an_open_cabinet_without_invited_people_reaches_nobody(world):
    order_id = _confirmed(world)
    CompanyRelationship.objects.create(
        company=world["vendor"],
        role=RelationshipRole.PARTNER,
        status=RelationshipStatus.ACTIVE,
        modules=list(ROLE_DEFAULT_MODULES["partner"]),
    )
    Contact.objects.create(company=world["vendor"], name="Не Приглашённый", email="no@vendor.example")
    shown = _card(world, order_id)["client_receives"]
    assert shown["recipients"] == [] and shown["reaches_nobody"] is True
