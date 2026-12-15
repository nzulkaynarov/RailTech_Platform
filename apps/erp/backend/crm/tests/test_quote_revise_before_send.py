"""«Исправить» одобренное, но не отправленное КП (REVISE-BEFORE-SEND): версия +1 с тем же номером, прежняя версия в
истории, резервы сняты, визы заново; отправленное КП правится только через «Отозвать и исправить»."""

from __future__ import annotations

import pytest
from inventory.models import Reservation, ReservationStatus

from crm.models import ActivityLog, Quote
from crm.services import calculation as calc
from crm.services.quotes._shared import _set_quote_status
from crm.tests.test_calc import _api, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_lifecycle_d26g import _decide, _ready
from crm.tests.test_quote_withdraw_revise import _sent

pytestmark = pytest.mark.django_db


def _approved_unsent(world):  # noqa: F811
    goods_id, _service_id = _ready(world)
    quote = Quote.objects.get(deal=world["deal"])
    assert _decide(quote, "approve", quote.version) == "applied"
    quote.refresh_from_db()
    assert quote.status.code == "READY_TO_SEND"
    return quote, goods_id


def _revise(world, user="supply", quote_id=None, **extra):  # noqa: F811
    if quote_id is None:
        quote_id = Quote.objects.filter(deal=world["deal"]).order_by("-version").values_list("pk", flat=True)[0]
    return _api(world[user]).post(_url(world, "revise/"), {"quote_id": quote_id, **extra}, format="json")


def test_revise_approved_unsent_quote_opens_version_2_and_keeps_history(world):  # noqa: F811
    quote, goods_id = _approved_unsent(world)
    reservation = Reservation.objects.create(
        product=world["rail"], deal=world["deal"], quote_item_id=goods_id, quantity=1
    )
    sheet = _api(world["supply"]).get(_url(world, ""))
    assert sheet.json()["quote"]["can_revise_before_send"] is True
    assert sheet.json()["ready"]["blocker"] == "not_draft"

    response = _revise(world, reason="Клиент просит единицы: лист вместо упаковки")
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["quote"]["version"] == 2 and body["quote"]["state"] == "in_progress"
    assert body["quote"]["number"] == quote.number and body["ready"]["blocker"] == "visas_missing"
    assert body["quote"]["can_revise_before_send"] is False

    quote.refresh_from_db()
    assert quote.status.code == "CLOSED", "версия остаётся в истории, клиенту не уходила"
    assert Quote.objects.get(deal=world["deal"], version=2).status.code == "DRAFT"
    reservation.refresh_from_db()
    assert reservation.status == ReservationStatus.RELEASED
    entry = ActivityLog.objects.get(entity_type="quote", entity_id=quote.pk, event_code="quote.revised_before_send")
    assert entry.user_id == world["supply"].pk and entry.timestamp is not None
    assert entry.event_params["reason"] == "Клиент просит единицы: лист вместо упаковки"
    assert entry.event_params["version"] == 1


def test_reason_is_optional(world):  # noqa: F811
    _approved_unsent(world)
    assert _revise(world).status_code == 200


def test_not_approved_quote_is_refused(world):  # noqa: F811
    _ready(world)  # на утверждении, до решения директора
    quote = Quote.objects.get(deal=world["deal"])
    assert quote.status.code != "READY_TO_SEND"
    response = _revise(world)
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_NOT_READY_TO_SEND"
    assert Quote.objects.filter(deal=world["deal"]).count() == 1


def test_already_sent_quote_points_to_withdraw_and_changes_nothing(world):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    response = _revise(world)
    assert response.status_code == 409, response.json()
    assert response.json()["detail"] == "QUOTE_ALREADY_SENT" and response.json()["use"] == "withdraw"
    quote.refresh_from_db()
    assert quote.status.code == "SENT" and Quote.objects.filter(deal=world["deal"]).count() == 1


def test_other_version_is_refused(world):  # noqa: F811
    quote, _goods = _approved_unsent(world)
    response = _revise(world, quote_id=quote.pk + 999)
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_NOT_READY_TO_SEND"


def test_without_the_right_it_is_forbidden(world):  # noqa: F811
    _approved_unsent(world)
    response = _revise(world, user="accountant")
    assert response.status_code == 403
    assert Quote.objects.get(deal=world["deal"]).status.code == "READY_TO_SEND"


def test_card_flag_follows_the_state(world):  # noqa: F811
    quote, _goods = _approved_unsent(world)
    deal = quote.deal
    assert calc.can_revise_before_send(deal, quote, world["supply"]) is True
    assert calc.can_revise_before_send(deal, quote, world["accountant"]) is False
    _set_quote_status(quote, "SENT")
    quote.refresh_from_db()
    assert calc.can_revise_before_send(deal, quote, world["supply"]) is False


def test_replaced_version_reads_superseded_in_the_card_and_is_not_counted_as_sent(world):  # noqa: F811
    """Версия остаётся в «Закрыто», но слово даёт следующая версия («Заменена версией 2»); клиенту она не уходила."""
    from portal import projections

    from crm.services.calculation import quote_sent_to_client

    quote, _goods = _approved_unsent(world)
    assert _revise(world).status_code == 200
    card = _api(world["supply"]).get(f"/api/v1/crm/quotes/{quote.pk}/")
    assert card.status_code == 200, card.content
    assert card.json()["status_code"] == "CLOSED" and card.json()["superseded_by_version"] == 2
    v2 = Quote.objects.get(deal=world["deal"], version=2)
    assert _api(world["supply"]).get(f"/api/v1/crm/quotes/{v2.pk}/").json()["superseded_by_version"] is None
    quote.refresh_from_db()
    assert quote.deal.stage.code not in ("CLOSED_LOST", "CLOSED"), "заявка не закрыта"
    assert not quote_sent_to_client(quote.deal), "клиенту КП не уходило: счётчики «отправлено» его не считают"
    assert not Quote.objects.filter(projections.client_quotes_q(), pk=quote.pk).exists(), "клиент его не видит"


def test_closed_with_the_request_has_no_replacing_version(world):  # noqa: F811
    quote, _goods = _approved_unsent(world)
    _set_quote_status(quote, "CLOSED")
    card = _api(world["supply"]).get(f"/api/v1/crm/quotes/{quote.pk}/")
    assert card.json()["superseded_by_version"] is None
