"""WAY-2: отказ «нет права действовать» называет коллег компании, у которых оно есть (имя, без почты и телефонов).

Называются только те, кто уже входил в кабинет и может войти сейчас; кто может, но ещё не входил — отдельный список;
никого — менеджер у нас; гостю по ссылке на документ имён нет вовсе; право не снимают у последнего, кто может войти.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from parties.models import Contact
from portal.services import doc_links
from portal.tests.test_doc_links import BASE, _env, quote, verified_client  # noqa: F401

pytestmark = pytest.mark.django_db

ACTIONS = [
    ("post", "/api/portal/v1/quotes/1/accept"),  # принять КП
    ("post", "/api/portal/v1/contracts/1/sign"),  # подписать договор
    ("post", "/api/portal/v1/invoices/1/proofs"),  # оплатить: приложить платёжку
    ("post", "/api/portal/v1/acts/1/accept"),  # принять акт
    ("post", "/api/portal/v1/deliveries/1/accept"),  # принять поставку
]
ME = "/api/portal/v1/me"


def _colleague(company, name, *, entered=True, **flags):
    flags.setdefault("email", f"{name.split()[0].lower()}@example.uz")
    flags.setdefault("phone", "+998900000001")
    if entered:
        flags.setdefault("last_login_at", timezone.now())
    return Contact.objects.create(company=company, name=name, **flags)


def _entered(*contacts):
    for contact in contacts:
        Contact.objects.filter(pk=contact.pk).update(last_login_at=timezone.now())


def _names(people):
    return [p["name"] for p in people]


def _assert_shape(who_can):
    assert set(who_can) == {"holders", "pending", "manager"}
    for person in who_can["holders"] + who_can["pending"]:
        assert set(person) == {"name"}


def _no_contacts_leaked(who_can):
    text = str(who_can)
    assert "@example.uz" not in text and "+99890" not in text


@pytest.mark.parametrize(("method", "url"), ACTIONS)
def test_refusal_names_colleagues_who_can(readonly_portal_client, client_contact, method, url):
    """403 по каждому действию несёт `who_can.holders` с именами коллег с правом; без права и чужих в списке нет."""
    _entered(client_contact)
    _colleague(client_contact.company, "Dilnoza Holder", can_act=True)
    _colleague(client_contact.company, "Jasur Viewer", can_act=False)
    res = getattr(readonly_portal_client, method)(url, data={}, format="json")
    assert res.status_code == 403
    body = res.json()
    assert body["detail"] == "FORBIDDEN"
    assert "Dilnoza Holder" in _names(body["who_can"]["holders"])
    assert "Jasur Viewer" not in _names(body["who_can"]["holders"])
    assert body["who_can"]["pending"] == [] and body["who_can"]["manager"] is None
    _assert_shape(body["who_can"])
    _no_contacts_leaked(body["who_can"])


def test_nobody_holds_the_right_names_the_manager(readonly_portal_client, client_contact):
    """Права нет ни у кого: названа только менеджер у нас (имя и телефон, если есть)."""
    from unittest import mock

    Contact.objects.filter(pk=client_contact.pk).update(can_act=False)
    manager = mock.Mock(is_active=True, is_service=False, email="m@example.uz", phone="+998711234567")
    manager.get_full_name.return_value = "Ilya Manager"
    with (
        mock.patch("portal.services.client_manager.manager_for", return_value=manager),
        mock.patch("portal.services.client_manager.shown_to_client", return_value=True),
    ):
        who = readonly_portal_client.post(ACTIONS[0][1], data={}, format="json").json()["who_can"]
    assert who["holders"] == [] and who["pending"] == []
    assert who["manager"] == {"name": "Ilya Manager", "phone": "+998711234567"}
    assert "grantors" not in who


def test_nobody_and_no_manager_is_null(readonly_portal_client, client_contact):
    Contact.objects.filter(pk=client_contact.pk).update(can_act=False)
    who = readonly_portal_client.post(ACTIONS[0][1], data={}, format="json").json()["who_can"]
    assert who == {"holders": [], "pending": [], "manager": None}


def test_invited_but_never_entered_is_pending_not_named_as_holder(
    readonly_portal_client, client_contact, client_company
):
    Contact.objects.filter(pk=client_contact.pk).update(can_act=False)
    _colleague(client_company, "Invited Never", entered=False, can_act=True, invited_at=timezone.now())
    who = readonly_portal_client.get(ME).json()["who_can"]
    assert who["holders"] == []
    assert _names(who["pending"]) == ["Invited Never"]
    assert who["manager"] is None  # право есть — менеджера не зовём


def test_contact_who_cannot_sign_in_is_not_named_at_all(readonly_portal_client, client_contact, client_company):
    Contact.objects.filter(pk=client_contact.pk).update(can_act=False)
    _colleague(client_company, "Phone Only", email="", phone="+998901112233", can_act=True)
    who = readonly_portal_client.get(ME).json()["who_can"]
    assert "Phone Only" not in str(who)
    assert who["holders"] == [] and who["pending"] == []


def test_telegram_only_contact_who_entered_is_named(readonly_portal_client, client_contact, client_company):
    _entered(client_contact)
    _colleague(client_company, "Tg Holder", email="", can_act=True, telegram_user_id=777000111)
    assert "Tg Holder" in _names(readonly_portal_client.get(ME).json()["who_can"]["holders"])


def test_archived_and_foreign_contacts_are_not_named(
    readonly_portal_client, client_contact, other_contact, client_company
):
    _entered(client_contact)
    _colleague(client_company, "Archived Holder", can_act=True, archived_at=timezone.now())
    names = _names(readonly_portal_client.post(ACTIONS[1][1], data={}, format="json").json()["who_can"]["holders"])
    assert names == [client_contact.name]
    assert other_contact.name not in names


def test_me_carries_who_can(readonly_portal_client, client_contact):
    _entered(client_contact)
    who = readonly_portal_client.get(ME).json()["who_can"]
    assert _names(who["holders"]) == [client_contact.name]
    _assert_shape(who)
    _no_contacts_leaked(who)


def test_me_of_actor_does_not_list_himself(portal_client, client_contact, client_company):
    _colleague(client_company, "Dilnoza Holder", can_act=True)
    assert _names(portal_client.get(ME).json()["who_can"]["holders"]) == ["Dilnoza Holder"]


def test_other_refusals_stay_plain(portal_client):
    res = portal_client.post("/api/portal/v1/quotes/999999/accept", data={"code": "123456"}, format="json")
    assert "who_can" not in res.json()


def test_team_refusals_carry_no_names(readonly_portal_client, client_contact, readonly_contact):
    """`/team/*`: отказ без `who_can` — список держателей права там вводит в заблуждение."""
    _entered(client_contact)
    res = readonly_portal_client.patch(f"/api/portal/v1/team/{readonly_contact.pk}", {"can_act": True}, format="json")
    assert res.status_code == 403
    assert "who_can" not in res.json()


def test_session_of_other_company_gets_only_own_colleagues(other_session, client_contact):
    from django.conf import settings
    from portal.tests.conftest import PortalAPIClient

    _entered(client_contact)
    client = PortalAPIClient()
    client.cookies[settings.PORTAL_SESSION_COOKIE_NAME] = other_session.raw_token
    assert client_contact.name not in str(client.get(ME).json()["who_can"])


def test_me_query_count_does_not_grow_with_team(readonly_portal_client, client_contact, client_company):
    def count():
        with CaptureQueriesContext(connection) as queries:
            readonly_portal_client.get(ME)
        return len(queries)

    before = count()
    for i in range(30):
        _colleague(client_company, f"P{i}", email=f"p{i}@x.uz", can_act=True)
    assert count() == before


# ── гость по ссылке на документ ───────────────────────────────────────────────────────────────────────────────────


def test_guest_verify_has_no_who_can(quote, readonly_contact, client_contact):  # noqa: F811
    quote.deal.contact = readonly_contact
    quote.deal.save()
    link, raw = doc_links.mint_quote_link(quote)
    client, response = verified_client(raw, link)
    assert "who_can" not in response.json()
    assert client_contact.name not in response.content.decode()


def test_guest_act_refusal_has_no_names(quote, readonly_contact, client_contact):  # noqa: F811
    quote.deal.contact = readonly_contact
    quote.deal.save()
    link, raw = doc_links.mint_quote_link(quote)
    client, _ = verified_client(raw, link)
    res = client.post(f"{BASE}/act", {"token": raw, "action": "accept"}, format="json")
    assert res.status_code == 403
    assert "who_can" not in res.json()
    assert client_contact.name not in res.content.decode()


# ── право не снимают у последнего, кто может войти ─────────────────────────────────────────────────────────────────


def test_last_actor_keeps_the_right(portal_client, client_contact, client_company):
    second = _colleague(client_company, "B Admin", can_act=True, is_admin=True)
    ok = portal_client.patch(f"/api/portal/v1/team/{second.pk}", {"can_act": False}, format="json")
    assert ok.status_code == 200
    refused = portal_client.patch(f"/api/portal/v1/team/{client_contact.pk}", {"can_act": False}, format="json")
    assert refused.status_code in (409, 422) and refused.json()["detail"] in (
        "LAST_ACTOR_CANNOT_BE_REMOVED",
        "CANNOT_MODIFY_PRIMARY_CONTACT",
    )
    assert Contact.objects.filter(company=client_company, can_act=True).exists()


def test_last_actor_who_can_sign_in_is_not_replaced_by_phone_only_holder(portal_client, client_contact, client_company):
    """Второй держатель без почты и Telegram войти не может: он не считается, снять право у единственного нельзя."""
    client_contact.is_primary = False
    client_contact.save(update_fields=["is_primary"])
    _colleague(
        client_company, "Second Admin", can_act=False, is_admin=True
    )  # чтобы сработало не правило последнего админа
    _colleague(client_company, "Phone Only", email="", can_act=True)
    res = portal_client.patch(f"/api/portal/v1/team/{client_contact.pk}", {"can_act": False}, format="json")
    assert res.status_code in (409, 422) and res.json()["detail"] == "LAST_ACTOR_CANNOT_BE_REMOVED"


def test_last_actor_cannot_be_deactivated(portal_client, client_contact, client_company):
    other = _colleague(client_company, "Only Holder", can_act=True)
    # Сам отключающий держит право, но войти ему нечем (сессия уже есть): единственный, кто может войти, — Only Holder
    Contact.objects.filter(pk=client_contact.pk).update(email="", telegram_user_id=None)
    res = portal_client.post(f"/api/portal/v1/team/{other.pk}/deactivate", {}, format="json")
    assert res.status_code in (409, 422) and res.json()["detail"] == "LAST_ACTOR_CANNOT_BE_REMOVED"
    other.refresh_from_db()
    assert other.archived_at is None and other.can_act
