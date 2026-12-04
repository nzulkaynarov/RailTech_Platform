"""«Ввести строки вручную»: импорт «Не прочитан» открывается пустой таблицей выбранного типа (ADR-0034 §3, ИМП-2)."""

from __future__ import annotations

import pytest
from ai.models import ImportDraft
from ai.services import imports, review
from ai.services.recognition import STATE_UNREADABLE, Recognition
from ai.tests.test_import_recognition import IMPORT_ID, PARSED, parsed_events, registered
from integration.tests import bus_support


@pytest.fixture
def unreadable(monkeypatch):
    monkeypatch.setattr(imports, "enqueue_parse", lambda _id: None)
    imports.apply_registered(registered(type_hint="price_list"))
    assert imports.finish(IMPORT_ID, Recognition(STATE_UNREADABLE, "price_list", [], "no_rows"))
    return ImportDraft.objects.get(import_id=IMPORT_ID)


@pytest.mark.django_db
def test_unreadable_import_opens_as_an_empty_review_and_takes_manual_rows(unreadable):
    before = len(parsed_events())
    view = review.start_manual(IMPORT_ID, "price_list")
    assert (view["state"], view["editable"], view["rows"], view["reason"]) == ("awaiting_review", True, [], None)
    assert view["type"]["code"] == "price_list"
    event = parsed_events()[-1]
    assert len(parsed_events()) == before + 1
    bus_support.assert_matches_contract(event)
    assert (event["type"], event["data"]["state"], event["data"]["reason"]) == (PARSED, "awaiting_review", None)
    row = review.add_row(IMPORT_ID, {"name": "Болт М8", "price": "12"})
    assert row["origin"] == "manual"
    assert review.read(review.load(IMPORT_ID))["counts"]["rows"] == 1


@pytest.mark.django_db
def test_second_call_does_not_publish_again_and_bad_type_is_refused(unreadable):
    review.start_manual(IMPORT_ID, "price_list")
    count = len(parsed_events())
    review.start_manual(IMPORT_ID, "price_list")
    assert len(parsed_events()) == count
    with pytest.raises(review.ReviewError) as bad:
        review.start_manual(IMPORT_ID, "nonsense")
    assert bad.value.code == "type_invalid"


@pytest.mark.django_db
def test_cancelled_import_is_not_reopened_by_hand(unreadable):
    ImportDraft.objects.filter(import_id=IMPORT_ID).update(state=ImportDraft.STATE_CANCELLED)
    with pytest.raises(review.ReviewError) as closed:
        review.start_manual(IMPORT_ID, "price_list")
    assert closed.value.code == "import_closed"
    assert ImportDraft.objects.get(import_id=IMPORT_ID).state == ImportDraft.STATE_CANCELLED
