"""SEC-AUTH-1: the company wizard sends no set-up letter — ERP has no screen to open it on.

The operator is told what to do instead: employees are invited in the Platform, clients to the Cabinet.
"""

import pytest
from django.contrib.messages import get_messages

from accounts.models import Company, CompanyType, CustomUser
from notifications.models import EmailLog

URL = "/admin/accounts/company/wizard/"
CURRENT_STEP = "company_wizard_view-current_step"


def _walk(client, owner_email: str):
    company_type = CompanyType.objects.first() or CompanyType.objects.create(name="Client", code="CLIENT")
    steps = [
        ("requisites", {"name": "Wizard Test Co", "inn": "700000001"}),
        ("contacts", {}),
        ("role", {"types": [company_type.pk]}),
        ("members", {"owner_email": owner_email}),
    ]
    assert client.get(URL).status_code == 200
    for step, fields in steps:
        data = {CURRENT_STEP: step, **{f"{step}-{key}": value for key, value in fields.items()}}
        response = client.post(URL, data)
    assert response.status_code == 302, response.context["form"].errors
    return [str(message) for message in get_messages(response.wsgi_request)]


@pytest.fixture
def operator(client):
    user = CustomUser.objects.create_superuser(username="op@wizard.test", email="op@wizard.test", password=None)
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_new_owner_gets_no_letter_and_the_operator_is_told_what_to_do(operator):
    shown = _walk(operator, "new.owner@wizard.test")

    assert Company.objects.filter(name="Wizard Test Co").exists()
    assert not EmailLog.objects.filter(to_emails__icontains="new.owner@wizard.test").exists()
    assert CustomUser.objects.get(email="new.owner@wizard.test").is_active is False
    assert any("Пригласить сотрудника" in text and "new.owner@wizard.test" in text for text in shown), shown


@pytest.mark.django_db
def test_existing_owner_is_linked_without_a_warning(operator):
    CustomUser.objects.create_user(username="known@wizard.test", email="known@wizard.test", password=None)

    shown = _walk(operator, "known@wizard.test")

    assert not any("Пригласить сотрудника" in text for text in shown), shown
