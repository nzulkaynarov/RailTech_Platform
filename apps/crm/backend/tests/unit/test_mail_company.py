"""Организация из письма: чистый разбор без БД (MAIL-COMPANY). Названия и номера вымышленные."""

import pytest

from app.domain.mail_company import CompanyHint, detect, sender_domain


def _hint(**kw: str) -> CompanyHint:
    base = {"from_name": "", "from_email": "x@mail.ru", "subject": "", "text": "", "tail": ""}
    return detect(**{**base, **kw})


def test_signature_with_quoted_name_and_tax_id() -> None:
    hint = _hint(
        from_email="buyer@romashka.example",
        text="Нужны шпалы, партия 200 шт.",
        tail='-- \nИван Иванов\nООО "Ромашка Трейд"\nИНН 123456789\n+998 90 000 00 00',
    )
    assert hint.name == "ООО «Ромашка Трейд»"
    assert hint.tax_id == "123456789"
    assert hint.domain == "romashka.example"
    assert hint.raw == "ООО «Ромашка Трейд»"


def test_name_in_sender_display_name() -> None:
    assert _hint(from_name="Анна (ООО Лотос)").name == "ООО Лотос"


def test_latin_suffix_form() -> None:
    assert _hint(tail="Best regards,\nJohn\nNorth Rail LLC").name == "North Rail LLC"


def test_uzbek_form() -> None:
    assert _hint(tail="MChJ «Temir Yo'l»").name == "MChJ «Temir Yo'l»"


def test_public_mail_gives_no_domain_and_falls_to_tax_id() -> None:
    hint = _hint(from_email="a@gmail.com", text="Реквизиты: ИНН: 305555555")
    assert hint.domain is None
    assert hint.name is None
    assert hint.raw == "305555555"


def test_body_with_two_different_companies_is_ambiguous() -> None:
    hint = _hint(text="Купили у ООО «Альфа», хотим у ООО «Бета». ИНН 111111111, ИНН 222222222")
    assert hint.name is None
    assert hint.tax_id is None


def test_body_with_single_company_is_taken() -> None:
    assert _hint(text="Мы, ООО «Альфа», просим КП.").name == "ООО «Альфа»"


def test_signature_wins_over_body_mention() -> None:
    hint = _hint(text="Видели у ООО «Бета».", tail="ООО «Альфа»")
    assert hint.name == "ООО «Альфа»"


def test_nothing_found_is_empty_but_domain_is_kept() -> None:
    hint = _hint(from_email="a@corp.example", text="Здравствуйте, нужна цена.")
    assert hint.name is None
    assert hint.tax_id is None
    assert hint.raw == "corp.example"
    assert _hint().empty


@pytest.mark.parametrize(
    ("email", "domain"),
    [
        ("a@Corp.Example", "corp.example"),
        ("a@mail.ru", None),
        ("a@sub.gmail.com", None),
        ("nodomain", None),
    ],
)
def test_sender_domain(email: str, domain: str | None) -> None:
    assert sender_domain(email) == domain
