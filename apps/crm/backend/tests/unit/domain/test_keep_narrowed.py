"""A set edit follows untouched sections and never gives back what was narrowed by hand."""

import pytest

from app.domain.platform_roles import keep_narrowed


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
