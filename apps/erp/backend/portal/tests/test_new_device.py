"""ДВ-6: вход в кабинет с нового устройства — событие журнала безопасности и уведомление администраторам компании.

Устройство — метка в cookie `portal_device`; каждый `PortalAPIClient` — отдельный браузер со своими cookie.
"""

from __future__ import annotations

import re

import pytest
from django.core import mail
from django.db import transaction
from integration.models import CrmClientMapping, CrmContactMapping
from integration.tests import bus_support
from parties.models import Contact
from portal.models import (
    PortalKnownDevice,
    PortalNotice,
    PortalSecurityEvent,
    PortalSession,
    record_portal_security_event,
)
from portal.services import notices
from portal.services.new_device import short_device
from portal.tests.conftest import LOCMEM_BACKEND, PortalAPIClient
from portal.tests.partner_world import make_partner

MAGIC_LINK_URL = "/api/portal/v1/auth/magic-link"
CODE_URL = "/api/portal/v1/auth/code"
LOG = "/api/portal/v1/company/security-log"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


@pytest.fixture(autouse=True)
def _locmem_mail(settings, inline_magic_link_task):
    settings.EMAIL_BACKEND = LOCMEM_BACKEND
    settings.CABINET_URL = "http://cabinet.localhost"


def sign_in(client: PortalAPIClient, email: str, **extra):
    client.post(MAGIC_LINK_URL, {"email": email}, format="json")
    code = re.search(r"(?:Код входа|Login code|Kirish kodi): (\d{6})", mail.outbox[-1].body).group(1)
    response = client.post(CODE_URL, {"email": email, "code": code}, format="json", **extra)
    assert response.status_code == 200, response.content
    return response


def new_device_events():
    return PortalSecurityEvent.objects.filter(event_type=PortalSecurityEvent.EventType.LOGIN_NEW_DEVICE)


def test_first_login_only_remembers_the_device(client_contact):
    office = PortalAPIClient()

    response = sign_in(office, client_contact.email)

    assert re.fullmatch(r"[0-9a-f]{64}", response.cookies["portal_device"].value)
    assert response.cookies["portal_device"]["httponly"]
    assert PortalKnownDevice.objects.filter(contact=client_contact).count() == 1
    assert not new_device_events().exists()


def test_same_device_again_is_quiet(client_contact):
    office = PortalAPIClient()
    sign_in(office, client_contact.email)
    again = sign_in(office, client_contact.email)

    assert "portal_device" not in again.cookies  # метка уже есть — не переставляем
    assert not new_device_events().exists()


def test_new_device_writes_event_and_notifies_admins(client_contact):
    sign_in(PortalAPIClient(), client_contact.email)

    sign_in(PortalAPIClient(), client_contact.email, HTTP_USER_AGENT=CHROME)

    event = new_device_events().get()
    assert event.actor_contact == client_contact and event.details == "Chrome · Windows"
    assert event.session is not None
    notice = PortalNotice.objects.get(kind="new_device_login", contact=client_contact)
    assert notice.params["name"] == client_contact.name and notice.params["device"] == "Chrome · Windows"


def test_admin_ends_the_new_device_session(client_contact):
    office = PortalAPIClient()
    sign_in(office, client_contact.email)
    stranger = PortalAPIClient()
    sign_in(stranger, client_contact.email)
    event = new_device_events().get()
    stranger_session = event.session_id

    row = next(item for item in office.get(LOG).json()["items"] if item["id"] == event.pk)
    assert row["event_type"] == "login_new_device" and row["can_end_session"] is True

    assert office.post(f"{LOG}/{event.pk}/end-session").status_code == 204
    assert not PortalSession.objects.filter(pk=stranger_session).exists()
    assert stranger.get("/api/portal/v1/me").status_code == 401
    again = office.post(f"{LOG}/{event.pk}/end-session")
    assert again.status_code == 409 and again.json()["detail"] == "SESSION_ALREADY_ENDED"
    row = next(item for item in office.get(LOG).json()["items"] if item["id"] == event.pk)
    assert row["can_end_session"] is False
    assert PortalSecurityEvent.objects.filter(event_type="revoke_sessions", target_contact=client_contact).exists()


def test_only_admins_end_sessions(client_contact, readonly_contact):
    sign_in(PortalAPIClient(), client_contact.email)
    sign_in(PortalAPIClient(), client_contact.email)
    event = new_device_events().get()
    colleague = PortalAPIClient()
    sign_in(colleague, readonly_contact.email)

    assert colleague.post(f"{LOG}/{event.pk}/end-session").status_code == 403


def test_short_device_names_browser_and_system():
    assert short_device(CHROME) == "Chrome · Windows"
    assert short_device("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) AppleWebKit/605 Version/17.0 Safari/604.1") == (
        "Safari · iPhone"
    )
    assert short_device("") == ""


def bus_payloads(event_type: str) -> list[dict]:
    return [e["data"]["payload"] for e in bus_support.published() if e["type"] == event_type]


@pytest.mark.parametrize("is_admin", [True, False])
@pytest.mark.parametrize("partner_only", [False, True])
def test_telegram_notice_names_the_section_the_recipient_has(request, partner_only, is_admin):
    """Вход с нового устройства при привязанном Telegram проходит и шлёт боту раздел по модулям компании."""
    contact = request.getfixturevalue("partner_admin" if partner_only else "client_contact")
    CrmClientMapping.objects.create(company=contact.company, crm_client_id=78)
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=501)
    Contact.objects.filter(pk=contact.pk).update(telegram_user_id=700001, is_admin=is_admin, is_primary=True)
    sign_in(PortalAPIClient(), contact.email)

    sign_in(PortalAPIClient(), contact.email)

    [payload] = bus_payloads("uz.railtech.erp.contact.new_device_notice_requested.v1")
    assert payload["place"] == ("profile" if partner_only else "company") + ("" if is_admin else "_sign_ins")
    assert payload["crm_contact_id"] == 501
    assert not bus_payloads("uz.railtech.erp.contact.security_notice_requested.v1")


@pytest.fixture
def partner_admin(db):
    """Администратор и основной контакт компании, у которой есть только партнёрское отношение."""
    _company, contact = make_partner("Demo Supplier", "301000001", "lead@supplier.example")
    contact.is_admin = contact.is_primary = True
    contact.save(update_fields=["is_admin", "is_primary"])
    return contact


def second_sign_in(contact) -> tuple[PortalAPIClient, PortalAPIClient, PortalSecurityEvent]:
    office = PortalAPIClient()
    sign_in(office, contact.email)
    newcomer = PortalAPIClient()
    sign_in(newcomer, contact.email)
    return office, newcomer, new_device_events().get(company=contact.company)


def test_partner_only_company_has_the_journal_and_ends_the_session(partner_admin):
    office, newcomer, event = second_sign_in(partner_admin)
    assert "company" not in office.get("/api/portal/v1/me").json()["modules"]
    assert mail.outbox[-1].body  # письмо уведомления ушло тому же администратору

    row = next(item for item in office.get(LOG).json()["items"] if item["id"] == event.pk)
    assert row["can_end_session"] is True
    assert office.post(f"{LOG}/{event.pk}/end-session").status_code == 204
    assert newcomer.get("/api/portal/v1/me").status_code == 401


def test_primary_contact_without_admin_or_acting_right_keeps_the_journal(partner_admin):
    Contact.objects.filter(pk=partner_admin.pk).update(is_admin=False, can_act=False)
    office, newcomer, event = second_sign_in(partner_admin)

    assert office.get(LOG).status_code == 200
    assert office.post(f"{LOG}/{event.pk}/end-session").status_code == 204
    assert newcomer.get("/api/portal/v1/me").status_code == 401


def other_kinds_of_events(contact) -> None:
    """По записи каждого другого вида журнала: вход, права, реквизиты и прочее."""
    for event_type in PortalSecurityEvent.EventType:
        if event_type != PortalSecurityEvent.EventType.LOGIN_NEW_DEVICE:
            record_portal_security_event(contact.company, event_type, actor_contact=contact)


def journal_types(client: PortalAPIClient) -> set[str]:
    return {item["event_type"] for item in client.get(LOG).json()["items"]}


def test_administrator_reads_the_whole_journal(partner_admin):
    office, _newcomer, _event = second_sign_in(partner_admin)
    other_kinds_of_events(partner_admin)

    assert journal_types(office) == set(PortalSecurityEvent.EventType.values)


def test_primary_contact_without_admin_reads_new_device_sign_ins_only(partner_admin):
    Contact.objects.filter(pk=partner_admin.pk).update(is_admin=False)
    office, newcomer, event = second_sign_in(partner_admin)
    other_kinds_of_events(partner_admin)

    assert journal_types(office) == {"login_new_device"}
    assert office.post(f"{LOG}/{event.pk}/end-session").status_code == 204
    assert newcomer.get("/api/portal/v1/me").status_code == 401
    assert journal_types(office) == {"login_new_device"}  # запись о завершении — тоже администратору


def test_primary_contact_ends_the_administrators_new_device_sign_in(partner_admin):
    """О входе администратора с нового устройства основному контакту сообщают — он может его завершить."""
    primary = Contact.objects.create(
        company=partner_admin.company, name="Primary", email="primary@supplier.example", is_primary=True
    )
    Contact.objects.filter(pk=partner_admin.pk).update(is_primary=False)
    _office, newcomer, event = second_sign_in(partner_admin)
    keeper = PortalAPIClient()
    sign_in(keeper, primary.email)

    assert keeper.post(f"{LOG}/{event.pk}/end-session").status_code == 204
    assert newcomer.get("/api/portal/v1/me").status_code == 401


def test_primary_contact_gets_not_found_for_a_foreign_event(partner_admin, client_contact):
    Contact.objects.filter(pk=client_contact.pk).update(is_admin=False, is_primary=True)
    _office, _newcomer, event = second_sign_in(partner_admin)
    stranger = PortalAPIClient()
    sign_in(stranger, client_contact.email)

    assert stranger.post(f"{LOG}/{event.pk}/end-session").status_code == 404
    assert event.pk not in {item["id"] for item in stranger.get(LOG).json()["items"]}


def notify_new_device(company):
    return notices.notify("new_device_login", company=company, object_id=1, link="/company", dedup="once")


def linked(contact) -> None:
    CrmClientMapping.objects.create(company=contact.company, crm_client_id=78)
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=501)
    Contact.objects.filter(pk=contact.pk).update(telegram_user_id=700001)


def test_rolled_back_notice_publishes_no_telegram_event(partner_admin):
    linked(partner_admin)

    with pytest.raises(RuntimeError), transaction.atomic():
        notify_new_device(partner_admin.company)
        raise RuntimeError("rollback")

    assert not bus_payloads("uz.railtech.erp.contact.new_device_notice_requested.v1")
    assert not PortalNotice.objects.filter(kind="new_device_login").exists()


def test_repeated_notice_publishes_one_telegram_event(partner_admin):
    linked(partner_admin)

    notify_new_device(partner_admin.company)
    notify_new_device(partner_admin.company)

    assert len(bus_payloads("uz.railtech.erp.contact.new_device_notice_requested.v1")) == 1


def test_ordinary_contact_has_no_journal_in_a_partner_company(partner_admin):
    _office, _newcomer, event = second_sign_in(partner_admin)
    colleague = Contact.objects.create(
        company=partner_admin.company, name="Colleague", email="colleague@supplier.example", can_act=True
    )
    other = PortalAPIClient()
    sign_in(other, colleague.email)

    for response in (other.get(LOG), other.post(f"{LOG}/{event.pk}/end-session")):
        assert response.status_code == 403 and response.json()["detail"] == "ADMIN_REQUIRED"


def test_foreign_company_event_is_not_found(partner_admin, client_contact):
    _office, _newcomer, event = second_sign_in(partner_admin)
    stranger = PortalAPIClient()
    sign_in(stranger, client_contact.email)

    assert stranger.post(f"{LOG}/{event.pk}/end-session").status_code == 404
