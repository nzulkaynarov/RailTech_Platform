"""SEC-CODE-1: the Cabinet login code has a daily bound of wrong tries that a new letter does not reset.

The bound is per address (not per IP), the link from the letter keeps working after the code path is closed, letters are
capped per address per day, and an unknown address answers exactly like a known one.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest import mock

import pytest
from django.core import mail
from django.core.cache import cache
from django.db import connection
from parties.models import Contact
from portal.exceptions import PortalTooManyRequests, PortalValidationError
from portal.models import MagicLinkToken, PortalSession
from portal.services import login_code
from portal.tests.conftest import LOCMEM_BACKEND
from portal.tests.test_portal_login_code import MAGIC_EXCHANGE_URL, MAGIC_LINK_URL, enter, last_code, last_token, wrong

pytestmark = pytest.mark.django_db

# Noon of the server time zone (UTC+5): "the next day" never depends on the hour the suite runs at.
TODAY = datetime(2026, 12, 26, 7, 0, tzinfo=timezone.utc)
TOMORROW = datetime(2026, 12, 27, 7, 0, tzinfo=timezone.utc)


@contextmanager
def at(moment):
    with mock.patch("django.utils.timezone.now", return_value=moment):
        yield


@pytest.fixture
def today():
    with at(TODAY):
        yield


_ips = [0]


@pytest.fixture(autouse=True)
def _env(settings, inline_magic_link_task):
    settings.EMAIL_BACKEND = LOCMEM_BACKEND
    settings.CABINET_URL = "http://cabinet.localhost"
    settings.PORTAL_MAGIC_LINK_MAX_PER_HOUR = 100
    cache.clear()
    mail.outbox.clear()


def request_link(client, email):
    """A request from its own IP, so the per-IP limit of the login endpoints is never in the way."""
    _ips[0] += 1
    return client.post(MAGIC_LINK_URL, {"email": email}, format="json", REMOTE_ADDR=f"10.20.{_ips[0] % 250}.1")


def spend(client, email, times, code_of_letter="000000"):
    """`times` wrong entries, a new letter before every four of them, each one from its own IP."""
    answers = []
    code = code_of_letter
    for number in range(times):
        if number % 4 == 0:
            request_link(client, email)
            code = last_code() if mail.outbox else code_of_letter
        answers.append(enter(client, email, wrong(code), REMOTE_ADDR=f"198.51.100.{number + 1}"))
    return answers


@pytest.mark.usefixtures("today")
def test_a_new_letter_does_not_give_the_day_bound_back(client_contact, anon_portal_client):
    answers = spend(anon_portal_client, client_contact.email, login_code.LOGIN_CODE_MAX_WRONG_PER_DAY)

    assert [a.data["detail"] for a in answers[:-1]] == ["LOGIN_CODE_INVALID"] * 9
    assert (answers[-1].status_code, answers[-1].data["detail"]) == (429, "LOGIN_CODE_DAY_LIMIT")

    request_link(anon_portal_client, client_contact.email)
    right = enter(anon_portal_client, client_contact.email, last_code(), REMOTE_ADDR="203.0.113.9")

    assert (right.status_code, right.data["detail"]) == (429, "LOGIN_CODE_DAY_LIMIT")
    assert not PortalSession.objects.exists()


@pytest.mark.usefixtures("today")
def test_the_link_from_the_letter_still_signs_in_when_the_code_is_closed(client_contact, anon_portal_client):
    spend(anon_portal_client, client_contact.email, login_code.LOGIN_CODE_MAX_WRONG_PER_DAY)
    request_link(anon_portal_client, client_contact.email)

    resp = anon_portal_client.post(MAGIC_EXCHANGE_URL, {"token": last_token()}, format="json")

    assert resp.status_code == 200, resp.content
    assert resp.data["contact"]["id"] == client_contact.id


def test_the_code_works_again_the_next_day(client_contact, anon_portal_client):
    with at(TODAY):
        spend(anon_portal_client, client_contact.email, login_code.LOGIN_CODE_MAX_WRONG_PER_DAY)
    with at(TOMORROW):
        request_link(anon_portal_client, client_contact.email)
        assert enter(anon_portal_client, client_contact.email, last_code()).status_code == 200


@pytest.mark.usefixtures("today")
def test_a_right_code_is_not_counted_as_a_try(settings, client_contact, anon_portal_client):
    settings.PORTAL_MAGIC_LINK_MAX_PER_DAY = 100
    for number in range(login_code.LOGIN_CODE_MAX_WRONG_PER_DAY + 2):
        request_link(anon_portal_client, client_contact.email)
        assert (
            enter(
                anon_portal_client, client_contact.email, last_code(), REMOTE_ADDR=f"192.0.2.{number + 1}"
            ).status_code
            == 200
        )


@pytest.mark.usefixtures("today")
def test_an_unknown_address_meets_the_same_bound_with_the_same_answers(client_contact, anon_portal_client):
    known = spend(anon_portal_client, client_contact.email, 11)
    mail.outbox.clear()
    unknown = spend(anon_portal_client, "ghost@example.test", 11)

    def seen(answers):
        return [(a.status_code, a.data["detail"], a.get("Retry-After")) for a in answers]

    assert seen(known) == seen(unknown)
    assert unknown[-1].data["detail"] == "LOGIN_CODE_DAY_LIMIT"


@pytest.mark.usefixtures("today")
@pytest.mark.parametrize("email", ["azamat.client@example.uz", "ghost@example.test"])
def test_letters_are_capped_per_address_per_day(client_contact, anon_portal_client, email):
    answers = [request_link(anon_portal_client, email) for _ in range(11)]

    assert [a.status_code for a in answers] == [200] * 10 + [429]
    assert answers[-1].data["detail"] == "LOGIN_LINK_DAY_LIMIT"
    assert len(mail.outbox) == (10 if email == client_contact.email else 0)


@pytest.mark.usefixtures("today")
def test_a_new_request_keeps_the_link_of_the_previous_letter(client_contact, anon_portal_client):
    request_link(anon_portal_client, client_contact.email)
    first_code, first_link = last_code(), last_token()
    request_link(anon_portal_client, client_contact.email)
    second_link = last_token()

    assert enter(anon_portal_client, client_contact.email, first_code).status_code == 422
    exchanged = anon_portal_client.post(MAGIC_EXCHANGE_URL, {"token": first_link}, format="json")
    assert exchanged.status_code == 200
    # a sign-in retires the other pending login links of the contact
    other = anon_portal_client.post(MAGIC_EXCHANGE_URL, {"token": second_link}, format="json")
    assert other.status_code == 410


def test_a_lost_counter_is_reported_once_and_not_per_request(client_contact, anon_portal_client, caplog, monkeypatch):
    monkeypatch.setattr(login_code, "_counting_lost_reported", False)
    key = login_code.day_key("login-code", "ghost@example.test")
    with mock.patch.object(login_code.cache, "get", return_value=None):
        for _ in range(3):
            login_code.take_today(key)

    assert len([r for r in caplog.records if "are not being counted" in r.getMessage()]) == 1


# Letters the database folds into Latin `i` and `s`, while the address as written is a different one.
OTHER_SPELLINGS = [("i", "\u0131"), ("s", "\u017f")]
ADDRESS = "isroil.sodiq@example.uz"


@pytest.fixture
def sodiq(client_company):
    return Contact.objects.create(company=client_company, name="Isroil Sodiq", email=ADDRESS)


@pytest.mark.usefixtures("today")
@pytest.mark.parametrize(("plain", "other"), OTHER_SPELLINGS)
def test_another_spelling_of_an_address_never_reaches_the_contacts_code(sodiq, anon_portal_client, plain, other):
    request_link(anon_portal_client, ADDRESS)
    code = last_code()

    wrong_try = enter(anon_portal_client, ADDRESS.replace(plain, other), wrong(code), REMOTE_ADDR="192.0.2.1")
    right_try = enter(anon_portal_client, ADDRESS.replace(plain, other), code, REMOTE_ADDR="192.0.2.2")

    assert [r.data["detail"] for r in (wrong_try, right_try)] == ["LOGIN_CODE_INVALID"] * 2
    assert MagicLinkToken.objects.get(contact=sodiq).code_attempts == 0
    assert not PortalSession.objects.exists()
    assert enter(anon_portal_client, ADDRESS.upper(), code, REMOTE_ADDR="192.0.2.3").status_code == 200


@pytest.mark.usefixtures("today")
@pytest.mark.parametrize(("plain", "other"), OTHER_SPELLINGS)
def test_one_address_is_counted_once_for_letters(sodiq, anon_portal_client, plain, other):
    request_link(anon_portal_client, ADDRESS)

    response = request_link(anon_portal_client, ADDRESS.replace(plain, other))

    assert response.status_code == 200
    assert len(mail.outbox) == 1


@pytest.mark.django_db(transaction=True)
def test_parallel_tries_do_not_go_over_the_day_bound(client_contact, monkeypatch):
    """Twenty entries arrive at once: no more codes are compared than the day allows.

    Every comparison waits for the others, so a check made before the count is written would let all of them through.
    """
    compared = []
    gate = threading.Barrier(login_code.LOGIN_CODE_MAX_WRONG_PER_DAY)

    def slow_redeem(contact, code, ip_address, user_agent):
        compared.append(1)
        try:
            gate.wait(timeout=3)
        except threading.BrokenBarrierError:
            pass
        return None

    monkeypatch.setattr(login_code, "_redeem", slow_redeem)

    def run():
        try:
            login_code.exchange_login_code(client_contact.email, "000000")
        except (PortalValidationError, PortalTooManyRequests):
            pass
        finally:
            connection.close()

    threads = [threading.Thread(target=run) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)

    assert len(compared) == login_code.LOGIN_CODE_MAX_WRONG_PER_DAY
