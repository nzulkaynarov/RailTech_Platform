"""Модульные тесты шага подписи, кода проверки и печатных реквизитов (SIGN-3, ADR-0024)."""

from datetime import date

from rt_docs import validate_body

from app.services import documents, renders
from app.services.signing_resolve import basis_text


def test_verification_code_format_and_entropy() -> None:
    codes = {documents.generate_verification_code() for _ in range(100)}
    assert len(codes) == 100  # нет коллизий в выборке
    for code in codes:
        assert len(code) == 10
        # Проверяем отсутствие неоднозначных символов
        assert not any(c in code for c in "01OIL")
        assert code.isalnum() and code.isupper()


def test_basis_text_formulations() -> None:
    # Устав — без отметки
    assert basis_text("charter", None, None, None) is None
    # Приказ
    assert basis_text("order", "42-П", date(2026, 2, 1), None) == "Действует на основании приказа № 42-П от 01.02.2026"
    # Доверенность со сроком
    assert (
        basis_text("power_of_attorney", "Д-14/26", date(2026, 1, 15), date(2026, 12, 31))
        == "Действует по доверенности № Д-14/26 от 15.01.2026 (до 31.12.2026)"
    )


def test_signature_block_holds_only_what_the_body_contract_allows() -> None:
    """The basis of authority is not part of the party: it reaches the renderer as `meta.basis_text`
    (`test_letter_pdf_basis`, on the payload of a signed letter); in the body it made the PDF unbuildable."""
    empty = {"version": 1, "lang": "ru", "doc": {"type": "doc", "content": [{"type": "paragraph"}]}}
    built = renders._with_signature(empty, "Б. Х. Каримов", "Заместитель директора")
    assert built["doc"]["content"][-1]["attrs"]["parties"] == [
        {"position": "Заместитель директора", "name": "Б. Х. Каримов"}
    ]
    validate_body(built)
