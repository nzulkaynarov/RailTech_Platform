"""CP-ADD-PERSON / INVITE-REVOKE: менеджер CRM отзывает неиспользованное приглашение в Кабинет.

Отзыв гасит ссылку и код приглашения (`used_at`, как `issue_login` гасит прежние): вход по ним после отзыва отказан. Вход, который
клиент запросил сам, не страдает. Если человек уже вошёл — отозвать нельзя (есть приостановка доступа). В журнале действий ERP —
запись.
"""

from __future__ import annotations

import re
import uuid

import pytest
from django.core import mail
from integration.tests import bus_support
from integration.tests.test_handoff import handoff, payload
from parties.models import CompanyType, Contact
from portal.models import MagicLinkToken, PortalSession
from portal.services.invitation import invite_contact
from portal.tests.conftest import PortalAPIClient
from rest_framework.test import APIClient

from crm.models import ActivityLog

SERVICE_TOKEN = "test-crm-to-erp-token"
CODE_URL = "/api/portal/v1/auth/code"
MAGIC_EXCHANGE_URL = "/api/portal/v1/auth/magic"
CRM_CLIENT = 1001


@pytest.fixture(autouse=True)
def integration_env(settings):
    settings.SERVICE_TOKEN_CRM_TO_ERP = [SERVICE_TOKEN]
    settings.CABINET_URL = "http://cabinet.localhost"
    CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})


@pytest.fixture
def api():
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {SERVICE_TOKEN}")
    return client


def revoke(api, body=None, crm_client_id=CRM_CLIENT):
    return api.post(
        f"/api/integration/v1/clients/{crm_client_id}/invite/revoke",
        body or {"requested_by": "Менеджер Демо"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )


def invited(api):
    """Клиент передан, письмо-приглашение ушло; возвращает сырые ссылку и код из письма."""
    assert handoff(api, payload(channels=("email",))).status_code == 201
    letter = mail.outbox[-1].body
    token = re.search(r"/auth/magic#token=([\w-]+)", letter).group(1)
    code = re.search(r"(?:Код входа|Login code|Kirish kodi): (\d{6})", letter).group(1)
    bus_support.reset()
    return token, code


@pytest.mark.django_db
def test_revoked_invitation_link_and_code_no_longer_log_in(api):
    token, code = invited(api)
    contact = Contact.objects.get()
    portal = PortalAPIClient()

    resp = revoke(api)

    assert resp.status_code == 200
    assert resp.json() == {"revoked": 1}
    assert not MagicLinkToken.objects.filter(
        contact=contact, purpose=MagicLinkToken.PURPOSE_INVITE, used_at__isnull=True
    ).exists()
    assert portal.post(MAGIC_EXCHANGE_URL, {"token": token}, format="json").status_code == 410
    assert portal.post(CODE_URL, {"email": contact.email, "code": code}, format="json").status_code == 422
    assert not PortalSession.objects.filter(contact=contact).exists()


@pytest.mark.django_db
def test_revoke_is_written_to_the_action_journal(api):
    invited(api)

    revoke(api, {"requested_by": "Менеджер Демо"})

    entry = ActivityLog.objects.get(event_code="admin.company.invitation_revoked")
    assert entry.action == "Приглашение в Кабинет отозвано"
    assert "Менеджер Демо" in entry.detail


@pytest.mark.django_db
def test_the_used_invitation_cannot_be_revoked(api):
    token, _ = invited(api)
    portal = PortalAPIClient()
    assert portal.post(MAGIC_EXCHANGE_URL, {"token": token}, format="json").status_code == 200

    resp = revoke(api)

    assert resp.status_code == 409
    assert resp.json()["detail"] == "INVITE_USED"


@pytest.mark.django_db
def test_nothing_to_revoke_when_it_was_already_revoked(api):
    invited(api)
    assert revoke(api).status_code == 200

    again = revoke(api)

    assert again.status_code == 409
    assert again.json()["detail"] == "INVITE_NOT_ACTIVE"


@pytest.mark.django_db
def test_login_link_requested_by_the_client_survives_the_revoke(api):
    """Отзыв касается только приглашения: ссылка входа, запрошенная клиентом, остаётся рабочей."""
    invited(api)
    contact = Contact.objects.get()
    from portal.services.login_code import LOGIN_LINK_TTL, issue_login

    issued = issue_login(contact, MagicLinkToken.PURPOSE_LOGIN, LOGIN_LINK_TTL)

    assert revoke(api).status_code == 200

    exchanged = PortalAPIClient().post(MAGIC_EXCHANGE_URL, {"token": issued.raw_token}, format="json")
    assert exchanged.status_code == 200


@pytest.mark.django_db
def test_unknown_client_is_404(api):
    assert revoke(api, crm_client_id=999).status_code == 404


@pytest.mark.django_db
def test_service_revokes_only_the_given_contact(api):
    invited(api)
    contact = Contact.objects.get()
    other = Contact.objects.create(company=contact.company, name="Другой Демо", email="other@example.test")
    invite_contact(other, channel="email")

    from portal.services.invitation import revoke_invitation

    assert revoke_invitation(contact) == 1
    assert MagicLinkToken.objects.filter(contact=other, used_at__isnull=True).count() == 1


@pytest.mark.django_db
def test_contact_of_another_company_is_refused_and_nothing_changes(api):
    """Чужой `crm_contact_id` (контакт другой компании) — 404, ссылки того контакта живы."""
    invited(api)
    assert handoff(api, payload(crm_client_id=2002, inn="987654321", email="other@client.uz")).status_code == 201
    foreign = Contact.objects.exclude(company__crm_client_mapping__crm_client_id=CRM_CLIENT).get()
    before = MagicLinkToken.objects.filter(used_at__isnull=True).count()

    resp = revoke(api, {"crm_contact_id": 20021, "requested_by": "Менеджер Демо"})

    assert resp.status_code == 404
    assert MagicLinkToken.objects.filter(used_at__isnull=True).count() == before
    assert MagicLinkToken.objects.filter(contact=foreign, used_at__isnull=True).exists()
    assert not ActivityLog.objects.filter(event_code="admin.company.invitation_revoked").exists()


@pytest.mark.django_db
def test_issued_before_spares_a_link_issued_later(api):
    """Отзыв записи не гасит ссылку приглашения, выпущенную позже этой записи (параллельный повтор)."""
    from django.utils import timezone

    invited(api)
    contact = Contact.objects.get()
    mark = timezone.now()
    from portal.services.invitation import InviteRevokeError, revoke_invitation
    from portal.services.login_code import INVITE_LINK_TTL, issue_login

    later = issue_login(contact, MagicLinkToken.PURPOSE_INVITE, INVITE_LINK_TTL)  # гасит прежнюю, выпускает новую

    with pytest.raises(InviteRevokeError) as refused:
        revoke_invitation(contact, issued_before=mark)

    assert refused.value.code == "INVITE_NOT_ACTIVE"
    assert PortalAPIClient().post(MAGIC_EXCHANGE_URL, {"token": later.raw_token}, format="json").status_code == 200
