"""DOC-MAIL-STD: письмо с документом — по стандарту документов §8–§9 (docs/architecture/documents-standard.md):
подложка #F8FAFC, без цветной полосы и тени, одна графитовая кнопка, подпись исполнителя вместо имени платформы."""

import pytest

from notifications.emails import _render_bodies

QUOTE = {
    "recipient_name": "Алиса",
    "seller_name": "ООО «Вагонсервис»",
    "brand_name": "ООО «Вагонсервис»",
    "brand_accent": "#7a1f1f",
    "quote_number": "RFQ-1126-01",
    "quote_version": 4,
    "total_incl_vat": "1 000 UZS",
    "valid_until": "01.01.2027",
    "public_link": "https://cabinet.example/d/token",
    "platform_name": "RailTech Platform",
    "signed": True,
}
EXECUTOR = {
    "executor_name": "Иван Петров",
    "executor_position": "Менеджер по продажам",
    "executor_phone": "+998 90 000 00 00",
    "executor_email": "ivan@own.example",
}


@pytest.mark.django_db
def test_document_mail_shell_follows_the_standard():
    _s, _t, html = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR})
    assert "background-color:#F8FAFC" in html
    assert "border:1px solid #E2E8F0" in html
    assert "box-shadow" not in html
    assert "#7a1f1f" not in html and "#1e3a8a" not in html  # цветной шапки нет
    assert "#2563eb" not in html  # синей кнопки нет
    assert html.count("background-color:#0F172A") == 1  # одна главная кнопка — графит
    assert "RFQ-1126-01" in html.split("Consolas", 1)[1][:200]  # номер документа моно справа в шапке


@pytest.mark.django_db
def test_document_mail_is_signed_by_the_executor_not_the_platform():
    _s, text, html = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR})
    for body in (text, html):
        assert "Иван Петров" in body
        assert "Менеджер по продажам" in body and "+998 90 000 00 00" in body and "ivan@own.example" in body
    assert "RailTech Platform" not in text
    assert "RailTech Platform" not in html


@pytest.mark.django_db
def test_document_mail_without_executor_is_signed_by_the_company():
    _s, text, html = _render_bodies("quote_sent", QUOTE)
    assert text.rstrip().endswith("ООО «Вагонсервис»")
    assert "RailTech Platform" not in text and "RailTech Platform" not in html


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("template", "context"),
    [
        (
            "document_link_sent",
            {"kind": "invoice", "number": "INV-1", "total": "1", "seller_name": "Свой", "public_link": "https://x/y"},
        ),
        (
            "generated_document",
            {
                "document_title": "Письмо",
                "document_number": "OUT-1",
                "seller_name": "Свой",
                "company_name": "Свой",
                "public_link": "https://x/y",
            },
        ),
    ],
)
def test_other_document_mails_use_the_same_signature_and_shell(template, context):
    _s, text, html = _render_bodies(
        template, {**context, **EXECUTOR, "platform_name": "RailTech Platform", "signed": True}
    )
    assert "Иван Петров" in text and "Иван Петров" in html
    assert "RailTech Platform" not in text
    assert "#2563eb" not in html and "background-color:#F8FAFC" in html
