"""`portal_letters_recheck`: stored Cabinet letters are re-evaluated by their sender or addressee as EDS reports it."""

from __future__ import annotations

import datetime
import uuid
from io import StringIO

import httpx
import pytest
from django.core.management import CommandError, call_command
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
    """Five rows of one company and what EDS says about each of them."""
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
        "unknown": _row(first, number="OUT-004/26"),
        "received": received,
    }
    answers = {
        str(rows["stays"].eds_id): {"erp_company_id": first.pk, "inn": None},
        str(rows["moves"].eds_id): {"erp_company_id": None, "inn": second.inn},
        str(rows["removed"].eds_id): {"erp_company_id": None, "inn": None},
        str(received.eds_id): {"erp_company_id": first.pk, "inn": first.inn},
    }

    def fake_get(url, headers, timeout):
        assert headers["Authorization"] == "Bearer erp-to-eds-test-token"
        eds_id = url.removeprefix("http://eds.test/api/v1/service/letters/").removesuffix("/party")
        if eds_id not in answers:
            return httpx.Response(404)
        return httpx.Response(200, json={"direction": "out", **answers[eds_id]})

    monkeypatch.setattr(letters.httpx, "get", fake_get)
    return {"first": first, "second": second, "rows": rows}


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
        "letters checked: 5",
        "stay with the company: 2",
        "move to another company: 1",
        "removed from the Cabinet: 1",
        "project link detached: 1",
        "unknown to EDS, left as is: 1",
        "EDS did not answer, left as is: 0",
    ]
    assert _state() == before
    for private in ("OUT-00", "IN-104", "Private", "Second", "300000777"):
        assert private not in output


def test_apply_moves_removes_and_reopens_the_incoming_letter(world):
    rows = world["rows"]
    _run("--apply")
    assert not PortalLetter.objects.filter(pk=rows["removed"].pk).exists()
    moved = PortalLetter.objects.get(pk=rows["moves"].pk)
    assert (moved.company, moved.deal) == (world["second"], None)
    assert PortalLetter.objects.get(pk=rows["stays"].pk).deal is not None
    assert PortalLetter.objects.get(pk=rows["unknown"].pk).company == world["first"]
    received = PortalLetter.objects.get(pk=rows["received"].pk)
    assert (received.state, received.reply_number) == (LetterState.REGISTERED, "")
    assert "removed from the Cabinet: 0" in _run("--apply")


def test_eds_failure_leaves_rows_and_fails_the_run(world, monkeypatch):
    before = _state()
    monkeypatch.setattr(letters.httpx, "get", lambda url, headers, timeout: httpx.Response(500))
    with pytest.raises(CommandError, match="not checked: 5"):
        _run("--apply")
    assert _state() == before
