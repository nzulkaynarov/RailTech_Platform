"""A set edit follows untouched sections and never gives back what was narrowed by hand."""

import pytest

from app.domain.platform_roles import keep_narrowed
from app.domain.staff_access_notice import notice_letter, notice_texts


@pytest.mark.parametrize(
    ("row", "base", "new", "result"),
    [
        ({"admin": "read"}, {"admin": "read"}, {"admin": "full"}, {"admin": "full"}),
        ({}, {"admin": "full"}, {"admin": "full"}, {}),
        ({"admin": "read"}, {"admin": "full"}, {"admin": "full"}, {"admin": "read"}),
        ({"admin": "read"}, {"admin": "full"}, {}, {}),
        ({}, {}, {"admin": "read"}, {"admin": "read"}),
        ({"admin": "full"}, {"admin": "read"}, {"admin": "read"}, {"admin": "read"}),
    ],
)
def test_sections(
    row: dict[str, str], base: dict[str, str], new: dict[str, str], result: dict[str, str]
) -> None:
    assert keep_narrowed((row, []), (base, []), (new, []))[0] == result


def test_fields() -> None:
    _, fields = keep_narrowed(({}, ["a"]), ({}, ["a", "b"]), ({}, ["a", "b", "c"]))
    assert fields == ["a", "c"]


@pytest.mark.parametrize("language", ["ru", "uz", "en", "de"])
def test_the_notice_letter_names_the_employee_and_carries_the_sentence(language: str) -> None:
    title, sentence = notice_texts(language, "temporary_password", admin="Demo", when="01.01.2027")
    body = notice_letter(language, name="Anna", sentence=sentence)
    assert title
    assert "Demo" in sentence
    assert "01.01.2027" in sentence
    assert "Anna" in body
    assert sentence in body
    assert "{" not in body
