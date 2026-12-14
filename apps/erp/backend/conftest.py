import os
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import Company, SystemRole, WorkspaceRole

pytest_plugins = ["core.pytest_shard"]  # --shard=I/N, --shard-report (CI-1)

# rt_docs.pdf делает `from weasyprint import HTML` при импорте. Если первый импорт в процессе случится внутри
# `patch("weasyprint.HTML", FakeHTML)` (test_pdf_render_race, test_sign_draft_mark), в модуле навсегда останется подмена и
# следующие тесты рендера падают («FakeHTML has no attribute render»). Какой тест импортирует первым — зависит от разбиения
# набора на шарды и воркеры, поэтому импортируем настоящий модуль до тестов.
import rt_docs.pdf  # noqa: E402,F401

User = get_user_model()

# Шина читает подписки тестов (crm, erp), а не боевой список: новый подписчик боевого файла (platform-bff, коннекторы)
# не должен менять число доставок в тестах ERP. Боевой файл проверяет integration/tests/test_bus_subscriptions.py.
TEST_SUBSCRIPTIONS = Path(__file__).resolve().parent / "integration/tests/fixtures/subscriptions.yaml"
PRODUCTION_SUBSCRIPTIONS_ENV = os.environ.get("RT_BUS_SUBSCRIPTIONS", "")
os.environ["RT_BUS_SUBSCRIPTIONS"] = str(TEST_SUBSCRIPTIONS)


@pytest.fixture(autouse=True)
def _clear_default_cache():
    """Hermetic tests: flush the default cache before every test.

    The default cache is real Redis (DB0; under pytest-xdist worker gwN uses its
    own DB 3*N, see core/settings_pytest.py — clear() is FLUSHDB, so it must
    never hit a neighbour's DB), shared with the DRF throttle
    scopes, the SEC-06 login lockout, and the 2FA replay guards (used-ticket /
    used-code markers). Without this, throttle counters and replay markers
    persist across tests AND across local runs (their TTLs outlive a run),
    so re-running the suite locally spuriously trips the login/password
    throttles. CI uses ephemeral Redis and never saw it; this makes local
    runs match CI.
    """
    from django.core.cache import cache

    cache.clear()
    yield


@pytest.fixture(autouse=True)
def _legacy_provenance_default():
    """ИМП-1в: карточки и цены в фикстурах тестов заводятся напрямую, без служебной функции `core.provenance`.
    Тестам даём начало «введено на экране, автор — правило tests»; в бою такой подстановки нет, а тесты самой функции и
    проверки защиты снимают её через `provenance.set_test_default(None)`."""
    from core import provenance

    provenance.set_test_default((provenance.Origin.manual(), provenance.Author.system("tests")))
    yield
    provenance.set_test_default(None)


@pytest.fixture(autouse=True)
def _seam_secrets(settings):
    """Секреты шва CRM ↔ ERP: в коде значений по умолчанию нет (FIX-01) — тестам свои, одноразовые.
    Тест с другим значением или без секрета переопределяет их через ``settings``."""
    settings.SERVICE_TOKEN_CRM_TO_ERP = ["test-service-token"]
    settings.ERP_WEBHOOK_SECRET = "test-webhook-secret"
    settings.ERP_MCP_CONTEXT_KEY = "test-mcp-context-key"
    settings.PLATFORM_SSO_SECRET = ["test-sso-secret"]


@pytest.fixture(autouse=True)
def _block_real_model_calls(monkeypatch):
    """Ни один тест не ходит в настоящий LiteLLM (платные вызовы — только evals с согласия):
    транспорт шлюза заблокирован; нужен ответ модели — фикстура ``fake_gateway``."""
    from ai.testing import blocked_transport

    monkeypatch.setattr("ai.services.gateway._transport", blocked_transport)


BLOCKED_CUSTOMS_HOSTS = ("notarif.customs.uz", "tarif.customs.uz")


@pytest.fixture(autouse=True)
def _block_real_customs_site(monkeypatch):
    """Тесты не ходят на сайт таможни (у него суточный лимит запросов, HS-SYNC-2): настоящий сетевой транспорт httpx
    к его хостам запрещён. Тесты обхода работают через `httpx.MockTransport` (фикстура ``site`` в master_data)."""
    import httpx

    real = httpx.HTTPTransport.handle_request

    def guarded(self, request):
        if request.url.host in BLOCKED_CUSTOMS_HOSTS:
            raise AssertionError(
                f"тест пошёл в сеть к {request.url.host}: подмените httpx.Client на MockTransport (фикстура `site`)"
            )
        return real(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", guarded)


@pytest.fixture
def fake_gateway(monkeypatch, settings):
    """ИИ включён, шлюз — фейк с очередью ответов (``ai.testing.FakeGateway``), бюджет без лимита."""
    from ai.testing import FakeGateway

    settings.AI_IMPORT_ENABLED = True
    settings.LITELLM_BASE_URL = "http://litellm.test"
    settings.LITELLM_API_KEY = "sk-erp-test"
    settings.AI_DAILY_BUDGET_USD = 0
    settings.AI_MAX_RETRIES = 0
    gateway = FakeGateway()
    monkeypatch.setattr("ai.services.gateway._transport", gateway)
    return gateway


@pytest.fixture
def api_client():
    """REST API client for making requests."""
    return APIClient()


@pytest.fixture
def authenticated_client(api_client, user_factory):
    """API client with authenticated user."""
    user = user_factory()
    refresh = RefreshToken.for_user(user)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}")
    return api_client


@pytest.fixture
def user_factory(db):
    """Factory for creating test users."""

    def create_user(
        email="testuser@example.com",
        username="testuser",
        password="testpass123",
        first_name="Test",
        last_name="User",
        is_active=True,
        is_staff=False,
        is_superuser=False,
    ):
        # Вход в ERP — только сотрудникам (FIX-13): тестам логина нужен `is_superuser=True`
        # (или членство в своей компании), иначе пароль верен, а ответ — 403 STAFF_ONLY.
        user = User.objects.create_user(
            email=email,
            username=username,
            password=password,
            first_name=first_name,
            last_name=last_name,
            is_active=is_active,
            is_staff=is_staff,
            is_superuser=is_superuser,
        )
        return user

    return create_user


@pytest.fixture
def company_factory(db):
    """Factory for creating test companies."""

    def create_company(
        name="Test Company",
        inn="1234567890",
        email="company@example.com",
        phone="+1234567890",
        legal_address="123 Main St",
        website="https://example.com",
        country=None,
    ):
        return Company.objects.create(
            name=name,
            inn=inn,
            email=email,
            phone=phone,
            legal_address=legal_address,
            website=website,
            country=country,
        )

    return create_company


@pytest.fixture
def system_role_factory(db):
    """Factory for creating system roles. Canonical: ADMIN, USER."""

    def create_role(code="USER", name="User"):
        role, _ = SystemRole.objects.get_or_create(
            code=code,
            defaults={"name": name},
        )
        return role

    return create_role


@pytest.fixture
def workspace_role_factory(db):
    """Factory for creating workspace roles."""

    def create_role(code="OWNER", name="Owner"):
        role, _ = WorkspaceRole.objects.get_or_create(code=code, defaults={"name": name})
        return role

    return create_role


@pytest.fixture
def authenticated_user(user_factory):
    """Create a default authenticated user."""
    return user_factory(email="auth@example.com", username="authuser", password="authpass123")


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """Install pgtrigger triggers, the pghistory context stub, and pg_trgm.

    --nomigrations short-circuits migrations so pgtrigger/pghistory schema
    objects and the pg_trgm extension (created in migration catalog/0006) are
    never installed. We install them once per session so business-logic tests
    that trigger INSERT...DealEvent (pghistory snapshot triggers) don't fail with
    "_pgh_attach_context() does not exist", and Smart-Match / AI-shortlist tests
    that call SIMILARITY() don't fail with "function similarity(...) does not exist".
    """
    from django.db import connection

    with django_db_blocker.unblock():
        with connection.cursor() as c:
            # Trigram similarity backs Smart Match + the AI catalog shortlist.
            c.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            c.execute(
                "CREATE OR REPLACE FUNCTION _pgh_attach_context() "
                "RETURNS uuid AS $$ SELECT NULL::uuid $$ LANGUAGE sql"
            )
        try:
            import pgtrigger

            pgtrigger.install()
        except Exception:
            pass


@pytest.fixture
def grant(db):
    """Выдать сотруднику роли бэк-офиса (M1-ERP-05: права — только из ролей, без фолбэка из должности).

    `grant(user_or_member, "HEAD")` — системные роли по коду (`BackofficeRoleCode`);
    `grant(user_or_member, "quote.build", "quote.send")` — своя роль ровно с этими правами.
    Компания — `company=` или основное (иначе первое) активное членство пользователя.
    """
    from accounts.constants import BackofficeRoleCode
    from accounts.models import CompanyMember, CompanyRole
    from accounts.services.roles import ensure_default_company_roles

    def _grant(user_or_member, *codes, company=None):
        if isinstance(user_or_member, CompanyMember):
            membership = user_or_member
        else:
            memberships = user_or_member.memberships.filter(is_active=True)
            if company is not None:
                memberships = memberships.filter(company=company)
            membership = memberships.order_by("-is_primary", "id").first()
        assert membership is not None, "grant(): у пользователя нет активного членства"
        role_codes = [code for code in codes if code in BackofficeRoleCode.values]
        perm_codes = sorted(code for code in codes if code not in BackofficeRoleCode.values)
        roles = []
        if role_codes:
            system = ensure_default_company_roles(membership.company)
            roles += [system[code] for code in role_codes]
        if perm_codes:
            roles.append(
                CompanyRole.objects.get_or_create(
                    company=membership.company,
                    name="test:" + ",".join(perm_codes),
                    defaults={"permissions": perm_codes},
                )[0]
            )
        membership.company_roles.add(*roles)
        return membership

    return _grant
