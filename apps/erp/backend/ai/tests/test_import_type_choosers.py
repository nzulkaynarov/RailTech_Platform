"""Типы, которые окно проверки предлагает сотруднику, — ровно те, что ERP ему разрешит (IMPORT-TRUE-1)."""

from __future__ import annotations

import pytest
from ai import views_imports
from ai.services import review


def answer(code: str | None = None) -> dict:
    return {"type": {"code": code, "options": list(review.TYPES)}}


@pytest.fixture
def holding(monkeypatch):
    def grant(*permissions: str) -> None:
        monkeypatch.setattr(views_imports, "_granted", lambda _user: frozenset(permissions))

    return grant


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("held", "offered"),
    [
        (("supply.manage",), ["price_list"]),
        (("quote.build",), ["request"]),
        (("supply.manage", "quote.build", "settings.edit"), list(review.TYPES)),
    ],
)
def test_only_the_types_the_server_accepts_are_offered(held, offered, holding):
    holding(*held)
    kind = views_imports._for_user(None, answer())["type"]
    assert (kind["options"], kind["who_can"]) == (offered, [])


@pytest.mark.django_db
def test_nobody_to_choose_names_who_can(holding, monkeypatch):
    holding()
    asked: list[str] = []
    monkeypatch.setattr(views_imports, "holders_of", lambda perm: asked.append(perm) or [])
    monkeypatch.setattr(views_imports, "people", lambda users, assign=False: [{"name": "Админ", "assign": assign}])
    kind = views_imports._for_user(None, answer())["type"]
    assert (kind["options"], kind["who_can"]) == ([], [{"name": "Админ", "assign": True}])
    assert asked == ["supply.manage", "quote.build"]


@pytest.mark.django_db
def test_the_current_type_stays_in_the_list(holding):
    holding()
    kind = views_imports._for_user(None, answer("price_list"))["type"]
    assert (kind["options"], kind["who_can"]) == (["price_list"], [])
