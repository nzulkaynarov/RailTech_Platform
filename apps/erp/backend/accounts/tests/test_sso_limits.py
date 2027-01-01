"""SRV-LIMITS-1: служебные вызовы Платформы в ERP не зависят от общего анонимного лимита по адресу.

Обмен SSO-токена считается на человека (по `sub` проверенного токена), без такого токена — на адрес.
"""

import io
import time

import pytest
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.urls import get_resolver, resolve
from integration.models import CrmUserMapping
from parties.models import Company
from PIL import Image
from portal.tests.conftest import PortalAPIClient
from rest_framework import permissions
from rest_framework.settings import api_settings
from rest_framework.test import APIClient
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from accounts.models import CustomUser
from accounts.tests.test_sso import make_sso_jwt

pytestmark = pytest.mark.django_db

EXCHANGE = "/api/v1/auth/sso/exchange/"
OPERATOR = "/api/portal/v1/operator"

# Адреса ERP, которые BFF Платформы вызывает без сессии сотрудника в ERP (apps/platform/bff/app/clients).
PLATFORM_SESSIONLESS_CALLS = (
    EXCHANGE,
    "/api/v1/auth/token/refresh/",
    OPERATOR,
    "/api/portal/v1/operator/logo",
)


@pytest.fixture(autouse=True)
def _sso(settings):
    settings.PLATFORM_SSO_SECRET = ["test-platform-sso-secret-primary"]
    settings.PLATFORM_SSO_ENABLED = True
    cache.clear()
    yield
    cache.clear()


def _person(crm_user_id: int) -> None:
    user = CustomUser.objects.create(
        username=f"staff{crm_user_id}@example.com", email=f"staff{crm_user_id}@example.com", is_staff=True
    )
    CrmUserMapping.objects.create(crm_user_id=crm_user_id, user=user)


def _exchange(crm_user_id: int, **claims) -> int:
    token = make_sso_jwt(sub=str(crm_user_id), email=f"staff{crm_user_id}@example.com", **claims)
    return APIClient().post(EXCHANGE, {"token": token}, format="json").status_code


def test_twenty_five_people_from_one_address_all_sign_in():
    for crm_user_id in range(1, 26):
        _person(crm_user_id)

    assert [_exchange(crm_user_id) for crm_user_id in range(1, 26)] == [200] * 25


def test_one_person_has_a_limit_of_their_own():
    _person(1)
    _person(2)

    statuses = [_exchange(1) for _ in range(25)]

    assert statuses == [200] * 20 + [429] * 5
    assert _exchange(2) == 200


@pytest.mark.parametrize(
    "claims",
    [{"secret": "another-secret-another-secret-00"}, {"now": "ten minutes ago"}],
    ids=["foreign-signature", "expired"],
)
def test_a_token_that_does_not_verify_is_limited_by_address(claims):
    _person(1)
    if "now" in claims:
        claims = {"now": int(time.time()) - 600}

    statuses = [_exchange(1, **claims) for _ in range(25)]

    assert statuses == [401] * 20 + [429] * 5
    # счётчик человека с тем же `sub` не тронут
    assert _exchange(1) == 200


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("{}", "application/json"),
        ('{"token": "not-a-token"}', "application/json"),
        ('["token"]', "application/json"),
        ('{"token": ', "application/json"),
        ("token", "text/plain"),
        (r"""{"token": "\ud800"}""", "application/json"),
    ],
    ids=["empty", "text", "list", "broken-json", "foreign-content-type", "lone-surrogate"],
)
def test_a_request_without_a_readable_token_is_limited_by_address(body, content_type, caplog):
    client = APIClient()

    statuses = [client.post(EXCHANGE, body, content_type=content_type).status_code for _ in range(21)]

    assert set(statuses[:20]) <= {400, 401, 415}  # чистый отказ, не 429 и не 500
    assert statuses[20] == 429
    assert not [record for record in caplog.records if record.exc_info]


def test_public_brand_reads_do_not_spend_the_sign_in_limit():
    _person(1)
    client = APIClient()

    assert [client.get(OPERATOR).status_code for _ in range(30)] == [200] * 30
    assert _exchange(1) == 200


def test_exhausted_anonymous_limit_does_not_stop_platform_calls():
    _person(1)
    anon = AnonRateThrottle.cache_format % {"scope": "anon", "ident": "127.0.0.1"}
    cache.set(anon, [time.time()] * 50, 60)

    assert _exchange(1) == 200
    assert APIClient().get(OPERATOR).status_code == 200
    assert APIClient().get("/api/portal/v1/operator/logo").status_code == 404


def test_forty_brand_reads_from_one_address_leave_sign_in_alone():
    _person(1)
    client = APIClient()

    assert [client.get(OPERATOR).status_code for _ in range(40)] == [200] * 40
    link = PortalAPIClient().post("/api/portal/v1/auth/magic-link", {"email": "c@example.com"}, format="json")
    assert link.status_code == 200
    assert _exchange(1) == 200


def test_the_brand_tells_the_browser_to_keep_it():
    operator = APIClient().get(OPERATOR)

    assert operator.headers["Cache-Control"] == "public, max-age=300"


def test_the_logo_is_kept_for_good_only_under_its_current_version(settings):
    company = Company.objects.create(name="ООО Оператор", inn="301000111")
    settings.OWN_COMPANY_ID = company.pk
    image = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(image, "PNG")
    company.logo.save("logo.png", ContentFile(image.getvalue()), save=True)
    client = APIClient()

    address = client.get(OPERATOR).json()["logo_url"]
    current = client.get(address)
    stale = client.get("/api/portal/v1/operator/logo?v=0000000000")

    assert current.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert stale.headers["Cache-Control"] == "public, max-age=300"


def _own_limits(view_class) -> bool:
    """Лимиты объявлены у самого view и не сводятся к общим по адресу и пользователю."""
    throttles = view_class.throttle_classes
    return (
        bool(throttles)
        and list(throttles) != list(api_settings.DEFAULT_THROTTLE_CLASSES)
        and not {AnonRateThrottle, UserRateThrottle} & set(throttles)
    )


def _views(patterns):
    for pattern in patterns:
        if hasattr(pattern, "url_patterns"):
            yield from _views(pattern.url_patterns)
        else:
            view_class = getattr(pattern.callback, "view_class", None) or getattr(pattern.callback, "cls", None)
            if view_class and issubclass(view_class, APIView):  # обычные view Django лимитов DRF не имеют
                yield view_class


def _session_less(view_class) -> bool:
    return all(issubclass(p, permissions.AllowAny) for p in getattr(view_class, "permission_classes", ()))


@pytest.mark.parametrize("path", PLATFORM_SESSIONLESS_CALLS)
def test_every_session_less_platform_call_has_its_own_limit(path):
    view_class = resolve(path).func.view_class

    assert _own_limits(view_class), f"{view_class.__name__}: служебный вызов Платформы без своего лимита"


# Открытые без сессии view, которые живут под общим анонимным лимитом: Платформа их не вызывает.
UNDER_THE_COMMON_LIMIT = {
    "catalog.views.lookups.DomainTypeViewSet",
    "portal.views.CountriesView",
    "portal.views_legal.LegalPolicyView",
}


def test_a_new_session_less_view_declares_its_limit():
    found = {
        f"{view.__module__}.{view.__name__}"
        for view in _views(get_resolver().url_patterns)
        # маршруты схемы и её просмотра зависят от DEBUG и в правило не входят
        if not view.__module__.startswith("drf_spectacular.") and _session_less(view) and not _own_limits(view)
    }

    assert (
        found == UNDER_THE_COMMON_LIMIT
    ), "view без сессии: объявите throttle_classes; если Платформа его не вызывает — список в этом тесте"
