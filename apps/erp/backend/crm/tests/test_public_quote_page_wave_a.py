"""The public КП link (PDF, expiry, «viewed» beacon) and the e-mail code acceptance service used by the Cabinet.

Runs with --nomigrations (pyproject addopts), so every lookup code the flow touches is seeded
explicitly here (the data migrations that normally create them are skipped).

Security coverage (adversarial) for the email-code accept flow:
  * wrong code / expired code / reused code / attempt cap
  * IDOR: a code minted for quote A cannot accept quote B
  * throttle on the former code-request endpoint
"""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import override_settings
from django.utils import timezone
from portal.tests.conftest import join_own_company
from rest_framework.test import APIClient

from accounts.models import Company, Contact, CustomUser
from accounts.testing import make_own_company
from crm.models import (
    ActivityLog,
    Contract,
    ContractStatus,
    Deal,
    DealStage,
    Quote,
    QuoteAcceptanceCode,
    QuoteItem,
    QuoteStatus,
)
from crm.services.public_page import issue_acceptance_code, record_quote_view, verify_code_and_accept
from master_data.models import Currency
from notifications.models import Notification, NotificationType

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def locmem_email(settings):
    """Письма — в mail.outbox (боевой бэкенд ERP — событие почтовому сервису CRM, W18A-P1)."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@pytest.fixture
def lookups(db):
    for code in ["RFQ_OPEN", "SOURCING", "CALCULATING", "QUOTE_SENT", "CONTRACT_SIGNED"]:
        DealStage.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 10})
    for code in ["DRAFT", "READY_TO_SEND", "SENT", "APPROVED", "REJECTED", "EXPIRED"]:
        QuoteStatus.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 10})
    for code in ["DRAFT", "PENDING_CLIENT", "CANCELLED"]:
        ContractStatus.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 10})
    for code in ["INFO", "SUCCESS", "WARNING"]:
        NotificationType.objects.get_or_create(code=code, defaults={"name": code})
    Currency.objects.get_or_create(code="UZS", defaults={"name": "Sum", "symbol": "сум", "sort_order": 10})


_INN_SEQ = [300000000]


def _next_inn():
    _INN_SEQ[0] += 1
    return str(_INN_SEQ[0])


def _make_sent_quote(*, token, contact_email="buyer@acme.uz", stage="QUOTE_SENT", with_item=True):
    seller_user = CustomUser.objects.create_user(
        email=f"seller_{token}@rail.uz", username=f"seller_{token}", password="pw", is_active=True, first_name="Aziz"
    )
    seller = Company.objects.create(name="Acme Seller", inn=_next_inn())
    client_company = Company.objects.create(name="ACME Buyer", inn=_next_inn(), is_registered=False)
    contact = None
    if contact_email is not None:
        contact = Contact.objects.create(company=client_company, name="Buyer Person", email=contact_email)
    deal = Deal.objects.create(
        company=client_company, contact=contact, stage=DealStage.objects.get(code=stage), title="Deal WaveA"
    )
    quote = Quote.objects.create(
        deal=deal,
        version=1,
        number=f"КП-2026-{token[-4:]}",
        status=QuoteStatus.objects.get(code="SENT"),
        seller_company=seller,
        prepared_by=seller_user,
        quote_currency=Currency.objects.get(code="UZS"),
        frozen_at=timezone.now(),
        public_access_token=token,
    )
    if with_item:
        QuoteItem.objects.create(
            quote=quote,
            imported_raw_name="Подшипник буксовый",
            quantity=10,
            frozen_base_price=Decimal("1000000.00"),
            margin_percent=Decimal("25.00"),
            frozen_currency=Currency.objects.get(code="UZS"),
        )
    quote.pdf_file.save("kp.pdf", ContentFile(b"%PDF-1.4 fake"), save=True)
    quote.refresh_from_db()
    return quote, seller_user


def _url(quote, suffix=""):
    return f"/api/v1/public/quotes/{quote.public_access_token}/{suffix}"


def _extract_code(message):
    return re.search(r"\b\d{6}\b", message.body).group(0)


# ── 1. Content negotiation ────────────────────────────────────────────────


@pytest.mark.django_db
def test_download_still_returns_pdf(lookups):
    quote, _ = _make_sent_quote(token="tok_pdf_1")
    # ?export=pdf → PDF even from a browser Accept.
    resp = APIClient().get(_url(quote) + "?export=pdf", HTTP_ACCEPT="text/html", SERVER_NAME="localhost")
    assert resp.status_code == 200
    assert b"%PDF" in b"".join(resp.streaming_content)


@pytest.mark.django_db
def test_expired_link_browser_gets_410_html_page(lookups):
    quote, _ = _make_sent_quote(token="tok_exp_1")
    quote.valid_until = (timezone.now() - timedelta(days=1)).date()
    quote.save(update_fields=["valid_until"])
    resp = APIClient().get(_url(quote), HTTP_ACCEPT="text/html", SERVER_NAME="localhost")
    assert resp.status_code == 410
    assert resp["Content-Type"].startswith("text/html")
    assert "Срок ссылки истёк" in resp.content.decode()


# ── 2. «Viewed» beacon (no false positives on the bare GET) ────────────────


@pytest.mark.django_db
@pytest.mark.parametrize("method, suffix", [("get", ""), ("post", "viewed/")])
def test_the_old_link_alone_records_no_view(lookups, method, suffix):
    quote, _ = _make_sent_quote(token="tok_view_none")
    response = getattr(APIClient(), method)(_url(quote, suffix), HTTP_ACCEPT="text/html", SERVER_NAME="localhost")
    assert response.status_code == (204 if suffix else 302)
    quote.refresh_from_db()
    assert quote.first_viewed_at is None
    assert not ActivityLog.objects.filter(entity_id=quote.id, event_code="quote.viewed").exists()


@pytest.mark.django_db
def test_view_is_recorded_once_and_notifies_the_seller(lookups):
    quote, seller_user = _make_sent_quote(token="tok_view_once")
    assert record_quote_view(quote) is True
    quote.refresh_from_db()
    first_ts = quote.first_viewed_at
    assert first_ts is not None
    assert record_quote_view(quote) is False
    quote.refresh_from_db()
    assert quote.first_viewed_at == first_ts
    assert ActivityLog.objects.filter(entity_id=quote.id, event_code="quote.viewed").count() == 1
    assert Notification.objects.filter(user=seller_user, title="КП просмотрено клиентом").exists()


# ── 3. E-mail code acceptance (the service behind the Cabinet) ─────────────


def _issue(quote) -> str:
    assert issue_acceptance_code(quote) is True
    return _extract_code(mail.outbox[-1])


@pytest.mark.django_db
def test_full_accept_flow_materializes_contract(lookups, settings):
    settings.CABINET_URL = "http://cabinet.localhost"
    quote, seller_user = _make_sent_quote(token="tok_accept_ok")
    # RESP-2: only a working Platform employee of the own company is named to the client
    settings.OWN_COMPANY_ID = make_own_company(quote.seller_company).pk
    join_own_company(seller_user, quote.seller_company)
    code = _issue(quote)

    accepted, error = verify_code_and_accept(quote, code)
    assert error is None and accepted is not None

    quote.refresh_from_db()
    assert quote.status.code == "APPROVED"
    assert quote.approved_by is None  # offline contact — no User acceptor
    assert quote.deal.stage.code == "CONTRACT_SIGNED"
    assert Contract.objects.filter(deal=quote.deal, quote=quote).exists()

    # Timeline event records the contact acceptance channel + email (approved_by=None → user NULL).
    log = ActivityLog.objects.get(entity_id=quote.id, event_code="quote.accepted")
    assert log.user is None
    assert log.event_params.get("channel") == "offline_contact"
    assert log.event_params.get("contact_email") == "buyer@acme.uz"
    # Seller notified + next-step email to the contact.
    assert Notification.objects.filter(user=seller_user, title="КП одобрено клиентом").exists()
    assert any("buyer@acme.uz" in m.to for m in mail.outbox[1:])
    # СЦ-4: код — в теле письма, не в теме; письмо «Принято» называет, у кого следующий шаг, и ведёт к предложению
    assert not re.search(r"\d{6}", mail.outbox[0].subject)
    accepted_mail = next(m for m in mail.outbox[1:] if "buyer@acme.uz" in m.to)
    assert "Ваш менеджер — Aziz" in accepted_mail.body and seller_user.email in accepted_mail.body
    assert "http://cabinet.localhost/d/" in accepted_mail.body
    assert "/api/v1/public/quotes/" not in accepted_mail.body

    # Code is single-use → consumed.
    assert QuoteAcceptanceCode.objects.get(quote=quote).consumed_at is not None


@pytest.mark.django_db
def test_accept_letter_names_no_manager_who_is_not_a_platform_employee(lookups):
    quote, seller_user = _make_sent_quote(token="tok_accept_erp_only")
    accepted, error = verify_code_and_accept(quote, _issue(quote))
    assert error is None and accepted is not None

    letter = next(m for m in mail.outbox[1:] if "buyer@acme.uz" in m.to)
    assert "Ваш менеджер" not in letter.body and "Aziz" not in letter.body and seller_user.email not in letter.body
    assert "\n\n\n" not in letter.body.split("С уважением")[0], "no hole where the manager line was"
    assert "Открыть предложение онлайн" in letter.body


@pytest.mark.django_db
def test_wrong_code_rejected_and_quote_untouched(lookups):
    quote, _ = _make_sent_quote(token="tok_wrong")
    real = _issue(quote)
    wrong = f"{(int(real) + 1) % 1_000_000:06d}"
    assert verify_code_and_accept(quote, wrong) == (None, "INVALID_CODE")
    quote.refresh_from_db()
    assert quote.status.code == "SENT"
    assert QuoteAcceptanceCode.objects.get(quote=quote).attempts == 1


@pytest.mark.django_db
def test_attempt_cap_locks_the_code(lookups):
    quote, _ = _make_sent_quote(token="tok_cap")
    real = _issue(quote)
    wrong = f"{(int(real) + 1) % 1_000_000:06d}"
    # 5 wrong attempts → INVALID_CODE; the 6th → TOO_MANY_ATTEMPTS regardless of the value.
    for _ in range(5):
        assert verify_code_and_accept(quote, wrong)[1] == "INVALID_CODE"
    assert verify_code_and_accept(quote, real)[1] == "TOO_MANY_ATTEMPTS"


@pytest.mark.django_db
def test_expired_code_rejected(lookups):
    quote, _ = _make_sent_quote(token="tok_codeexp")
    code = _issue(quote)
    QuoteAcceptanceCode.objects.filter(quote=quote).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert verify_code_and_accept(quote, code)[1] == "CODE_EXPIRED"


@pytest.mark.django_db
def test_reused_code_rejected(lookups):
    quote, _ = _make_sent_quote(token="tok_reuse")
    code = _issue(quote)
    assert verify_code_and_accept(quote, code)[1] is None
    assert verify_code_and_accept(quote, code)[1] == "NO_ACTIVE_CODE"


@pytest.mark.django_db
def test_idor_code_for_quote_a_cannot_accept_quote_b(lookups):
    quote_a, _ = _make_sent_quote(token="tok_idor_a")
    quote_b, _ = _make_sent_quote(token="tok_idor_b")
    code_a = _issue(quote_a)
    assert verify_code_and_accept(quote_b, code_a)[1] == "NO_ACTIVE_CODE"
    quote_b.refresh_from_db()
    assert quote_b.status.code == "SENT"


@override_settings(CACHES=LOCMEM)
@pytest.mark.django_db
def test_request_code_throttled(lookups):
    """public_quote_code = 5/hour per IP → the 6th request-code is throttled."""
    quote, _ = _make_sent_quote(token="tok_throttle")
    client = APIClient()
    for _ in range(5):
        client.post(_url(quote, "request-code/"), SERVER_NAME="localhost")
    blocked = client.post(_url(quote, "request-code/"), SERVER_NAME="localhost")
    assert blocked.status_code == 429
