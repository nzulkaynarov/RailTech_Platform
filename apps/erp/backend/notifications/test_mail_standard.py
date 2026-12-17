"""DOC-MAIL-STD: письмо с документом — по стандарту документов §8–§9 (docs/architecture/documents-standard.md):
подложка #F8FAFC, без цветной полосы и тени, одна графитовая кнопка, подпись исполнителя вместо имени платформы."""

import re
from pathlib import Path

import pytest
from django.template import Context, Template

from notifications.emails import _render_bodies

QUOTE = {
    "recipient_name": "Алиса",
    "seller_name": "ООО «Север-Трейд»",
    "brand_name": "ООО «Север-Трейд»",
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
    assert text.rstrip().endswith("ООО «Север-Трейд»")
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


# ── одна оболочка и одна кнопка у всех писем (стандарт §8) ─────────────────────────────────────────────────────────

EMAILS = Path(__file__).resolve().parent.parent / "templates" / "emails"
BUTTON_STYLE = "padding:10px 20px; font-size:14px; font-weight:600"


def test_every_html_mail_extends_the_shared_shell():
    outside = [
        p.name
        for p in EMAILS.glob("*.html")
        if p.name != "base.html" and 'extends "emails/base.html"' not in p.read_text()
    ]
    assert outside == []


def test_every_button_has_the_standard_size_and_colour():
    for path in EMAILS.glob("*.html"):
        for anchor in re.findall(r"<a [^>]*display:inline-block[^>]*>", path.read_text()):
            assert BUTTON_STYLE in anchor, f"{path.name}: {anchor[:120]}"
        assert "#2563eb" not in path.read_text(), path.name


@pytest.mark.django_db
def test_supplier_mails_use_the_shell_and_are_signed_by_the_sender():
    context = {
        "supplier_name": "Поставщик",
        "reference": "PR-1",
        "number": "ORD-1",
        "sender_name": "Мария Тестова",
        "signed": True,
        "executor_name": "Мария Тестова",
        "executor_email": "maria@own.example",
        "lines": [{"name": "Позиция", "article": "A1", "quantity": "2", "unit": "шт"}],
        "platform_name": "Платформа",
    }
    for template, number in (("price_request", "PR-1"), ("supplier_order", "ORD-1")):
        _s, text, html = _render_bodies(template, context)
        assert "background-color:#F8FAFC" in html and number in html.split("Consolas", 1)[1][:200]
        assert "Мария Тестова" in html and "maria@own.example" in html
        assert "Ответьте на это письмо" in html


@pytest.mark.django_db
def test_footer_tells_the_truth_about_replying():
    letter = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR, "signed": True})[2]
    assert "Ответьте на это письмо — ответ получит ваш менеджер." in letter
    assert "отправлено автоматически" not in letter
    automatic = _render_bodies(
        "setup_password", {"first_name": "А", "setup_url": "https://x/y", "platform_name": "Платформа"}
    )[2]
    assert "Письмо отправлено автоматически" in automatic and "Ответьте на это письмо" not in automatic


@pytest.mark.django_db
def test_only_the_document_number_is_monospace_and_the_company_has_one_spelling():
    shell = Template('{% extends "emails/base.html" %}{% block header_hint %}Личный кабинет клиента{% endblock %}')
    html = shell.render(Context({"brand_name": "Север-Трейд", "platform_name": "Платформа"}))
    assert re.search(r"Consolas[^>]*></span>|Consolas,monospace;\"></span>", html)  # подпись шапки — не моно
    letter = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR, "signed": True})[2]
    assert letter.count("ООО «Север-Трейд»") >= 4  # шапка, текст, подпись, подвал — одно написание


@pytest.mark.django_db
def test_email_brand_gives_one_company_name_to_the_whole_letter():
    from accounts.models import Company, CompanyDocumentProfile
    from notifications.emails import email_brand

    company = Company.objects.create(name="Север-Трейд", inn="1")
    CompanyDocumentProfile.objects.create(company=company, legal_name="ООО «Север-Трейд»")
    brand = email_brand(company)
    assert brand["seller_name"] == brand["brand_name"] == "ООО «Север-Трейд»"


@pytest.mark.django_db
def test_quote_mail_version_two_says_it_replaces_version_one():
    """QUOTE-V2-CLIENT: тема и тело письма с версией > 1 называют её обновлённой и говорят, какую версию она заменяет."""
    subject, text, html = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR, "quote_version": 2, "replaces_version": 1})
    assert "Обновлённое коммерческое предложение" in subject
    assert "№ RFQ-1126-01 (версия 2) — заменяет версию 1" in subject
    for body in (text, html):
        assert "обновлённое коммерческое предложение" in body
        assert "(версия 2) — оно заменяет версию 1." in body
    assert "в.2" not in subject


@pytest.mark.django_db
def test_quote_mail_version_one_has_no_replacement_words():
    subject, text, html = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR, "quote_version": 1})
    assert "Обновлённое" not in subject and "заменяет" not in subject
    for body in (text, html):
        assert "заменяет" not in body and "обновлённое" not in body


@pytest.mark.django_db
def test_mail_signature_prints_the_position_only_when_the_employee_has_one():
    """Должность — из карточки сотрудника; её нет — строки нет и по умолчанию не подставляется."""
    without = {k: v for k, v in EXECUTOR.items() if k != "executor_position"}
    _s, text, html = _render_bodies("quote_sent", {**QUOTE, **without})
    for body in (text, html):
        assert "Иван Петров" in body and "Менеджер по продажам" not in body
    _s, text_with, html_with = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR})
    assert "Менеджер по продажам" in text_with and "Менеджер по продажам" in html_with


@pytest.mark.django_db
def test_quote_mail_names_the_version_the_client_saw_not_version_minus_one():
    """Версия 3 заменяет версию 1 (v2 клиенту не уходила): письмо называет ту, что он видел."""
    subject, text, html = _render_bodies("quote_sent", {**QUOTE, **EXECUTOR, "quote_version": 3, "replaces_version": 1})
    assert "(версия 3) — заменяет версию 1" in subject and "заменяет версию 2" not in subject
    for body in (text, html):
        assert "(версия 3) — оно заменяет версию 1." in body


@pytest.mark.django_db
def test_quote_mail_without_a_seen_version_is_the_plain_first_send_text():
    """Версия 2 после «Исправить» до отправки: клиент прежней не видел — обычный текст, без «заменяет»."""
    subject, text, html = _render_bodies(
        "quote_sent", {**QUOTE, **EXECUTOR, "quote_version": 2, "replaces_version": None}
    )
    assert "Обновлённое" not in subject and "заменяет" not in subject
    for body in (text, html):
        assert "заменяет" not in body and "обновлённое" not in body
