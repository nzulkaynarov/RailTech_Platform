"""SRV-LIMITS-3: обновление сессии считается на человека; без действующего refresh-токена — на адрес."""

import pytest
from django.conf import settings
from django.core.cache import cache
from rest_framework.test import APIClient

from accounts.models import CustomUser
from accounts.services.tokens import refresh_for

pytestmark = pytest.mark.django_db

REFRESH = "/api/v1/auth/token/refresh/"


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _user(number: int) -> CustomUser:
    return CustomUser.objects.create(
        username=f"staff{number}@example.com", email=f"staff{number}@example.com", is_superuser=True
    )


def _signed_in(user: CustomUser) -> APIClient:
    client = APIClient()
    client.cookies[settings.REFRESH_COOKIE_NAME] = str(refresh_for(user))
    return client


def _refresh(client: APIClient, times: int, **extra) -> list[int]:
    return [client.post(REFRESH, **extra).status_code for _ in range(times)]


def test_nine_people_behind_one_address_are_not_refused():
    clients = [_signed_in(_user(number)) for number in range(9)]

    statuses = [status for client in clients for status in _refresh(client, 8)]

    assert statuses == [200] * 72


def test_one_person_has_a_limit_of_their_own():
    person, other = _user(1), _user(2)

    assert _refresh(_signed_in(person), 65) == [200] * 60 + [429] * 5
    # другое устройство того же человека — тот же счётчик, чужой — свой
    assert _refresh(_signed_in(person), 1) == [429]
    assert _refresh(_signed_in(other), 1) == [200]


def test_an_unreadable_body_does_not_drop_the_request_from_the_count():
    user = _user(1)
    client = _signed_in(user)

    statuses = [client.post(REFRESH, '{"refresh": ', content_type="application/json").status_code for _ in range(61)]

    assert statuses == [200] * 60 + [429]


def _forged(user):
    return str(refresh_for(user))[:-6] + "AAAAAA"


def _expired(user):
    token = refresh_for(user)
    token.set_exp(lifetime=-token.lifetime)
    return str(token)


def _spent(user):
    token = refresh_for(user)
    token.blacklist()
    return str(token)


def _revoked(user):
    token = str(refresh_for(user))
    user.token_version += 1
    user.save(update_fields=["token_version"])
    return token


def _access(user):
    return str(refresh_for(user).access_token)


@pytest.mark.parametrize("make", [_forged, _expired, _spent, _revoked, _access])
@pytest.mark.parametrize("carrier", ["cookie", "body"])
def test_a_token_that_does_not_verify_is_limited_by_address(make, carrier):
    user = _user(1)
    token = make(user)
    user.refresh_from_db()

    def attempt(**extra) -> int:
        client = APIClient()
        if carrier == "cookie":
            client.cookies[settings.REFRESH_COOKIE_NAME] = token
            return client.post(REFRESH, **extra).status_code
        return client.post(REFRESH, {"refresh": token}, format="json", **extra).status_code

    assert [attempt() for _ in range(25)] == [401] * 20 + [429] * 5
    # счётчик человека не тронут, и другой адрес считается отдельно
    assert _refresh(_signed_in(user), 60) == [200] * 60
    assert attempt(REMOTE_ADDR="192.0.2.7") == 401


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("{}", "application/json"),
        ('{"refresh": "not-a-token"}', "application/json"),
        ('{"refresh": 1}', "application/json"),
        ('["refresh"]', "application/json"),
        ('{"refresh": ', "application/json"),
        ("refresh", "text/plain"),
        (r"""{"refresh": "\ud800"}""", "application/json"),
    ],
    ids=["empty", "text", "number", "list", "broken-json", "foreign-content-type", "lone-surrogate"],
)
def test_a_request_without_a_readable_token_is_limited_by_address(body, content_type):
    client = APIClient()

    statuses = [client.post(REFRESH, body, content_type=content_type).status_code for _ in range(21)]

    assert set(statuses[:20]) <= {400, 401, 415}  # чистый отказ, не 429 и не 500
    assert statuses[20] == 429
