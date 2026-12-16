"""Правило выдачи «не выше своего уровня» (ADR-0033 п. 6): сравнение матриц и вид ошибки."""

import pytest

from app.api.errors import status_for
from app.domain.errors import ForbiddenError, GrantExceedsError
from app.domain.platform_roles import exceeding


@pytest.mark.parametrize(
    ("have", "want", "sections"),
    [
        ({}, {}, []),
        ({"crm.leads": "full"}, {"crm.leads": "full"}, []),
        ({"crm.leads": "full"}, {"crm.leads": "read"}, []),
        ({"crm.leads": "read"}, {"crm.leads": "full"}, ["crm.leads"]),
        ({}, {"crm.clients": "read"}, ["crm.clients"]),
        ({"crm.leads": "full"}, {"crm.leads": "read", "admin": "read"}, ["admin"]),
        # порядок — каталога, а не запроса
        ({}, {"admin": "full", "crm.leads": "read"}, ["crm.leads", "admin"]),
    ],
)
def test_sections_above_own_level(
    have: dict[str, str], want: dict[str, str], sections: list[str]
) -> None:
    assert exceeding(have, (), want, ())[0] == sections


def test_restricted_fields_above_own_are_reported() -> None:
    sections, fields = exceeding({}, ("margin",), {}, ("margin", "cost"))
    assert (sections, fields) == ([], ["cost"])


def test_denial_is_a_403_with_its_own_code() -> None:
    error = GrantExceedsError("x", sections=["admin"], fields=[])
    assert isinstance(error, ForbiddenError)
    assert (error.code, status_for(error), error.details["sections"]) == (
        "grant_exceeds_own",
        403,
        ["admin"],
    )


def test_a_restricting_flag_is_never_above_own_rights() -> None:
    """`catalog_own_only` сужает права: это не «выше своего уровня»."""
    assert exceeding({}, (), {}, ("catalog_own_only",)) == ([], [])
