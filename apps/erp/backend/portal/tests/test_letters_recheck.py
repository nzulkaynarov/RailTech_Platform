"""`portal_letters_recheck`: stored Cabinet letters are re-evaluated by their sender or addressee as EDS reports it."""

from __future__ import annotations

import datetime
import threading
import uuid
from io import StringIO

import httpx
import pytest
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone
from integration.tests.world import make_company, make_deal
from portal.models import LetterDirection, LetterState, PortalLetter
from portal.services import letters

pytestmark = pytest.mark.django_db


def _row(company, direction=LetterDirection.OUT, **extra) -> PortalLetter:
    return PortalLetter.objects.create(
        company=company,
        direction=direction,
        state=extra.pop("state", LetterState.SENT),
        eds_id=uuid.uuid4(),
        number=extra.pop("number", "OUT-007/26"),
        subject="Private subject",
        date=datetime.date(2026, 11, 16),
        registered_at=timezone.now(),
        **extra,
    )


@pytest.fixture
def world(settings, monkeypatch):
    """Six rows of one company and what EDS says about each of them."""
    settings.SERVICE_TOKEN_ERP_TO_EDS = "erp-to-eds-test-token"
    settings.EDS_INTERNAL_URL = "http://eds.test"
    first = make_company(inn="300000777")
    second = make_company(name="Second addressee", inn="200000001", crm_client_id=None)
    deal = make_deal(first)
    received = _row(
        first, LetterDirection.IN, number="IN-104/26", state=LetterState.ANSWERED, reply_number="OUT-002/26"
    )
    rows = {
        "stays": _row(first, deal=deal),
        "moves": _row(first, number="OUT-002/26", deal=deal, in_reply_to_eds_id=received.eds_id),
        "removed": _row(first, number="OUT-003/26", deal=deal),
        "unidentified": _row(first, number="OUT-005/26"),
        "unknown": _row(first, number="OUT-004/26"),
        "received": received,
    }
    answers = {
        str(rows["stays"].eds_id): {"erp_company_id": first.pk, "inn": None},
        str(rows["moves"].eds_id): {"erp_company_id": None, "inn": second.inn},
        str(rows["removed"].eds_id): {"erp_company_id": None, "inn": "200000999"},
        str(rows["unidentified"].eds_id): {"erp_company_id": None, "inn": None},
        str(received.eds_id): {"erp_company_id": first.pk, "inn": first.inn},
    }

    def fake_get(url, headers, timeout):
        assert headers["Authorization"] == "Bearer erp-to-eds-test-token"
        eds_id = url.removeprefix("http://eds.test/api/v1/service/letters/").removesuffix("/party")
        if eds_id not in answers:
            return httpx.Response(200, json={"found": False, "direction": None, "erp_company_id": None, "inn": None})
        return httpx.Response(200, json={"found": True, "direction": "out", **answers[eds_id]})

    monkeypatch.setattr(letters.httpx, "get", fake_get)
    return {"first": first, "second": second, "rows": rows, "answers": answers}


def _run(*args: str) -> str:
    out = StringIO()
    call_command("portal_letters_recheck", *args, stdout=out)
    return out.getvalue()


def _state() -> list[tuple]:
    return list(PortalLetter.objects.order_by("pk").values_list("pk", "company_id", "deal_id", "state", "reply_number"))


def test_dry_run_counts_and_changes_nothing(world):
    before = _state()
    output = _run()
    assert output.splitlines() == [
        "mode: dry-run",
        "letters checked: 6",
        "stay with the company: 2",
        "move to another company: 1",
        "to remove, the party has no company here: 1",
        "party not identified (no company link, no INN): 1",
        "not identified rows: kept",
        "project link detached: 1",
        "unknown to EDS, left as is: 1",
        "changed meanwhile, left as is: 0",
        "EDS did not answer, left as is: 0",
        "rows changed: 0",
    ]
    assert _state() == before
    for private in ("OUT-00", "IN-104", "Private", "Second", "300000777", "200000999"):
        assert private not in output


def test_apply_keeps_unidentified_rows_and_reopens_the_incoming_letter(world):
    rows = world["rows"]
    assert "rows changed: 2" in _run("--apply")
    assert not PortalLetter.objects.filter(pk=rows["removed"].pk).exists()
    assert PortalLetter.objects.get(pk=rows["unidentified"].pk).company == world["first"]
    moved = PortalLetter.objects.get(pk=rows["moves"].pk)
    assert (moved.company, moved.deal) == (world["second"], None)
    assert PortalLetter.objects.get(pk=rows["stays"].pk).deal is not None
    assert PortalLetter.objects.get(pk=rows["unknown"].pk).company == world["first"]
    received = PortalLetter.objects.get(pk=rows["received"].pk)
    assert (received.state, received.reply_number) == (LetterState.REGISTERED, "")
    again = _run("--apply")
    for line in ("move to another company: 0", "to remove, the party has no company here: 0", "rows changed: 0"):
        assert line in again


def test_unidentified_rows_are_removed_only_on_demand(world):
    rows = world["rows"]
    output = _run("--apply", "--remove-unidentified")
    assert "not identified rows: removed" in output and "rows changed: 3" in output
    assert not PortalLetter.objects.filter(pk=rows["unidentified"].pk).exists()


def test_help_warns_that_removal_is_final():
    from portal.management.commands.portal_letters_recheck import Command

    text = Command().create_parser("manage.py", "portal_letters_recheck").format_help()
    assert "--remove-unidentified" in text and "cannot be undone" in " ".join(text.split())


@pytest.mark.parametrize("body", [{"code": "NOT_FOUND", "message": "x"}, None])
def test_eds_without_the_party_route_fails_and_changes_nothing(world, monkeypatch, body):
    before = _state()
    answer = httpx.Response(404, json=body) if body else httpx.Response(404, text="not found")
    monkeypatch.setattr(letters.httpx, "get", lambda url, headers, timeout: answer)
    with pytest.raises(CommandError, match="EDS has no letter party route"):
        _run("--apply")
    assert _state() == before


def test_eds_failure_midway_reports_what_was_changed(world, monkeypatch):
    answering = letters.httpx.get
    failing = str(world["rows"]["removed"].eds_id)

    def flaky(url, headers, timeout):
        return httpx.Response(500) if failing in url else answering(url, headers, timeout)

    monkeypatch.setattr(letters.httpx, "get", flaky)
    out = StringIO()
    with pytest.raises(CommandError, match="not checked: 1; rows changed: 1"):
        call_command("portal_letters_recheck", "--apply", stdout=out)
    assert "rows changed: 1" in out.getvalue()
    assert PortalLetter.objects.filter(pk=world["rows"]["removed"].pk).exists()


def test_eds_failure_leaves_rows_and_fails_the_run(world, monkeypatch):
    before = _state()
    monkeypatch.setattr(letters.httpx, "get", lambda url, headers, timeout: httpx.Response(500))
    with pytest.raises(CommandError, match="not checked: 6; rows changed: 0"):
        _run("--apply")
    assert _state() == before


@pytest.mark.django_db(transaction=True)
def test_apply_does_not_overwrite_a_row_that_an_event_is_changing(world, monkeypatch):
    """The event holds the row in its transaction while EDS answers the command: the command waits for the row,
    sees that it changed and leaves it. Mutation check: without `select_for_update` the command writes over the event.
    """
    rows, second = world["rows"], world["second"]
    target = rows["removed"]
    third = make_company(name="Third", inn="400000001", crm_client_id=None)
    locked = threading.Event()
    answering = letters.httpx.get

    def event_in_flight():
        try:
            with transaction.atomic():
                row = PortalLetter.objects.select_for_update().get(pk=target.pk)
                row.company = third
                row.save()
                locked.set()
                threading.Event().wait(1.0)
        finally:
            connection.close()

    worker = threading.Thread(target=event_in_flight)

    def answer(url, headers, timeout):
        if str(target.eds_id) in url:
            worker.start()
            assert locked.wait(10)
        return answering(url, headers, timeout)

    monkeypatch.setattr(letters.httpx, "get", answer)
    world["answers"][str(target.eds_id)] = {"erp_company_id": second.pk, "inn": None}
    output = _run("--apply")
    worker.join()
    assert PortalLetter.objects.get(pk=target.pk).company == third
    assert "changed meanwhile, left as is: 1" in output
