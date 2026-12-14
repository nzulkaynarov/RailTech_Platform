"""Права подписи: выдаёт не больше, чем имеет сам; себе — только владелец платформы
(ADR-0033 п. 6, ACCESS-ZONES-SIGNING). EDS — на respx."""

from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.signing_limit import Terms, exceeding, widened
from tests.conftest import Web
from tests.eds_letters_support import EdsFake
from tests.roles import custom
from tests.test_eds_signing import AUTHORITY_ID, BASE, EDS_AUTHORITY, EDS_DETAIL, FORM, eds  # noqa: F401

# Хранитель реестра без пометки владельца: его собственное полномочие — letter_out и contract,
# до 10 000 000 UZS, до 2027-03-01 (ответ списка в фикстуре `eds`).
KEEPER = custom(31, "Хранитель реестра", {"eds.signing.manage": "full"})
ME = 7  # id сотрудника сессии в `tests/backends.py`


async def _keeper(web: Web) -> None:
    assert (await web.login([KEEPER])).status_code == 200


async def _issue(web: Web, **over: Any) -> httpx.Response:
    return await web.send("POST", f"{BASE}/authorities", json={**FORM, **over})


async def test_a_keeper_cannot_issue_authority_to_self(web: Web, eds: EdsFake) -> None:  # noqa: F811
    await _keeper(web)
    refused = await _issue(web, holder_id=str(ME))
    assert refused.status_code == 403
    body = refused.json()
    assert body["code"] == "FORBIDDEN"
    assert body["details"]["reason"] == "grant_exceeds_own"
    assert body["details"]["kind"] == "self"
    assert eds.made("POST", "signing/authorities") == []


async def test_the_platform_owner_issues_authority_to_self(web: Web, eds: EdsFake) -> None:  # noqa: F811
    assert (await web.login(["ADMIN"])).status_code == 200
    created = await _issue(web, holder_id=str(ME))
    assert created.status_code == 201, created.text
    assert len(eds.made("POST", "signing/authorities")) == 1
    assert eds.made("GET", "signing/authorities") == []  # владельца потолок не мерит


@pytest.mark.parametrize(
    ("over", "fields"),
    [
        ({"kinds": ["letter_out", "act"]}, ["kinds"]),
        ({"limit": {"amount": "10000000.01", "currency": "UZS"}}, ["limit"]),
        ({"limit": {"amount": "5.00", "currency": "USD"}}, ["limit"]),
        ({"limit": None}, ["limit"]),
        ({"valid_to": "2027-03-02"}, ["valid_to"]),
        ({"valid_to": None}, ["valid_to"]),
        ({"valid_from": "2026-02-28"}, ["valid_from"]),
    ],
)
async def test_issuing_above_own_authority_is_refused(
    web: Web,
    eds: EdsFake,  # noqa: F811
    over: dict[str, Any],
    fields: list[str],
) -> None:
    await _keeper(web)
    refused = await _issue(web, **over)
    assert refused.status_code == 403, refused.text
    details = refused.json()["details"]
    assert (details["reason"], details["kind"], details["fields"]) == (
        "grant_exceeds_own",
        "grant",
        fields,
    )
    assert eds.made("POST", "signing/authorities") == []
    asked = eds.made("GET", "signing/authorities")[0].url.params
    assert (asked["crm_user_id"], asked["status"]) == (str(ME), "active")


async def test_issuing_within_own_authority_is_allowed(web: Web, eds: EdsFake) -> None:  # noqa: F811
    await _keeper(web)
    within = await _issue(
        web,
        kinds=["contract"],
        limit={"amount": "1000.00", "currency": "UZS"},
        valid_to="2026-12-31",
    )
    assert within.status_code == 201, within.text
    assert len(eds.made("POST", "signing/authorities")) == 1


async def test_patch_widening_is_refused_narrowing_and_notes_are_allowed(
    web: Web,
    eds: EdsFake,  # noqa: F811
) -> None:
    await _keeper(web)
    url = f"{BASE}/authorities/{AUTHORITY_ID}"
    widened_limit: dict[str, Any] = {"limit": {"amount": "99999999.00", "currency": "UZS"}}
    extended: tuple[dict[str, Any], ...] = (
        {"valid_to": "2027-03-02"},
        {"valid_to": None},
        {"valid_from": "2026-02-28"},
    )
    for patch in (
        widened_limit,
        {"kinds": ["letter_out", "contract", "act"]},
        {"limit": None},
        *extended,
    ):
        # полномочие держателя 5 — по фикстуре: 10 000 000 UZS, два вида, до 2027-03-01;
        # потолок выдающего тот же, поэтому шире можно только за его пределы
        refused = await web.send("PATCH", url, json=patch)
        assert refused.status_code == 403, (patch, refused.text)
        assert refused.json()["details"]["reason"] == "grant_exceeds_own"
    assert eds.made("PATCH", f"signing/authorities/{AUTHORITY_ID}") == []
    narrowing: tuple[dict[str, Any], ...] = (
        {"limit": {"amount": "100.00", "currency": "UZS"}},
        {"valid_to": "2027-01-01"},
        {"valid_from": "2026-04-01"},
        {"note": "заметка"},
        {},
    )
    for patch in narrowing:
        assert (await web.send("PATCH", url, json=patch)).status_code == 200, patch


async def test_patch_of_own_authority_cannot_widen_it(web: Web, eds: EdsFake) -> None:  # noqa: F811
    await _keeper(web)
    own: dict[str, Any] = {**EDS_DETAIL, "holder": {"crm_user_id": ME, "full_name": "Иван Тестов"}}
    own["limit_amount"] = "100.00"
    eds.answer("GET", f"signing/authorities/{AUTHORITY_ID}", httpx.Response(200, json=own))
    url = f"{BASE}/authorities/{AUTHORITY_ID}"
    refused = await web.send("PATCH", url, json={"limit": {"amount": "200.00", "currency": "UZS"}})
    assert refused.status_code == 403
    assert refused.json()["details"]["kind"] == "self"
    assert (await web.send("PATCH", url, json={"note": "x"})).status_code == 200


def test_the_rule_measures_kinds_limit_term_and_what_widens() -> None:
    held = [Terms(("a",), Decimal("100"), "UZS", date(2027, 1, 1)), Terms(("b",), None, None, None)]
    assert exceeding(held, Terms(("a", "b"), Decimal("100"), "UZS", date(2027, 1, 1))) == []
    assert exceeding(held, Terms(("a",), Decimal("101"), "UZS", date(2027, 1, 1))) == ["limit"]
    assert exceeding(held, Terms(("a", "c"), None, None, None)) == ["kinds", "limit", "valid_to"]
    assert exceeding([], Terms(("a",), None, None, None)) == ["kinds"]
    old = Terms(("a",), Decimal("100"), "UZS", date(2027, 1, 1))
    assert not widened(old, Terms(("a",), Decimal("50"), "UZS", date(2026, 1, 1)))
    assert widened(old, Terms(("a", "b"), Decimal("100"), "UZS", date(2027, 1, 1)))


def _off_system_detail() -> dict[str, Any]:
    return {
        **EDS_DETAIL,
        "holder": None,
        "off_system_holder": {
            "erp_person_id": 17,
            "full_name": "Анна Пример",
            "position": "Директор",
        },
        "limit_amount": "100.00",
    }


async def test_patch_of_authority_without_account_measures_only_the_keeper_ceiling(
    web: Web,
    eds: EdsFake,  # noqa: F811
) -> None:
    """OBL-1: `holder = null` — не 500; потолок выдающего меряется, проверки «себе» нет."""
    await _keeper(web)
    eds.answer(
        "GET", f"signing/authorities/{AUTHORITY_ID}", httpx.Response(200, json=_off_system_detail())
    )
    url = f"{BASE}/authorities/{AUTHORITY_ID}"
    within = await web.send("PATCH", url, json={"limit": {"amount": "200.00", "currency": "UZS"}})
    assert within.status_code == 200, within.text
    above = await web.send(
        "PATCH", url, json={"limit": {"amount": "99999999.00", "currency": "UZS"}}
    )
    assert above.status_code == 403
    assert above.json()["details"]["reason"] == "grant_exceeds_own"
    assert above.json()["details"]["kind"] == "grant"
    longer = await web.send("PATCH", url, json={"valid_to": "2027-03-02"})
    assert longer.status_code == 403


async def test_holder_kind_tells_a_person_without_account_and_the_filter_ignores_none(
    web: Web,
    eds: EdsFake,  # noqa: F811
) -> None:
    await _keeper(web)
    eds.answer(
        "GET", f"signing/authorities/{AUTHORITY_ID}", httpx.Response(200, json=_off_system_detail())
    )
    detail = (await web.send("GET", f"{BASE}/authorities/{AUTHORITY_ID}")).json()
    assert (detail["holder_kind"], detail["erp_person_id"], detail["holder"]["id"]) == (
        "person",
        17,
        "person-17",
    )
    eds.answer("GET", "signing/authorities", httpx.Response(200, json={"items": [EDS_AUTHORITY]}))
    listed = (await web.send("GET", f"{BASE}/authorities")).json()["items"][0]
    assert listed["holder_kind"] == "employee"
    assert listed["erp_person_id"] is None
    # Фильтр ищет только сотрудников: ссылка человека без учётной записи — явный 422.
    assert (await web.send("GET", f"{BASE}/authorities?holder_id=person-17")).status_code == 422
