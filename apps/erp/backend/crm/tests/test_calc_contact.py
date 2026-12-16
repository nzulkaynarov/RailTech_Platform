"""REQ-CONTACT: «Сменить контакт заявки» (`POST /api/v1/calc/<id>/contact/`, `crm.services.calculation.set_request_contact`).

Контакт заявки — только активный человек той же компании; менять может ответственный заявки или держатель `deal.manage`
(как «Закрыть заявку»); смена пишется в журнал заявки (кто, с кого, на кого).
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from parties.models import Contact

from crm.models import ActivityLog, Deal
from crm.tests.test_calc import _api, _url, world  # noqa: F401 — фикстура world

pytestmark = pytest.mark.django_db


def _person(company, name, **extra):
    return Contact.objects.create(company=company, name=name, email=f"{name.lower()}@example.test", **extra)


def _set(world, user, contact_id):  # noqa: F811
    return _api(user).post(_url(world, "contact/"), {"contact_id": contact_id}, format="json")


def _deal(world):  # noqa: F811
    return Deal.objects.get(pk=world["deal"].pk)


def test_owner_changes_the_contact_and_the_journal_keeps_who_from_to(world):  # noqa: F811
    company = world["deal"].company
    old = _person(company, "Old", archived_at=timezone.now())
    new = _person(company, "New")
    Deal.objects.filter(pk=world["deal"].pk).update(contact=old)
    response = _set(world, world["supply"], new.pk)
    assert response.status_code == 200, response.json()
    assert response.json()["contact"] == {
        "id": new.pk,
        "name": "New",
        "is_archived": False,
        "company_id": company.pk,
        "can_change": True,
    }
    assert _deal(world).contact_id == new.pk
    log = ActivityLog.objects.get(deal=world["deal"], event_code="calc.contact_changed")
    assert log.user_id == world["supply"].pk
    assert log.event_params["from_contact_id"] == old.pk and log.event_params["to_contact_id"] == new.pk


def test_the_card_shows_the_contact_and_whether_it_can_be_changed(world):  # noqa: F811
    company = world["deal"].company
    person = _person(company, "Shown")
    Deal.objects.filter(pk=world["deal"].pk).update(contact=person)
    card = _api(world["supply"]).get(_url(world, "request/")).json()["contact"]
    assert card["id"] == person.pk and card["can_change"] is True
    assert _api(world["accountant"]).get(_url(world, "request/")).json()["contact"]["can_change"] is False


def test_rights_follow_closing_a_request(world):  # noqa: F811
    person = _person(world["deal"].company, "Rights")
    assert _set(world, world["accountant"], person.pk).status_code == 403
    assert _deal(world).contact_id != person.pk
    other = Deal.objects.get(pk=world["deal"].pk)
    other.manager = None
    other.save(update_fields=["manager"])
    assert _set(world, world["engineer"], person.pk).status_code == 200  # держатель deal.manage, не ответственный


def test_only_a_person_of_the_same_company_is_accepted(world):  # noqa: F811
    stranger = _person(world["seller"], "Stranger")
    response = _set(world, world["supply"], stranger.pk)
    assert response.status_code == 409 and response.json()["detail"] == "CONTACT_NOT_OF_COMPANY"
    assert _deal(world).contact_id != stranger.pk
    assert not ActivityLog.objects.filter(deal=world["deal"], event_code="calc.contact_changed").exists()


def test_an_archived_or_missing_contact_is_refused(world):  # noqa: F811
    gone = _person(world["deal"].company, "Gone", archived_at=timezone.now())
    assert _set(world, world["supply"], gone.pk).json()["detail"] == "CONTACT_ARCHIVED"
    assert _set(world, world["supply"], 99999999).json()["detail"] == "CONTACT_NOT_OF_COMPANY"
    assert _deal(world).contact_id != gone.pk


def test_the_same_contact_writes_no_journal_row(world):  # noqa: F811
    person = _person(world["deal"].company, "Same")
    Deal.objects.filter(pk=world["deal"].pk).update(contact=person)
    assert _set(world, world["supply"], person.pk).status_code == 200
    assert not ActivityLog.objects.filter(deal=world["deal"], event_code="calc.contact_changed").exists()


def _stage(world, code):  # noqa: F811
    from sales.models import DealStage

    Deal.objects.filter(pk=world["deal"].pk).update(stage=DealStage.objects.get(code=code))


def test_a_lost_request_refuses_the_change_but_a_won_one_allows_it(world):  # noqa: F811
    person = _person(world["deal"].company, "Stage")
    _stage(world, "CLOSED_LOST")
    refused = _set(world, world["supply"], person.pk)
    assert refused.status_code == 409 and refused.json()["detail"] == "REQUEST_CLOSED"
    assert _deal(world).contact_id != person.pk
    assert _api(world["supply"]).get(_url(world, "request/")).json()["contact"]["can_change"] is False
    _stage(world, "CLOSED_WON")  # договор и счёт ещё уходят адресату
    assert _api(world["supply"]).get(_url(world, "request/")).json()["contact"]["can_change"] is True
    assert _set(world, world["supply"], person.pk).status_code == 200
    assert _deal(world).contact_id == person.pk


def test_changing_the_contact_resets_the_stale_pdf_and_the_send_window_shows_the_new_addressee(world):  # noqa: F811
    from sales.services.quote_auto_send import channel_availability

    from crm.models import Quote
    from crm.tests.test_calc import _started

    _started(world)
    company = world["deal"].company
    old = _person(company, "Old")
    new = _person(company, "Fresh")
    Deal.objects.filter(pk=world["deal"].pk).update(contact=old)
    quote = Quote.objects.get(deal=world["deal"])
    Quote.objects.filter(pk=quote.pk).update(pdf_file="quotes/stale-old-addressee.pdf")
    assert channel_availability(Quote.objects.get(pk=quote.pk))["contact_name"] == "Old"

    assert _set(world, world["supply"], new.pk).status_code == 200
    fresh = Quote.objects.get(pk=quote.pk)
    assert not fresh.pdf_file, "готовый PDF с прежним адресатом остался"
    window = channel_availability(fresh)
    assert window["contact_name"] == "Fresh" and window["contact_archived"] is False


def test_a_sent_quote_keeps_its_file_when_the_contact_changes(world):  # noqa: F811
    from crm.models import Quote
    from crm.tests.test_calc import _started

    _started(world)
    quote = Quote.objects.get(deal=world["deal"])
    Quote.objects.filter(pk=quote.pk).update(pdf_file="quotes/sent.pdf", frozen_at=timezone.now())
    person = _person(world["deal"].company, "Later")
    assert _set(world, world["supply"], person.pk).status_code == 200
    assert Quote.objects.get(pk=quote.pk).pdf_file.name == "quotes/sent.pdf"
