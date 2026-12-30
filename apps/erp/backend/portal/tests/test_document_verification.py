"""Tests for public document verification endpoint (GET /api/portal/v1/verify/{code}).

ADR-0024 §6, SIGN-VERIFY-1:
- Public endpoint without auth or session;
- Returns document details, signatory, authority basis, and SHA-256 hash;
- Returns 404 {"detail": "NOT_FOUND"} for unknown code;
- Rate limited per IP (scope portal_verify).
"""

from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from portal.models import PortalDocumentVerification
from rest_framework import status
from rest_framework.test import APIClient


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def valid_doc(db):
    return PortalDocumentVerification.objects.create(
        code="doc-verify-12345",
        kind="letter_out",
        number="ИСХ-042/26",
        date=date(2026, 11, 5),
        company_name="OOO «RailTech»",
        signatory_name="Иванов Иван Иванович",
        signatory_position="Генеральный директор",
        signatory_basis="на основании Устава",
        status="valid",
        sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        signed_at=timezone.now(),
    )


@pytest.fixture
def revoked_doc(db):
    return PortalDocumentVerification.objects.create(
        code="doc-revoked-99999",
        kind="letter_out",
        number="ИСХ-011/26",
        date=date(2026, 10, 1),
        company_name="OOO «RailTech»",
        signatory_name="Петров Петр Петрович",
        signatory_position="Заместитель директора",
        signatory_basis="по доверенности № 12/25 от 01.12.2025",
        status="revoked",
        sha256_hash="01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b",
        signed_at=timezone.now(),
        revoked_at=timezone.now(),
        revocation_reason="Документ отозван в связи с аннулированием доверенности",
    )


@pytest.mark.django_db
def test_verify_document_success(api_client, valid_doc):
    """200 OK — валидный документ со всеми полями."""
    response = api_client.get(f"/api/portal/v1/verify/{valid_doc.code}")
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["code"] == "doc-verify-12345"
    assert data["kind"] == "letter_out"
    assert data["number"] == "ИСХ-042/26"
    assert data["date"] == "2026-11-05"
    assert data["company_name"] == "OOO «RailTech»"
    assert data["signatory_name"] == "Иванов Иван Иванович"
    assert data["signatory_position"] == "Генеральный директор"
    assert data["signatory_basis"] == "на основании Устава"
    assert data["status"] == "valid"
    assert data["sha256_hash"] == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert data["signed_at"] is not None
    assert data["revoked_at"] is None


@pytest.mark.django_db
def test_verify_document_revoked(api_client, revoked_doc):
    """200 OK — отозванный документ содержит причину и дату отзыва."""
    response = api_client.get(f"/api/portal/v1/verify/{revoked_doc.code}")
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["code"] == "doc-revoked-99999"
    assert data["status"] == "revoked"
    assert data["revoked_at"] is not None
    assert data["revocation_reason"] == "Документ отозван в связи с аннулированием доверенности"


@pytest.mark.django_db
def test_verify_document_not_found(api_client):
    """404 NOT_FOUND — неизвестный код."""
    response = api_client.get("/api/portal/v1/verify/unknown-code-999")
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json() == {"detail": "NOT_FOUND"}


@pytest.mark.django_db
def test_verify_document_slash_optional(api_client, valid_doc):
    """Маршрут со слешем и без слеша работает одинаково."""
    response = api_client.get(f"/api/portal/v1/verify/{valid_doc.code}/")
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["code"] == valid_doc.code


@pytest.mark.django_db
def test_verify_document_rate_limit(api_client, valid_doc, monkeypatch):
    """429 TOO_MANY_REQUESTS — при превышении лимита portal_verify."""
    from rest_framework.throttling import SimpleRateThrottle

    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "portal_verify", "2/minute")

    res1 = api_client.get(f"/api/portal/v1/verify/{valid_doc.code}")
    assert res1.status_code == status.HTTP_200_OK

    res2 = api_client.get(f"/api/portal/v1/verify/{valid_doc.code}")
    assert res2.status_code == status.HTTP_200_OK

    res3 = api_client.get(f"/api/portal/v1/verify/{valid_doc.code}")
    assert res3.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert res3.json() == {"detail": "TOO_MANY_REQUESTS"}
    assert "Retry-After" in res3.headers


@pytest.mark.django_db
class TestQuoteValidity:
    """МКП-1: проверка коммерческого предложения показывает «действует / срок истёк / заменено новой версией»."""

    def _quote(self, deal, version, code="", status="SENT", valid_until=None):
        from sales.models import Quote, QuoteStatus

        return Quote.objects.create(
            deal=deal,
            version=version,
            status=QuoteStatus.objects.get(code=status),
            verification_code=code,
            valid_until=valid_until,
            # Заморожена только вышедшая к клиенту версия: по ней видно, что она заменяет прежнюю.
            frozen_at=None if status == "DRAFT" else timezone.now(),
        )

    def _doc(self, code):
        return PortalDocumentVerification.objects.create(
            code=code,
            kind="quote",
            number="QT-2026/001",
            date=date(2026, 11, 5),
            company_name="OOO",
            signatory_name="Иванов",
            signed_at=timezone.now(),
        )

    @pytest.fixture
    def deal(self):
        from sales.models import Deal, DealStage

        return Deal.objects.create(title="Сделка", stage=DealStage.objects.get(code="QUOTE_SENT"))

    def _get(self, api_client, code):
        return api_client.get(f"/api/portal/v1/verify/{code}").json()

    def test_valid(self, api_client, deal):
        self._quote(deal, 1, "qvalid1234", valid_until=date(2999, 1, 1))
        self._doc("qvalid1234")
        body = self._get(api_client, "qvalid1234")
        assert (body["validity"], body["version"], body["valid_until"]) == (
            "valid",
            1,
            "2999-01-01",
        )

    def test_expired(self, api_client, deal):
        self._quote(deal, 1, "qexpired12", valid_until=date(2020, 1, 1))
        self._doc("qexpired12")
        assert self._get(api_client, "qexpired12")["validity"] == "expired"

    def test_superseded_beats_expired_but_draft_does_not_supersede(self, api_client, deal):
        self._quote(deal, 1, "qsuper1234", valid_until=date(2020, 1, 1))
        self._doc("qsuper1234")
        self._quote(deal, 2, status="DRAFT")
        assert self._get(api_client, "qsuper1234")["validity"] == "expired"
        newer = self._quote(deal, 3, status="SENT")
        body = self._get(api_client, "qsuper1234")
        assert body["validity"] == "superseded"
        assert body["superseded_at"] == timezone.localtime(newer.frozen_at).date().isoformat()
        assert body["superseded_by_version"] == newer.version

    @pytest.mark.parametrize("status", ["SENT", "REJECTED"])
    def test_newer_version_of_another_deal_does_not_supersede(self, api_client, deal, status):
        """Новая версия ищется только в своей сделке: выпущенная v5 чужой сделки старый код не заменяет."""
        from sales.models import Deal, DealStage

        self._quote(deal, 1, "qdeal12345", status=status, valid_until=date(2999, 1, 1))
        self._doc("qdeal12345")
        other = Deal.objects.create(title="Чужая", stage=DealStage.objects.get(code="QUOTE_SENT"))
        self._quote(other, 5, status="SENT")
        body = self._get(api_client, "qdeal12345")
        assert body["validity"] == ("valid" if status == "SENT" else "declined")
        assert body["superseded_at"] is None

    def test_superseded_at_is_empty_while_not_superseded(self, api_client, deal):
        self._quote(deal, 1, "qnosuper12", valid_until=date(2999, 1, 1))
        self._doc("qnosuper12")
        assert self._get(api_client, "qnosuper12")["superseded_at"] is None

    def test_non_quote_has_no_validity(self, api_client, valid_doc):
        body = self._get(api_client, valid_doc.code)
        assert body["validity"] is None and body["version"] is None

    @pytest.mark.parametrize(
        ("quote_status", "valid_until", "newer", "validity", "status", "reason"),
        [
            ("SENT", date(2999, 1, 1), None, "valid", "valid", None),
            ("SENT", date(2020, 1, 1), None, "expired", "valid", None),
            ("REJECTED", date(2999, 1, 1), None, "declined", "valid", None),  # отказ клиента — не «отозван»
            ("REJECTED", date(2999, 1, 1), "SENT", "superseded", "valid", None),  # отказ, затем выпущена v2
            ("REJECTED", date(2020, 1, 1), None, "declined", "valid", None),  # отказ сильнее истёкшего срока
            ("REJECTED", date(2999, 1, 1), "DRAFT", "declined", "valid", None),  # черновик v2 ещё не заменяет
            ("SENT", date(2020, 1, 1), "SENT", "superseded", "valid", None),  # замена сильнее срока
            ("CLOSED", date(2999, 1, 1), None, "withdrawn", "revoked", "quote_closed"),  # закрыто нами
            ("CLOSED", date(2020, 1, 1), None, "withdrawn", "revoked", "quote_closed"),  # закрыто нами сильнее срока
            ("CLOSED", date(2999, 1, 1), "SENT", "superseded", "valid", None),
        ],
    )
    def test_state_by_facts(self, api_client, deal, quote_status, valid_until, newer, validity, status, reason):
        """Состояние страницы проверки из фактов: новая версия > отказ клиента > закрыто нами > срок."""
        code = "qstate" + str(abs(hash((quote_status, str(valid_until), newer))) % 10**4).zfill(4)
        self._quote(deal, 1, code, status=quote_status, valid_until=valid_until)
        self._doc(code)
        if newer:
            self._quote(deal, 2, status=newer)
        body = self._get(api_client, code)
        assert (body["validity"], body["status"], body["revocation_reason"]) == (validity, status, reason)
        assert (body["revoked_at"] is not None) == (status == "revoked")

    def test_newer_sent_version_supersedes_even_when_it_was_rejected_later(self, api_client, deal):
        self._quote(deal, 1, "qold123456", valid_until=date(2999, 1, 1))
        self._doc("qold123456")
        self._quote(deal, 2, status="REJECTED")
        assert self._get(api_client, "qold123456")["validity"] == "superseded"

    def test_unsigned_quote_is_verifiable(self, api_client, deal):
        """Код выдан при отправке, подписи ЭЦП нет: страница всё равно отвечает с получателем и итогом."""
        from parties.models import Company

        deal.company = Company.objects.create(name="ООО «Вектор»")
        deal.save(update_fields=["company"])
        quote = self._quote(deal, 1, "qunsigned1", valid_until=date(2999, 1, 1))
        quote.total_incl_vat = Decimal("1234.50")
        quote.save(update_fields=["total_incl_vat"])
        PortalDocumentVerification.objects.create(
            code="qunsigned1",
            kind="quote",
            object_id=quote.pk,
            number="QT-1",
            date=date(2026, 11, 5),
            company_name="OOO",
        )
        body = self._get(api_client, "qunsigned1")
        assert (body["validity"], body["total"], body["currency"]) == ("valid", "1234.50", "UZS")
        assert body["recipient"] == "ООО «Вектор»"
        assert (body["signatory_name"], body["sha256_hash"], body["signed_at"]) == ("", None, None)

    def test_quote_response_leaks_no_internal_fields(self, api_client, deal):
        """Страница видна без входа: себестоимости, маржи, партнёра и токена доступа в ответе нет."""
        quote = self._quote(deal, 1, "qleak12345", valid_until=date(2999, 1, 1))
        # not a possible «seconds.fraction»: 37.77 once met the time of the document date in the answer
        quote.margin_percent = Decimal("98.76")
        quote.public_access_token = "secret-token-xyz"
        quote.save(update_fields=["margin_percent", "public_access_token"])
        self._doc("qleak12345")
        res = api_client.get("/api/portal/v1/verify/qleak12345")
        assert set(res.json()) == {
            "code", "kind", "number", "date", "company_name", "signatory_name", "signatory_position",
            "signatory_basis", "status", "sha256_hash", "signed_at", "revoked_at", "revocation_reason",
            "validity", "valid_until", "superseded_at", "superseded_by_version", "version", "recipient", "total", "currency",
        }  # fmt: skip
        raw = res.content.decode().lower()
        for secret in ("98.76", "secret-token-xyz", "margin", "cost", "supplier", "partner"):
            assert secret not in raw, secret
