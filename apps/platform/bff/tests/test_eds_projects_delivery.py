"""EDS · Проект: отметки доставки «В пути / Доставлено» и файл подтверждения (L0-1).

ERP — на respx (`eds_projects_support`), ответы BFF — по схемам platform-bff.yaml. BFF не решает:
право `fulfillment.manage`, переход и поля проверяет ERP; здесь — раздел (`eds.projects` чтение),
форма multipart как есть, id сделки и файла — из карточки, а не из запроса, перевод отказов ERP и
поток файла как вложения.
"""

import re
from typing import Any

import httpx
import pytest

from app.eds_projects import _ERP_REASONS
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.eds_projects_support import DEAL, PDF, ProjectsFake, card, erp_error
from tests.roles import Role

BASE = "/api/v1/eds/projects"
NUMBER = "ПР-2026-104"


def fulfillment(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": "SHIPPED",
        "status_name": "Отгружено",
        "expected_delivery_date": "2026-12-01",
        "shipped_at": "2026-10-28T10:00:00+05:00",
        "delivered_at": None,
        "accepted_at": None,
        "tracking_number": "",
        "carrier": "",
        "actions": ["in_transit", "delivered"],
        "proof_attachment_id": None,
        "proof_name": None,
    }
    return {**base, **over}


@pytest.fixture
def erp(be: Backends) -> ProjectsFake:
    fake = ProjectsFake(be)
    fake.cards[DEAL] = card(fulfillment=fulfillment())
    return fake


async def _as(web: Web, role: Role) -> None:
    assert (await web.login([role])).status_code == 200


def _form(**fields: str) -> dict[str, Any]:
    return {"data": fields, "files": {"file": ("pod.pdf", PDF, "application/pdf")}}


def _delivered_card() -> dict[str, Any]:
    return card(
        fulfillment=fulfillment(
            status="DELIVERED",
            status_name="Доставлено",
            delivered_at="2026-11-02T12:00:00+05:00",
            tracking_number="CMR-0042",
            actions=[],
            proof_attachment_id=77,
            proof_name="pod.pdf",
        )
    )


async def test_card_shows_actions_and_hides_the_file_id(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "SUPPLY")
    erp.cards[DEAL] = _delivered_card()
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    f = response.json()["fulfillment"]
    assert f["actions"] == []
    assert f["proof_name"] == "pod.pdf"
    assert f["proof_url"] == f"/api/v1/eds/projects/{NUMBER}/delivery/proof"
    assert "proof_attachment_id" not in f


async def test_card_without_proof_has_no_link(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "SUPPLY")
    f = (await web.client.get(f"{BASE}/{NUMBER}")).json()["fulfillment"]
    assert f["actions"] == ["in_transit", "delivered"]
    assert f["proof_name"] is None
    assert f["proof_url"] is None


@pytest.mark.parametrize("role", ["SUPPLY", "DIRECTOR", "MANAGER"])
async def test_mark_goes_to_the_erp_as_is_for_a_reader(
    web: Web, erp: ProjectsFake, check: ContractChecker, role: Role
) -> None:
    await _as(web, role)
    erp.answer("POST", rf"projects/{DEAL}/delivery/", httpx.Response(200, json=_delivered_card()))
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="delivered", on_date="2026-11-02", waybill="CMR-0042"),
    )
    check(response, "/eds/projects/{ref}/delivery", "post")
    assert response.json()["fulfillment"]["status"] == "DELIVERED"
    [call] = erp.calls_to("POST", rf"projects/{DEAL}/delivery/")
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert PDF in call.content
    assert b"CMR-0042" in call.content
    assert call.headers["authorization"].startswith("Bearer ")


async def test_mark_needs_the_section_and_csrf(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "ADMIN")  # у админа платформы раздела «Проекты» нет
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery", headers={"X-CSRF-Token": web.csrf}, **_form(action="delivered")
    )
    assert response.status_code == 403
    await _as(web, "SUPPLY")
    response = await web.client.post(f"{BASE}/{NUMBER}/delivery", **_form(action="delivered"))
    assert response.status_code == 403
    assert erp.posts() == []


async def test_mark_must_be_multipart(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "SUPPLY")
    response = await web.send("POST", f"{BASE}/{NUMBER}/delivery", json={"action": "delivered"})
    assert response.status_code == 422
    assert erp.posts() == []


async def test_mark_on_a_wrong_year_number_is_not_found(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "SUPPLY")
    response = await web.client.post(
        f"{BASE}/ПР-2025-104/delivery",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="delivered"),
    )
    assert response.status_code == 404
    assert erp.posts() == []


@pytest.mark.parametrize(
    ("status", "code", "expected", "reason", "field"),
    [
        (403, "ROLE_NOT_PERMITTED", 403, "role_not_permitted", None),
        (409, "DELIVERY_TRANSITION_NOT_ALLOWED", 409, "delivery_transition_not_allowed", None),
        (409, "FULFILLMENT_NOT_READY", 409, "fulfillment_not_ready", None),
        (409, "CONTRACT_NOT_SIGNED", 409, "contract_not_signed", None),
        (409, "INVOICE_NOT_ISSUED", 409, "invoice_not_issued", None),
        (400, "DELIVERY_DATE_IN_FUTURE", 422, "delivery_date_in_future", "on_date"),
        (400, "DELIVERY_DATE_BEFORE_SHIPPED", 422, "delivery_date_before_shipped", "on_date"),
        (400, "WAYBILL_TOO_LONG", 422, "waybill_too_long", "waybill"),
        (400, "PROOF_INVALID", 422, "proof_invalid", "file"),
    ],
)
async def test_erp_refusals_are_translated(
    web: Web,
    erp: ProjectsFake,
    status: int,
    code: str,
    expected: int,
    reason: str,
    field: str | None,
) -> None:
    await _as(web, "SUPPLY")
    erp.answer("POST", r"projects/\d+/delivery/", erp_error(status, code))
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="delivered", on_date="2026-11-02"),
    )
    assert response.status_code == expected
    body = response.json()
    assert body["details"]["reason"] == reason
    if field:
        assert body["details"]["fields"] == [field]
    if expected != 403:
        assert body["message"] == _ERP_REASONS[code], "текст отказа — словами для сотрудника"


async def test_proof_streams_as_an_attachment_with_the_id_from_the_card(
    web: Web, erp: ProjectsFake, be: Backends
) -> None:
    erp.cards[DEAL] = _delivered_card()
    seen: list[str] = []

    def download(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, content=PDF, headers={"Content-Type": "text/html"})

    be.router.get(
        url__regex=rf"^{re.escape(ERP_URL)}/api/v1/sourcing/attachments/\d+/download/$"
    ).mock(side_effect=download)
    await _as(web, "MANAGER")
    response = await web.client.get(f"{BASE}/{NUMBER}/delivery/proof")
    assert response.status_code == 200
    assert response.content == PDF
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["content-type"].startswith("application/octet-stream")
    assert "sandbox" in response.headers["content-security-policy"]
    assert seen == ["/api/v1/sourcing/attachments/77/download/"]


async def test_proof_without_a_file_is_not_found(web: Web, erp: ProjectsFake) -> None:
    await _as(web, "MANAGER")
    response = await web.client.get(f"{BASE}/{NUMBER}/delivery/proof")
    assert response.status_code == 404


# ── КЛИЕНТ-ЗА-2: поставка и акт за клиента ──────────────────────────────────────────────────


def _line(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "line_no": 1,
        "title": "Светофор",
        "quantity": 8,
        "unit": "шт",
        "status": "disputed",
        "eta": None,
        "shipped_at": None,
        "tracking": "",
        "actions": ["settle"],
        "client_record": {
            "kind": "claim",
            "recorded_by_name": "Демо Снабженцев",
            "channel": "phone",
            "counterparty_person": "Каримов А.",
            "occurred_on": "2026-11-29",
            "evidence_name": "",
            "claim": "Трещина",
            "resolution": "",
            "resolution_note": "",
            "settled_by_name": "",
        },
    }
    return {**base, **over}


async def test_lines_carry_actions_and_the_record(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "SUPPLY")
    erp.cards[DEAL] = card(delivery_lines=[_line()])
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    [line] = response.json()["delivery_lines"]
    assert line["actions"] == ["settle"]
    assert line["client_record"]["counterparty_person"] == "Каримов А."


async def test_client_record_goes_to_the_erp_as_is_with_the_deal_id_from_the_card(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    await _as(web, "SUPPLY")
    erp.answer(
        "POST",
        rf"projects/{DEAL}/delivery-client/",
        httpx.Response(200, json=card(delivery_lines=[_line(status="accepted", actions=[])])),
    )
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery/client",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="accept", channel="phone", counterparty_person="Каримов А."),
    )
    check(response, "/eds/projects/{ref}/delivery/client", "post")
    assert response.json()["delivery_lines"][0]["status"] == "accepted"
    [call] = erp.calls_to("POST", rf"projects/{DEAL}/delivery-client/")
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert "Каримов А.".encode() in call.content


async def test_client_record_needs_the_section_csrf_and_multipart(
    web: Web, erp: ProjectsFake
) -> None:
    await _as(web, "ADMIN")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery/client",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="accept"),
    )
    assert response.status_code == 403
    await _as(web, "SUPPLY")
    assert (
        await web.client.post(f"{BASE}/{NUMBER}/delivery/client", **_form(action="accept"))
    ).status_code == 403
    response = await web.send("POST", f"{BASE}/{NUMBER}/delivery/client", json={"action": "accept"})
    assert response.status_code == 422
    assert erp.posts() == []


@pytest.mark.parametrize(
    ("status", "code", "expected", "field"),
    [
        (403, "ROLE_NOT_PERMITTED", 403, None),
        (409, "DELIVERY_LINE_ALREADY_ACCEPTED", 409, None),
        (409, "DELIVERY_LINE_ALREADY_DISPUTED", 409, None),
        (409, "DELIVERY_LINE_NOT_DELIVERED", 409, None),
        (409, "DELIVERY_LINE_NOT_SHIPPED", 409, None),
        (409, "DELIVERY_LINE_NOT_DISPUTED", 409, None),
        (400, "REASON_REQUIRED", 422, None),
        (400, "NOTE_REQUIRED", 422, "note"),
        (400, "RESOLUTION_INVALID", 422, "outcome"),
        (400, "LINE_NOT_FOUND", 422, "line_nos"),
        (400, "CHANNEL_INVALID", 422, "channel"),
        (400, "COUNTERPARTY_PERSON_REQUIRED", 422, "counterparty_person"),
    ],
)
async def test_client_record_refusals_are_translated(
    web: Web, erp: ProjectsFake, status: int, code: str, expected: int, field: str | None
) -> None:
    await _as(web, "SUPPLY")
    erp.answer("POST", r"projects/\d+/delivery-client/", erp_error(status, code))
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery/client",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="claim"),
    )
    assert response.status_code == expected
    body = response.json()
    if field:
        assert body["details"]["fields"] == [field]
    if expected != 403:
        assert body["message"] == _ERP_REASONS[code]


@pytest.mark.parametrize(
    ("body", "details", "who"),
    [
        (
            {"by": "Каримов А.", "side": "client", "at": "2026-09-27T10:15:00+05:00"},
            {"by": "Каримов А.", "side": "client", "at": "2026-09-27T10:15:00+05:00"},
            None,
        ),
        (
            {"by": "Каримов А.", "side": "you", "at": "2026-09-27T10:15:00+05:00"},
            {"by": "Каримов А.", "side": "you", "at": "2026-09-27T10:15:00+05:00"},
            None,
        ),
        ({"by": "Каримов А.", "side": "you"}, {}, None),
        ({"by": "kassa@demo.test", "side": "staff", "at": "2026-09-27T10:15:00+05:00"}, {}, None),
        (
            {"who_can": [{"name": "Демо Складов", "position": "Кладовщик", "id": 7}]},
            {},
            [{"name": "Демо Складов", "position": "Кладовщик"}],
        ),
    ],
)
async def test_a_refused_line_says_who_decided_or_who_moves_it(
    web: Web,
    erp: ProjectsFake,
    check: ContractChecker,
    body: dict[str, object],
    details: dict[str, str],
    who: list[dict[str, str]] | None,
) -> None:
    """WAY-ACCEPT-1: имя решившего (без почты) и делающих следующий шаг доходит до экрана."""
    await _as(web, "SUPPLY")
    code = "DELIVERY_LINE_NOT_SHIPPED" if who else "DELIVERY_LINE_ALREADY_ACCEPTED"
    erp.answer(
        "POST",
        r"projects/\d+/delivery-client/",
        httpx.Response(409, json={"detail": code, **body}),
    )
    response = await web.client.post(
        f"{BASE}/{NUMBER}/delivery/client",
        headers={"X-CSRF-Token": web.csrf},
        **_form(action="accept"),
    )
    assert response.status_code == 409
    check(response, "/eds/projects/{ref}/delivery/client", "post")
    error = response.json()
    assert {k: v for k, v in error["details"].items() if k in ("by", "side", "at")} == details
    assert error.get("who_can") == who


async def test_act_accepted_goes_to_the_erp_with_the_act_id_from_the_card(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    from tests.eds_projects_support import ACT_ID, act_card

    erp.cards[DEAL] = card(act=act_card())
    erp.answer("POST", rf"acts/{ACT_ID}/mark-accepted/", httpx.Response(200, json={}))
    await _as(web, "ACCOUNTANT")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/act/accepted",
        headers={"X-CSRF-Token": web.csrf},
        data={"channel": "email", "counterparty_person": "Каримов А.", "note": "Письмом"},
        files={"file": ("a.pdf", PDF, "application/pdf")},
    )
    check(response, "/eds/projects/{ref}/act/accepted", "post")
    [call] = erp.calls_to("POST", rf"acts/{ACT_ID}/mark-accepted/")
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert "Каримов А.".encode() in call.content
    assert PDF in call.content


@pytest.mark.parametrize("role", ["SUPPLY", "ENGINEER", "ADMIN"])
async def test_act_accepted_needs_the_full_section(web: Web, erp: ProjectsFake, role: Role) -> None:
    await _as(web, role)
    response = await web.client.post(
        f"{BASE}/{NUMBER}/act/accepted",
        headers={"X-CSRF-Token": web.csrf},
        **_form(channel="email"),
    )
    assert response.status_code == 403
    assert erp.posts() == []


async def test_act_accepted_translates_the_basis_refusal(web: Web, erp: ProjectsFake) -> None:
    from tests.eds_projects_support import ACT_ID, act_card

    erp.cards[DEAL] = card(act=act_card())
    erp.answer("POST", rf"acts/{ACT_ID}/mark-accepted/", erp_error(400, "ACCEPT_BASIS_REQUIRED"))
    await _as(web, "ACCOUNTANT")
    response = await web.client.post(
        f"{BASE}/{NUMBER}/act/accepted",
        headers={"X-CSRF-Token": web.csrf},
        **_form(channel="email"),
    )
    assert response.status_code == 422
    assert response.json()["details"]["fields"] == ["note"]
    assert response.json()["message"] == _ERP_REASONS["ACCEPT_BASIS_REQUIRED"]


async def test_card_names_what_comes_before_delivery(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """WAY-3: шаг поставки считает ERP, BFF передаёт его как есть."""
    await _as(web, "MANAGER")
    erp.cards[DEAL] |= {
        "delivery_wait": "receipt",
        "delivery_can_act": True,
        "delivery_order": "ЗП-2026-040",
    }
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    body = response.json()
    assert (body["delivery_wait"], body["delivery_can_act"], body["delivery_order"]) == (
        "receipt",
        True,
        "ЗП-2026-040",
    )


async def test_card_names_the_owed_mark_and_the_partial_shipments(
    web: Web, erp: ProjectsFake, check: ContractChecker
) -> None:
    """SHIP-NEXT-1: отметку, которую ждёт проект, и трек-номера отгрузок считает ERP."""
    await _as(web, "MANAGER")
    erp.cards[DEAL] |= {
        "delivery_wait": "mark",
        "delivery_mark": "in_transit",
        "shipment_trackings": ["TRK-1", "TRK-2"],
    }
    response = await web.client.get(f"{BASE}/{NUMBER}")
    check(response, "/eds/projects/{ref}", "get")
    body = response.json()
    assert (body["delivery_mark"], body["shipment_trackings"]) == ("in_transit", ["TRK-1", "TRK-2"])
