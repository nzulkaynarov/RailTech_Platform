"""SEC-ERP-1: letters with a sign-in link, a one-time code or a reset link keep their system text."""

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CustomUser
from notifications.emails import _render_bodies
from notifications.models import EmailTemplate

pytestmark = pytest.mark.django_db

PROTECTED = [
    "portal_magic_link",
    "portal_invitation",
    "quote_acceptance_code",
    "document_link_code",
    "reset_password",
    "setup_password",
    "invite_member",
    "account_created_by_operator",
]
SECRET = "one-time-value"
CONTEXT = {
    name: f"https://app.example.com/{SECRET}" for name in ("login_url", "invite_url", "setup_url", "reset_url")
} | {"code": SECRET, "login_code": SECRET, "token": SECRET, "new_kind_url": SECRET, "contact_name": "Алиса"}


@pytest.fixture
def client():
    admin = CustomUser.objects.create_user(
        email="ops@example.com", username="ops@example.com", password="x", is_superuser=True
    )
    api = APIClient()
    api.force_authenticate(admin)
    return api


def row(key, **kwargs):
    values = {"subject": "DB SUBJECT", "text_body": "DB TEXT", "html_body": "<p>DB</p>", "is_active": True} | kwargs
    return EmailTemplate.objects.create(key=key, **values)


@pytest.mark.parametrize("key", PROTECTED)
def test_stored_row_of_a_protected_letter_is_not_used(key):
    context = CONTEXT | {"first_name": "Алиса", "company_name": "ООО «Пример»", "expires_minutes": 10}
    system_text = _render_bodies(key, context)

    row(key)

    assert _render_bodies(key, context) == system_text


@pytest.mark.parametrize("key", PROTECTED)
def test_protected_letter_cannot_be_created_or_activated(client, key):
    body = {"key": key, "subject": "S", "html_body": "<p>h</p>", "text_body": "t", "is_active": True}

    created = client.post(reverse("admin-email-template-list"), body, format="json")

    assert created.status_code == 400, created.content
    assert created.json()["detail"] == "EMAIL_TEMPLATE_PROTECTED"
    assert created.json()["message"] == "Системное письмо со ссылкой входа — текст не меняется"
    assert not EmailTemplate.objects.exists()

    stored = row(key, is_active=False)
    url = reverse("admin-email-template-detail", args=[stored.pk])
    activated = client.patch(url, {"is_active": True}, format="json")

    assert activated.status_code == 400, activated.content
    stored.refresh_from_db()
    assert stored.is_active is False


def test_ordinary_row_cannot_be_renamed_to_a_protected_key(client):
    stored = row("quote_sent")
    url = reverse("admin-email-template-detail", args=[stored.pk])

    assert client.patch(url, {"key": "portal_magic_link"}, format="json").status_code == 400


def test_old_protected_row_can_be_switched_off(client):
    stored = row("portal_magic_link")
    url = reverse("admin-email-template-detail", args=[stored.pk])

    assert client.patch(url, {"is_active": False}, format="json").status_code == 200


def test_list_marks_protected_keys(client):
    row("portal_magic_link")
    row("quote_sent")

    listed = client.get(reverse("admin-email-template-list")).json()

    rows = listed["results"] if isinstance(listed, dict) else listed
    assert {r["key"]: r["protected"] for r in rows} == {"portal_magic_link": True, "quote_sent": False}


def test_ordinary_row_gets_no_one_time_values():
    names = "".join(f"{{{{ {name} }}}}" for name in CONTEXT if name != "contact_name")
    row(
        "quote_sent",
        subject="S " + names,
        text_body="Hello {{ contact_name }} " + names + " {{ public_link }} {{ frontend_url }}",
        html_body="<p>{{ contact_name }}</p>" + names + "{% debug %}",
    )
    context = CONTEXT | {"public_link": "https://cabinet.example.com/d/doc", "frontend_url": "https://app.example.com"}

    subject, text_body, html_body = _render_bodies("quote_sent", context)

    assert SECRET not in subject + text_body + html_body
    assert "Hello Алиса" in text_body
    assert "https://cabinet.example.com/d/doc https://app.example.com" in text_body


NEW_NAMES = ("brand_new_value", "login_link", "password", "otp", "LOGIN_URL")


def test_a_context_name_that_is_not_listed_is_closed():
    names = "".join(f"{{{{ {name} }}}}" for name in NEW_NAMES)
    body = names + "{{ nested.login_url }}{{ public_link.login_url }}|{{ public_link }}|{{ recipient_name }}"
    row("quote_sent", subject="S " + names, text_body=body, html_body=body)
    context = {name: SECRET for name in NEW_NAMES} | {
        "nested": {"login_url": SECRET},
        "public_link": "https://cabinet.example.com/d/doc",
        "recipient_name": {"login_url": SECRET},
    }

    subject, text_body, html_body = _render_bodies("quote_sent", context)

    assert SECRET not in subject + text_body + html_body
    assert "|https://cabinet.example.com/d/doc|" in text_body


def test_list_rows_keep_only_their_listed_fields():
    row(
        "price_request",
        text_body="{% for line in lines %}{{ line.name }} {{ line.quantity }} {{ line.token }}{% endfor %}",
    )
    context = {"lines": [{"name": "Колесо", "quantity": "4", "token": SECRET}, SECRET]}

    _, text_body, _ = _render_bodies("price_request", context)

    assert "Колесо 4" in text_body
    assert SECRET not in text_body
