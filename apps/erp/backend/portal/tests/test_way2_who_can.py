"""WAY-2: отказ «нет права действовать» называет коллег компании, у которых оно есть (имя, без почты и телефона)."""

from __future__ import annotations

import pytest
from parties.models import Contact
from portal.tests.conftest import make_portal_session

pytestmark = pytest.mark.django_db

ACTIONS = [
    ("post", "/api/portal/v1/quotes/1/accept"),  # принять КП
    ("post", "/api/portal/v1/contracts/1/sign"),  # подписать договор
    ("post", "/api/portal/v1/invoices/1/proofs"),  # оплатить: приложить платёжку
    ("post", "/api/portal/v1/acts/1/accept"),  # принять акт
    ("post", "/api/portal/v1/deliveries/1/accept"),  # принять поставку
]


def _colleague(company, name, **flags):
    flags.setdefault("email", f"{name.split()[0].lower()}@example.uz")
    flags.setdefault("phone", "+998900000001")
    return Contact.objects.create(company=company, name=name, **flags)


def _assert_names_only(who_can):
    for person in who_can["holders"] + who_can["grantors"]:
        assert set(person) == {"name"}


def _no_contacts_leaked(res):
    body = str(res.json().get("who_can"))
    assert "@example.uz" not in body
    assert "+99890" not in body


@pytest.mark.parametrize(("method", "url"), ACTIONS)
def test_refusal_names_colleagues_who_can(readonly_portal_client, client_contact, method, url):
    """403 по каждому действию несёт `who_can.holders` с именами коллег с правом; чужих и без права в списке нет."""
    _colleague(client_contact.company, "Dilnoza Holder", can_act=True)
    _colleague(client_contact.company, "Jasur Viewer", can_act=False)
    res = getattr(readonly_portal_client, method)(url, data={}, format="json")
    assert res.status_code == 403
    body = res.json()
    assert body["detail"] == "FORBIDDEN"
    names = [p["name"] for p in body["who_can"]["holders"]]
    assert "Dilnoza Holder" in names and "Jasur Viewer" not in names
    assert body["who_can"]["grantors"] == []  # держатели есть — выдавать право не нужно
    _assert_names_only(body["who_can"])
    _no_contacts_leaked(res)


def test_refusal_names_grantors_when_nobody_can(readonly_portal_client, client_contact, readonly_contact):
    """Права нет ни у кого: отказ называет администраторов компании, которые могут его выдать."""
    client_contact.can_act = False
    client_contact.save(update_fields=["can_act"])  # client_contact — администратор
    res = readonly_portal_client.post(ACTIONS[0][1], data={}, format="json")
    assert res.status_code == 403
    who = res.json()["who_can"]
    assert who["holders"] == []
    assert [p["name"] for p in who["grantors"]] == [client_contact.name]
    _assert_names_only(who)
    _no_contacts_leaked(res)


def test_archived_and_foreign_contacts_are_not_named(
    readonly_portal_client, client_contact, other_contact, client_company
):
    from django.utils import timezone

    _colleague(client_company, "Archived Holder", can_act=True, archived_at=timezone.now())
    res = readonly_portal_client.post(ACTIONS[1][1], data={}, format="json")
    names = [p["name"] for p in res.json()["who_can"]["holders"]]
    assert names == [client_contact.name]
    assert other_contact.name not in names


def test_me_carries_who_can(readonly_portal_client, client_contact):
    res = readonly_portal_client.get("/api/portal/v1/me")
    assert res.status_code == 200
    who = res.json()["who_can"]
    assert [p["name"] for p in who["holders"]] == [client_contact.name]
    _assert_names_only(who)
    _no_contacts_leaked(res)


def test_me_of_actor_does_not_list_himself(portal_client, client_contact, client_company):
    _colleague(client_company, "Dilnoza Holder", can_act=True)
    names = [p["name"] for p in portal_client.get("/api/portal/v1/me").json()["who_can"]["holders"]]
    assert names == ["Dilnoza Holder"]


def test_other_refusals_stay_plain(portal_client, other_session):
    """Отказ, не связанный с правом действовать (чужая сущность — 404), `who_can` не получает."""
    res = portal_client.post("/api/portal/v1/quotes/999999/accept", data={"code": "123456"}, format="json")
    assert "who_can" not in res.json()


def test_session_of_other_company_gets_only_own_colleagues(client_session, other_contact, client_contact):
    other = make_portal_session(other_contact, other_contact.company, "telegram")
    from portal.tests.conftest import PortalAPIClient
    from django.conf import settings

    client = PortalAPIClient()
    client.cookies[settings.PORTAL_SESSION_COOKIE_NAME] = other.raw_token
    names = [p["name"] for p in client.get("/api/portal/v1/me").json()["who_can"]["holders"]]
    assert client_contact.name not in names
