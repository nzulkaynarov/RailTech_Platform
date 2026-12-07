"""КП на общем генераторе rt_docs (план 2.6): письмо-предложение с проекцией для клиента, разделы, примечания,
опциональные позиции вне итога; проект — знаком, подписанное — кодом и QR проверки."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone

from crm.models import Quote, QuoteItem
from crm.tests.test_invoice_rt_docs import _texts
from crm.tests.test_sign_draft_mark import world  # noqa: F401 — общий мир продавца, сделки и КП


@pytest.fixture(autouse=True)
def _rt_docs(settings):
    settings.RT_DOCS_DOCUMENTS = ("invoice", "act", "contract", "quote")
    settings.CABINET_URL = "https://cabinet.example.test"


def _lines(quote: Quote) -> None:
    item = QuoteItem.DisplayType
    QuoteItem.objects.create(quote=quote, display_type=item.SECTION, imported_raw_name="Тормозная система")
    QuoteItem.objects.create(
        quote=quote, imported_raw_name="Колодка тормозная", mpn="KT-100", quantity=2, frozen_base_price=Decimal("50")
    )
    QuoteItem.objects.create(quote=quote, display_type=item.NOTE, imported_raw_name="Поставка партиями")
    QuoteItem.objects.create(
        quote=quote, imported_raw_name="Набор креплений", is_optional=True, quantity=1, frozen_base_price=Decimal("7")
    )
    quote.recalculate_totals()


def _render(quote: Quote) -> dict:
    from rt_docs import pdf as rt_pdf

    from crm.services.quotes import QuoteLifecycleService

    seen: dict = {}
    real = rt_pdf.render_pdf

    def spy(body, **kwargs):
        seen["body"], seen["kwargs"] = body, kwargs
        return real(body, **kwargs)

    with patch.object(rt_pdf, "render_pdf", spy):
        QuoteLifecycleService.generate_pdf(quote.id)
    quote.refresh_from_db()
    quote.pdf_file.open("rb")
    try:
        seen["pdf"] = quote.pdf_file.read()
    finally:
        quote.pdf_file.close()
    seen["text"] = " ".join(_texts(seen["body"]["doc"]))
    return seen


@pytest.mark.django_db
def test_quote_is_a_letter_with_sections_notes_and_optional_lines(world):  # noqa: F811
    _lines(world["quote"])
    seen = _render(world["quote"])
    assert seen["pdf"].startswith(b"%PDF")
    text = seen["text"]
    for expected in (
        "Тормозная система",
        "Колодка тормозная",
        "Арт. изготовителя KT-100",
        "Поставка партиями",
        "Итого, сум",
        "Опционально (не входит в итог)",
        "Набор креплений",
    ):
        assert expected in text, expected
    for secret in ("frozen_base_price", "Себестоимость", "Наценка"):
        assert secret not in text
    meta = seen["kwargs"]["meta"]
    # Сетка документа (план ДОК-4): вид — крупно, клиент — в окне конверта, номер и заявка — в инфоблоке.
    assert meta.kind_label == "Коммерческое предложение"
    assert meta.addressee[0] == "Buyer LLC" and meta.addressee_strong == 0
    assert [row.role for row in meta.info[:2]] == ["number", "date"]
    # Клиенту без сокращений: строка номера — «Номер», заголовок — «Коммерческое предложение № …».
    assert meta.info[0].label == "Номер"
    assert meta.title.startswith("Коммерческое предложение № ")
    assert "КП" not in meta.title and all("КП" not in row.label for row in meta.info)
    assert seen["kwargs"]["draft"] is True, "КП до отправки — проект, не оферта"
    assert "к оплате" not in text, "КП — необязывающее предложение: итог без «к оплате»"


@pytest.mark.django_db
def test_quote_prints_issue_date_and_deal_manager_not_calculator(world):  # noqa: F811
    """Стенд 23, п. 5: дата — выдачи (решение директора), не создания черновика; менеджер — сделки, не считавший."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from django.contrib.auth import get_user_model

    quote = world["quote"]
    user_model = get_user_model()
    seller = user_model.objects.create_user(username="deal_mgr", email="deal.mgr@example.test", password="x")
    seller.first_name, seller.last_name = "Продавец", "Сделкин"
    seller.save()
    calculator = user_model.objects.create_user(username="calc", email="calc@example.test", password="x")
    calculator.first_name, calculator.last_name = "Расчётчик", "Снабженцев"
    calculator.save()
    quote.deal.manager = seller
    quote.deal.save(update_fields=["manager"])
    decided = datetime(2026, 12, 6, 12, 0, tzinfo=ZoneInfo("Asia/Tashkent"))
    Quote.objects.filter(pk=quote.pk).update(
        prepared_by=calculator,
        created_at=datetime(2026, 12, 1, 9, 0, tzinfo=ZoneInfo("Asia/Tashkent")),
        director_decided_at=decided,
    )
    quote.refresh_from_db()
    _lines(quote)
    seen = _render(quote)
    info = {row.label: row.value for row in seen["kwargs"]["meta"].info}
    assert info["Дата"] == "06.12.2026"
    assert info["Менеджер"] == "Продавец Сделкин"
    assert "Снабженцев" not in " ".join(info.values())
    assert seen["kwargs"]["meta"].date.isoformat() == "2026-12-06"


@pytest.mark.django_db
def test_signed_quote_prints_the_stamp_and_verification(world):  # noqa: F811
    quote = world["quote"]
    Quote.objects.filter(pk=quote.pk).update(
        verification_code="QT12CD34",
        signatory_name="Иванов И. И.",
        signatory_position="Директор",
        signed_at=timezone.now(),
        frozen_at=timezone.now(),
    )
    _lines(quote)
    seen = _render(quote)
    assert "Директор Иванов И. И." in seen["text"] and "Подписано электронной подписью" in seen["text"]
    meta = seen["kwargs"]["meta"]
    assert (meta.verification_code, meta.verification_url) == ("QT12CD34", "https://cabinet.example.test/v/QT12CD34")
    assert meta.qr_caption == "Проверить подлинность: cabinet.example.test/v/QT12CD34"
    assert meta.qr_caption == "Проверить подлинность: cabinet.example.test/v/QT12CD34"


@pytest.mark.django_db
def test_sent_unsigned_quote_gets_a_verification_code_and_qr(world):  # noqa: F811
    """IQ-1: отправленное КП без ЭЦП тоже проверяется по QR: код, запись для /v/<код>, подпись «Проверить подлинность»."""
    from portal.models import PortalDocumentVerification

    quote = world["quote"]
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now(), number="KP-2026/001")
    quote.refresh_from_db()
    _lines(quote)
    seen = _render(quote)
    quote.refresh_from_db()
    code = quote.verification_code
    assert len(code) == 10
    meta = seen["kwargs"]["meta"]
    assert meta.verification_url == f"https://cabinet.example.test/v/{code}"
    assert meta.qr_caption == f"Проверить подлинность: cabinet.example.test/v/{code}"
    assert "Подписано электронной подписью" not in seen["text"]
    record = PortalDocumentVerification.objects.get(code=code)
    assert (record.kind, record.object_id, record.number, record.status) == ("quote", quote.pk, "KP-2026/001", "valid")


@pytest.mark.django_db
def test_quote_falls_back_to_django_templates_when_switched_off(world, settings):  # noqa: F811
    settings.RT_DOCS_DOCUMENTS = ("invoice", "act", "contract")
    _lines(world["quote"])
    from rt_docs import pdf as rt_pdf

    from crm.services.quotes import QuoteLifecycleService

    with patch.object(rt_pdf, "render_pdf", side_effect=AssertionError("rt_docs не должен вызываться")):
        QuoteLifecycleService.generate_pdf(world["quote"].id)
