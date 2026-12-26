"""SEC-AUTH-1: a set-up link serves only an invitee who has never been activated.

A disabled account is re-enabled by CRM provisioning or an administrator, never by a password link; an active
account changes its password through the reset flow.
"""

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from integration.services.provision import provision_crm_user, revoke_crm_user_sessions
from rest_framework.test import APIClient

from accounts.models import Company, CustomUser
from accounts.services.members import create_platform_user, invite_workspace_member

URL = "/api/v1/auth/setup-password/"
CHOSEN_PHRASE = "Str0ng-Pass-9xQ"
PRIOR_PHRASE = "Old-Pass-4kLm"


def _link(user: CustomUser) -> dict:
    return {
        "uid": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": default_token_generator.make_token(user),
        "password": CHOSEN_PHRASE,
    }


def _provisioned_then_disabled() -> CustomUser:
    provision_crm_user({"crm_user_id": 501, "email": "staff@setup.test", "name": "Test Person", "role": "backoffice"})
    revoke_crm_user_sessions(501)
    return CustomUser.objects.get(email="staff@setup.test")


def _provisioned_without_password_then_disabled() -> CustomUser:
    user = _provisioned_then_disabled()
    user.set_unusable_password()
    user.save(update_fields=["password"])
    return user


def _disabled_with_password() -> CustomUser:
    return CustomUser.objects.create_user(
        username="own@setup.test", email="own@setup.test", password=PRIOR_PHRASE, is_active=False
    )


def _disabled_after_signing_in() -> CustomUser:
    user = CustomUser.objects.create(
        username="seen@setup.test", email="seen@setup.test", is_active=False, last_login=timezone.now()
    )
    user.set_unusable_password()
    user.save(update_fields=["password"])
    return user


def _active() -> CustomUser:
    return CustomUser.objects.create_user(username="now@setup.test", email="now@setup.test", password=PRIOR_PHRASE)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_user",
    [
        _provisioned_then_disabled,
        _provisioned_without_password_then_disabled,
        _disabled_with_password,
        _disabled_after_signing_in,
        _active,
    ],
)
def test_setup_link_is_refused_for_an_account_that_was_activated(make_user):
    user = make_user()
    user.refresh_from_db()
    before = (user.is_active, user.password)

    response = APIClient().post(URL, _link(user), format="json")

    assert response.status_code == 400
    # The same answer as for an unknown account: the state of an account is not told.
    assert response.data == {"detail": "SETUP_PASSWORD_INVALID_USER"}
    user.refresh_from_db()
    assert (user.is_active, user.password) == before


def _invited_to_team() -> CustomUser:
    company = Company.objects.create(name="Setup Test Co")
    user, error = invite_workspace_member(company, "invitee@setup.test", "MEMBER")
    assert error is None, error
    return user


def _created_by_operator() -> CustomUser:
    user, error = create_platform_user(email="operator-made@setup.test")
    assert error is None, error
    return user


@pytest.mark.django_db
@pytest.mark.parametrize("invite", [_invited_to_team, _created_by_operator])
def test_invitee_sets_the_first_password(invite):
    user = invite()
    link = _link(user)

    response = APIClient().post(URL, link, format="json")

    assert response.status_code == 200, response.data
    user.refresh_from_db()
    assert user.is_active is True
    assert user.check_password(CHOSEN_PHRASE)
