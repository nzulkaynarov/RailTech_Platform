"""Test fixtures and helpers for Portal API tests."""

import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
import uuid
from datetime import timedelta
from unittest import mock

import pytest
from django.conf import settings
from django.utils import timezone
from parties.models import Company, CompanyType, Contact
from portal.models import PortalSession
from portal.services.tokens import hash_token

# Мир сущностей клиента во всех статусах — для сторожа контракта и тестов сериализаторов (FIX-21)
from portal.tests.contract_world import contract_world  # noqa: E402,F401

# Мир «Мои товары» партнёра (PART-2): два партнёра, карточки во всех статусах, чужие цены
from portal.tests.partner_world import broker, partner_world  # noqa: E402,F401
from rest_framework.test import APIClient

from accounts.services.bank_accounts import set_uzs_account
from accounts.testing import as_platform_employee
from core.tenant import own_company

# Почта в память: письма портала видны в `mail.outbox`, а в `EmailLog` пишутся как обычно. Боевой бэкенд ERP —
# `notifications.bus_backend.BusEmailBackend` (письмо — событие почтовому сервису CRM, W18A-P1); тестраннер Django и так
# ставит locmem, явное значение — для читаемости тестов.
LOCMEM_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


def break_mail_handoff(settings, monkeypatch):
    """Письмо не передаётся почтовому сервису CRM (нет секрета пары erp → crm): боевой бэкенд падает на публикации —
    единственный синхронный сбой почты, который остался у ERP после W18A-P1."""
    import integration.bus

    settings.EMAIL_BACKEND = "notifications.bus_backend.BusEmailBackend"
    monkeypatch.setattr(integration.bus, "pair_secrets", lambda publisher, subscriber: [])


@pytest.fixture
def inline_magic_link_task(monkeypatch):
    """Брокера в тестах нет: письмо ссылки входа (задача Celery, FIX-15) выполняется сразу, в этом же процессе."""
    from portal.tasks import send_magic_link, send_magic_link_to_address

    monkeypatch.setattr(
        send_magic_link, "delay", lambda *args, **kwargs: send_magic_link.apply(args=args, kwargs=kwargs)
    )
    # mock.patch, а не monkeypatch: откат monkeypatch оставил бы на задаче атрибут экземпляра, и подмена `Task.apply_async`
    # на классе в других тестах перестала бы действовать на неё.
    with mock.patch.object(
        send_magic_link_to_address,
        "apply_async",
        new=lambda args=None, kwargs=None, **options: send_magic_link_to_address.apply(args=args, kwargs=kwargs),
    ):
        yield


class PortalAPIClient(APIClient):
    """APIClient портала: на POST/PUT/PATCH/DELETE сам ставит свежий `Idempotency-Key` (CONTRACTS §0).

    Без заголовка портал отвечает 400 `IDEMPOTENCY_KEY_REQUIRED` (FIX-15). Тесты на отсутствие заголовка
    выключают подстановку: `client.auto_idempotency_key = False`.
    """

    auto_idempotency_key = True
    UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

    def generic(self, method, path, data="", content_type="application/octet-stream", secure=False, **extra):
        if self.auto_idempotency_key and method.upper() in self.UNSAFE_METHODS:
            extra.setdefault("HTTP_IDEMPOTENCY_KEY", uuid.uuid4().hex)
        return super().generic(method, path, data, content_type, secure, **extra)


def make_telegram_init_data(
    user_id: int, username: str = "", bot_token: str = "TEST_BOT_TOKEN_12345", auth_date: int = None
) -> str:
    """Generate a cryptographically valid Telegram WebApp initData string."""
    if auth_date is None:
        auth_date = int(time.time())

    user_obj = {
        "id": user_id,
        "first_name": "Test",
        "last_name": "User",
        "username": username,
        "language_code": "ru",
    }
    user_str = json.dumps(user_obj, separators=(",", ":"))

    params = [
        ("auth_date", str(auth_date)),
        ("query_id", "AAG_test_query_id"),
        ("user", user_str),
    ]
    check_items = sorted(params, key=lambda x: x[0])
    data_check_string = "\n".join(f"{k}={v}" for k, v in check_items)

    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    hash_val = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    params.append(("hash", hash_val))
    return urllib.parse.urlencode(params)


def issue_test_acceptance_code(quote, email: str, code: str = "481516", contact=None) -> str:
    """Активный одноразовый код акцепта КП — как его выпускает `issue_acceptance_code`, без письма.

    `contact` — контакт Cabinet, которому выпущен код (Q-FIX22-6): кроме него, код никто не погасит."""
    from datetime import timedelta

    from django.utils import timezone
    from sales.models.acceptance import QuoteAcceptanceCode

    from crm.services.public_page import CODE_TTL_MINUTES, _hash_code

    QuoteAcceptanceCode.objects.create(
        quote=quote,
        contact=contact,
        email=email.strip().lower(),
        code_hash=_hash_code(code),
        expires_at=timezone.now() + timedelta(minutes=CODE_TTL_MINUTES),
    )
    return code


def make_portal_session(contact, company, auth_method: str) -> PortalSession:
    """Сессия портала; в базе только хеш токена, сырой — в `session.raw_token` (для cookie теста)."""
    raw_token = secrets.token_hex(32)
    session = PortalSession.objects.create(
        token_hash=hash_token(raw_token),
        contact=contact,
        company=company,
        auth_method=auth_method,
        expires_at=timezone.now() + timedelta(days=14),
    )
    session.raw_token = raw_token
    return session


@pytest.fixture
def bot_token(settings):
    token = "TEST_BOT_TOKEN_12345"
    settings.TELEGRAM_BOT_TOKEN = token
    return token


@pytest.fixture
def client_type():
    t, _ = CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})
    return t


@pytest.fixture
def seller_company(db):
    company = own_company()
    if not company:
        supplier_type, _ = CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Поставщик"})
        company = Company.objects.create(name="RailTech Head Company", inn="123456789")
        company.types.add(supplier_type)
    return company


def join_own_company(user, company):
    """Make `user` a working member of the own company: only such a person leads a deal (RESP-3)."""
    from accounts.models import CompanyMember, WorkspaceRole

    role, _ = WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    CompanyMember.objects.create(user=user, company=company, role=role, is_active=True)
    return as_platform_employee(user)


@pytest.fixture
def client_company(db, client_type):
    comp = Company.objects.create(
        name="OOO Test Client Company",
        inn="987654321",
        language="ru",
    )
    set_uzs_account(comp, "20208000123456789001", "00440", bank_name="АКИБ Ипотека Банк")
    comp.types.add(client_type)
    return comp


@pytest.fixture
def other_company(db, client_type):
    comp = Company.objects.create(
        name="OOO Other Client Company",
        inn="555666777",
        language="ru",
    )
    set_uzs_account(comp, "20208000987654321002", "00440", bank_name="Капитал Банк")
    comp.types.add(client_type)
    return comp


@pytest.fixture
def client_contact(db, client_company):
    return Contact.objects.create(
        company=client_company,
        name="Azamat Client Contact",
        email="azamat.client@example.uz",
        phone="+998901234567",
        telegram_user_id=123456789,
        telegram_username="azamat_client",
        can_act=True,
        is_admin=True,
        language="ru",
    )


@pytest.fixture
def readonly_contact(db, client_company):
    return Contact.objects.create(
        company=client_company,
        name="Sardor Readonly Contact",
        email="sardor.readonly@example.uz",
        phone="+998907654321",
        telegram_user_id=987654321,
        telegram_username="sardor_readonly",
        can_act=False,
        language="ru",
    )


@pytest.fixture
def other_contact(db, other_company):
    return Contact.objects.create(
        company=other_company,
        name="Bobur Other Contact",
        email="bobur.other@example.uz",
        phone="+998909998877",
        telegram_user_id=555444333,
        telegram_username="bobur_other",
        can_act=True,
        language="uz",
    )


@pytest.fixture
def client_session(db, client_contact, client_company):
    return make_portal_session(client_contact, client_company, "telegram")


@pytest.fixture
def readonly_session(db, readonly_contact, client_company):
    return make_portal_session(readonly_contact, client_company, "magic_link")


@pytest.fixture
def other_session(db, other_contact, other_company):
    return make_portal_session(other_contact, other_company, "telegram")


@pytest.fixture
def portal_client(client_session):
    client = PortalAPIClient()
    client.cookies[settings.PORTAL_SESSION_COOKIE_NAME] = client_session.raw_token
    client.credentials(HTTP_X_PORTAL_SESSION=client_session.raw_token)
    return client


@pytest.fixture
def readonly_portal_client(readonly_session):
    client = PortalAPIClient()
    client.cookies[settings.PORTAL_SESSION_COOKIE_NAME] = readonly_session.raw_token
    client.credentials(HTTP_X_PORTAL_SESSION=readonly_session.raw_token)
    return client


@pytest.fixture
def other_portal_client(other_session):
    client = PortalAPIClient()
    client.cookies[settings.PORTAL_SESSION_COOKIE_NAME] = other_session.raw_token
    client.credentials(HTTP_X_PORTAL_SESSION=other_session.raw_token)
    return client


@pytest.fixture
def anon_portal_client():
    return PortalAPIClient()


def forbidden_json(response) -> dict:
    """Тело 403 `FORBIDDEN` без `who_can`, после проверки самого `who_can` (WAY-2): только имена, без почты и телефонов.

    Тесты отказа «нет права действовать» сравнивают остальное тело строго: `forbidden_json(res) == {"detail": "FORBIDDEN"}`.
    """
    body = dict(response.json())
    who_can = body.pop("who_can", None)
    if who_can is not None:
        assert set(who_can) == {"holders", "pending", "manager"}
        for person in who_can["holders"] + who_can["pending"]:
            assert set(person) == {"name"}
        assert who_can["manager"] is None or set(who_can["manager"]) == {"name", "phone"}
    return body
