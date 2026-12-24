"""Логотип контрагента и фото контакта (ЕД-5, СУЩ-3; контракт BFF, тег `chats`).

ERP — на respx; ответы BFF сверяются со схемами platform-bff.yaml. Проверяется то, что делает BFF:
версия превращается в адрес на BFF с `?v=`, адресов хранилища в ответах нет, файл идёт в ERP как
есть, раздел каталога решает доступ до ERP, тело больше предела обрывается, отказы ERP по файлу —
422 с причиной.
"""

import json
from typing import Any

import httpx
import pytest
import respx

from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL, ERP_URL

API = f"{ERP_URL}/api/v1"
CARD = {
    "id": 7,
    "name": "ООО Клиент Юг",
    "inn": "300000555",
    "registration_number": None,
    "country": None,
    "legal_address": None,
    "crm_client_id": None,
    "logo_version": "a1b2c3d4e5",
    "roles": {
        "client": True,
        "supplier": False,
        "manufacturer": False,
        "partner": False,
        "organization": False,
    },
    "people": [
        {
            "id": 31,
            "name": "Анвар Клиентов",
            "position": "Главный инженер",
            "is_primary": True,
            "has_cabinet": False,
            "has_phone": True,
            "has_email": False,
            "photo_version": "f0f0f0f0f0",
        },
        {
            "id": 32,
            "name": "Нилуфар",
            "position": None,
            "is_primary": False,
            "has_cabinet": False,
            "has_phone": False,
            "has_email": True,
            "photo_version": None,
        },
    ],
    "bank_accounts": [],
    "accounts_masked": True,
    "brands": [],
    "do_not_work": None,
}
WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 "
FORM = {"file": ("logo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")}


async def upload(web: Web, url: str, files: dict[str, Any]) -> httpx.Response:
    return await web.client.put(url, files=files, headers={"X-CSRF-Token": web.csrf})


async def test_card_turns_versions_into_bff_addresses_only(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.get(f"{API}/parties/organizations/7/").mock(return_value=httpx.Response(200, json=CARD))
    response = await web.client.get("/api/v1/people/counterparties/7")
    assert response.status_code == 200, response.text
    check(response, "/people/counterparties/{id}", "get")
    body = response.json()
    assert body["logo_url"] == "/api/v1/people/counterparties/7/logo?v=a1b2c3d4e5"
    first, second = body["people"]
    assert first["photo_url"] == "/api/v1/people/contacts/31/photo?v=f0f0f0f0f0"
    assert second["photo_url"] is None
    # версии и адресов хранилища в ответе нет
    assert "logo_version" not in body
    assert "photo_version" not in first
    assert "/media/" not in response.text


async def test_logo_is_streamed_from_erp_as_webp(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    route = router.get(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(200, content=WEBP, headers={"content-type": "image/webp"})
    )
    response = await web.client.get(
        "/api/v1/people/counterparties/7/logo", params={"v": "a1", "size": "full"}
    )
    assert response.status_code == 200
    assert response.content == WEBP
    assert response.headers["content-type"] == "image/webp"
    assert "max-age=86400" in response.headers["cache-control"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert dict(route.calls.last.request.url.params) == {"size": "full"}


async def test_no_logo_is_404(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.get(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(404, json={"detail": "Not found."})
    )
    assert (await web.client.get("/api/v1/people/counterparties/7/logo")).status_code == 404
    # ERP ответил не картинкой — тоже «нет логотипа», а не страница с чужим типом
    router.get(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(200, text="<html>", headers={"content-type": "text/html"})
    )
    assert (await web.client.get("/api/v1/people/counterparties/7/logo")).status_code == 404


async def test_upload_passes_the_form_to_erp_and_returns_the_card(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    route = router.put(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(200, json=CARD)
    )
    response = await upload(web, "/api/v1/people/counterparties/7/logo", FORM)
    assert response.status_code == 200, response.text
    check(response, "/people/counterparties/{id}/logo", "put")
    assert response.json()["logo_url"].endswith("?v=a1b2c3d4e5")
    sent = route.calls.last.request
    assert sent.headers["content-type"].startswith("multipart/form-data")
    assert b"0" * 32 in sent.content


async def test_upload_refusals_of_erp_are_422_with_the_reason(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.put(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(400, json={"detail": "FILE_TYPE_NOT_ALLOWED"})
    )
    response = await upload(web, "/api/v1/people/counterparties/7/logo", FORM)
    assert response.status_code == 422
    assert response.json()["details"]["reason"] == "file_type_not_allowed"
    router.put(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(403, json={"detail": "ROLE_NOT_PERMITTED"})
    )
    assert (await upload(web, "/api/v1/people/counterparties/7/logo", FORM)).status_code == 403


async def test_upload_must_be_multipart_and_is_cut_at_the_limit(web: Web, be: Any) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    route = router.put(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(200, json=CARD)
    )
    plain = await web.send("PUT", "/api/v1/people/counterparties/7/logo", json={"a": 1})
    assert plain.status_code == 422
    assert plain.json()["details"]["reason"] == "multipart_required"
    big = {"file": ("logo.png", b"0" * (2 * 1024 * 1024 + 300 * 1024), "image/png")}
    response = await upload(web, "/api/v1/people/counterparties/7/logo", big)
    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert not route.called  # ERP тяжёлое тело не получил


async def test_section_decides_before_erp(web: Web, be: Any) -> None:
    await web.login(["ACCOUNTANT"])  # бухгалтер видит контрагентов, но не правит их
    router: respx.MockRouter = be.router
    route = router.put(f"{API}/parties/organizations/7/logo/").mock(
        return_value=httpx.Response(200, json=CARD)
    )
    response = await upload(web, "/api/v1/people/counterparties/7/logo", FORM)
    assert response.status_code == 403
    assert not route.called
    delete = await web.send("DELETE", "/api/v1/people/counterparties/7/logo")
    assert delete.status_code == 403
    assert not route.called


async def test_contact_photo_roundtrip(web: Web, be: Any, check: ContractChecker) -> None:
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.put(f"{API}/parties/people/31/photo/").mock(
        return_value=httpx.Response(200, json={"id": 31, "photo_version": "0a0a0a0a0a"})
    )
    response = await upload(web, "/api/v1/people/contacts/31/photo", FORM)
    assert response.status_code == 200, response.text
    check(response, "/people/contacts/{id}/photo", "put")
    assert response.json() == {
        "id": "31",
        "photo_url": "/api/v1/people/contacts/31/photo?v=0a0a0a0a0a",
    }
    router.delete(f"{API}/parties/people/31/photo/").mock(
        return_value=httpx.Response(200, json={"id": 31, "photo_version": None})
    )
    removed = await web.send("DELETE", "/api/v1/people/contacts/31/photo")
    assert removed.json() == {"id": "31", "photo_url": None}
    router.get(f"{API}/parties/people/31/photo/").mock(
        return_value=httpx.Response(200, content=WEBP, headers={"content-type": "image/webp"})
    )
    served = await web.client.get("/api/v1/people/contacts/31/photo", params={"v": "x"})
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/webp"


async def test_people_list_carries_the_photo_address(
    web: Web, be: Any, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    router: respx.MockRouter = be.router
    router.get(f"{API}/parties/people/").mock(
        return_value=httpx.Response(
            200,
            json={
                "count": 1,
                "next": None,
                "previous": None,
                "results": [
                    {
                        "id": 31,
                        "name": "Анвар",
                        "position": None,
                        "has_email": False,
                        "has_phone": False,
                        "is_primary": True,
                        "company": {"id": 7, "name": "ООО Клиент Юг"},
                        "kind": "client",
                        "photo_version": "f0f0f0f0f0",
                    }
                ],
            },
        )
    )
    response = await web.client.get("/api/v1/people/contacts")
    check(response, "/people/contacts", "get")
    assert (
        response.json()["items"][0]["photo_url"] == "/api/v1/people/contacts/31/photo?v=f0f0f0f0f0"
    )


async def test_client_contact_right_goes_to_erp_with_the_requisites_permission(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """КЛИЕНТ-1: «Может подтверждать» клиентского контакта — то же право, что у реквизитов."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    route = router.patch(f"{API}/parties/people/31/cabinet-right/").mock(
        return_value=httpx.Response(200, json={"id": 31, "can_act": True})
    )
    response = await web.send(
        "PATCH", "/api/v1/people/contacts/31/cabinet-right", json={"can_act": True}
    )
    assert response.status_code == 200, response.text
    check(response, "/people/contacts/{id}/cabinet-right", "patch")
    assert response.json() == {"id": "31", "can_act": True}
    assert route.calls.last.request.read() == b'{"can_act":true}'

    refused = await web.send(
        "PATCH", "/api/v1/people/contacts/31/cabinet-right", json={"can_act": "x"}
    )
    assert refused.status_code == 422


async def test_client_contact_edit_goes_to_erp_and_gives_no_values_back(
    web: Web, be: Any, check: ContractChecker
) -> None:
    """КОНТ-1: контакт из ERP правится в ERP; в ответе только «есть ли», без адреса и телефона."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    route = router.patch(f"{API}/parties/people/31/").mock(
        return_value=httpx.Response(
            200, json={"id": 31, "position": "Директор", "has_email": True, "has_phone": False}
        )
    )
    response = await web.send(
        "PATCH",
        "/api/v1/people/contacts/31",
        json={"email": " a@b.example.uz ", "position": "Директор"},
    )
    assert response.status_code == 200, response.text
    check(response, "/people/contacts/{id}", "patch")
    assert response.json() == {
        "id": "31",
        "position": "Директор",
        "is_primary": False,
        "has_email": True,
        "has_phone": False,
    }
    assert json.loads(route.calls.last.request.read()) == {
        "email": "a@b.example.uz",
        "position": "Директор",
    }

    router.patch(f"{API}/parties/people/32/").mock(
        return_value=httpx.Response(409, json={"detail": "CONTACT_EXISTS"})
    )
    taken = await web.send("PATCH", "/api/v1/people/contacts/32", json={"email": "a@b.example.uz"})
    assert taken.status_code == 409
    assert taken.json()["details"]["reason"] == "contact_exists"

    router.patch(f"{API}/parties/people/33/").mock(
        return_value=httpx.Response(409, json={"detail": "CONTACT_EMAIL_AMBIGUOUS"})
    )
    ambiguous = await web.send(
        "PATCH", "/api/v1/people/contacts/33", json={"email": "a@b.example.uz"}
    )
    assert ambiguous.status_code == 409
    assert ambiguous.json()["details"]["reason"] == "contact_exists"
    assert ambiguous.json()["details"]["fields"] == ["email"]


async def test_client_contact_from_crm_is_edited_in_crm_keeping_the_rest(web: Web, be: Any) -> None:
    """КОНТ-1: контакт из CRM ведёт CRM — BFF отправляет в CRM полную запись с одним новым полем."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.patch(f"{API}/parties/people/31/").mock(
        return_value=httpx.Response(
            409, json={"detail": "CONTACT_OWNED_BY_CRM", "crm_client_id": 77, "crm_contact_id": 501}
        )
    )
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(
            200,
            json={
                "suggestions": [],
                "contacts": [
                    {
                        "id": 501,
                        "full_name": "Азиз Каримов",
                        "position": None,
                        "phone_e164": "+998901112233",
                        "email": None,
                        "telegram_identity_id": 9,
                        "is_primary": True,
                        "note": "ключевой",
                        "preferred_channel": "telegram",
                    }
                ],
            },
        )
    )
    put = router.put(f"{CRM_URL}/api/v1/clients/77/contacts/501").mock(
        return_value=httpx.Response(200, json={})
    )
    response = await web.send(
        "PATCH", "/api/v1/people/contacts/31", json={"email": "aziz@b.example.uz"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": "31",
        "position": None,
        "is_primary": True,
        "has_email": True,
        "has_phone": True,
    }
    assert json.loads(put.calls.last.request.read()) == {
        "full_name": "Азиз Каримов",
        "position": None,
        "phone": "+998901112233",
        "email": "aziz@b.example.uz",
        "is_primary": True,
        "note": "ключевой",
        "telegram_identity_id": 9,
        "preferred_channel": "telegram",
        "edited_fields": ["email"],
    }

    put.mock(
        return_value=httpx.Response(
            409, json={"code": "conflict", "details": {"reason": "erp_unavailable"}}
        )
    )
    down = await web.send("PATCH", "/api/v1/people/contacts/31", json={"email": "y@b.example.uz"})
    assert down.status_code == 503
    assert down.json()["details"]["reason"] == "erp_unavailable"

    put.mock(
        return_value=httpx.Response(
            409, json={"code": "conflict", "details": {"reason": "email_taken", "field": "email"}}
        )
    )
    taken = await web.send("PATCH", "/api/v1/people/contacts/31", json={"email": "x@b.example.uz"})
    assert taken.status_code == 409
    assert taken.json()["details"]["reason"] == "contact_exists"


async def test_a_long_phone_of_erp_is_not_sent_back_with_an_edit_of_the_position(
    web: Web, be: Any
) -> None:
    """ERP keeps phones up to 50 characters, CRM's PUT takes 32: what was not edited does not
    go back, so CRM does not refuse the whole edit."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.patch(f"{API}/parties/people/31/").mock(
        return_value=httpx.Response(
            409, json={"detail": "CONTACT_OWNED_BY_CRM", "crm_client_id": 77, "crm_contact_id": 501}
        )
    )
    long_phone = "+998 71 200-00-00, +998 90 000-00-00 (12)"
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(
            200,
            json={
                "contacts": [
                    {"id": 501, "full_name": "A", "is_primary": False, "phone_e164": long_phone}
                ]
            },
        )
    )
    put = router.put(f"{CRM_URL}/api/v1/clients/77/contacts/501").mock(
        return_value=httpx.Response(200, json={})
    )

    response = await web.send("PATCH", "/api/v1/people/contacts/31", json={"position": "P"})

    assert response.status_code == 200, response.text
    sent = json.loads(put.calls.last.request.read())
    assert (sent["phone"], sent["position"], sent["edited_fields"]) == (None, "P", ["position"])
    assert len(long_phone) > 32


async def test_primary_mark_goes_to_erp_and_to_crm_for_crm_contacts(web: Web, be: Any) -> None:
    """«Главный» контакт: ERP пишет свой; контакт из CRM — полная запись в CRM с отметкой."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    erp = router.patch(f"{API}/parties/people/34/").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 34,
                "position": None,
                "is_primary": True,
                "has_email": True,
                "has_phone": False,
            },
        )
    )
    done = await web.send("PATCH", "/api/v1/people/contacts/34", json={"is_primary": True})
    assert done.status_code == 200, done.text
    assert done.json()["is_primary"] is True
    assert json.loads(erp.calls.last.request.read()) == {"is_primary": True}

    router.patch(f"{API}/parties/people/35/").mock(
        return_value=httpx.Response(
            409, json={"detail": "CONTACT_OWNED_BY_CRM", "crm_client_id": 77, "crm_contact_id": 502}
        )
    )
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(
            200,
            json={
                "suggestions": [],
                "contacts": [
                    {
                        "id": 502,
                        "full_name": "Дилноза Рашидова",
                        "position": None,
                        "phone_e164": None,
                        "email": "d@b.example.uz",
                        "telegram_identity_id": None,
                        "is_primary": False,
                        "note": None,
                        "preferred_channel": None,
                    }
                ],
            },
        )
    )
    put = router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(
        return_value=httpx.Response(200, json={})
    )
    release = router.post(f"{API}/parties/people/35/release-primary/").mock(
        return_value=httpx.Response(200, json={"released": []})
    )
    crm = await web.send("PATCH", "/api/v1/people/contacts/35", json={"is_primary": True})
    assert crm.status_code == 200, crm.text
    assert release.call_count == 1
    assert crm.json()["is_primary"] is True
    assert json.loads(put.calls.last.request.read())["is_primary"] is True


def _crm_primary_row() -> dict[str, Any]:
    return {
        "id": 502,
        "full_name": "Дилноза Рашидова",
        "position": None,
        "phone_e164": None,
        "email": "d@b.example.uz",
        "telegram_identity_id": None,
        "is_primary": True,
        "note": None,
        "preferred_channel": None,
    }


async def test_primary_held_by_crm_contact_is_demoted_in_crm_before_erp_marks(
    web: Web, be: Any
) -> None:
    """Прежний главный — контакт CRM: СНАЧАЛА CRM снимает отметку, ПОТОМ ERP отмечает."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    order: list[str] = []
    held = {"detail": "PRIMARY_HELD_BY_CRM", "crm_client_id": 77, "crm_contact_ids": [502]}

    def erp(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        order.append("erp+demoted" if body.get("crm_demoted") == [502] else "erp")
        if body.get("crm_demoted") == [502]:
            return httpx.Response(
                200,
                json={
                    "id": 34,
                    "position": None,
                    "is_primary": True,
                    "has_email": True,
                    "has_phone": False,
                },
            )
        return httpx.Response(409, json=held)

    def crm_put(request: httpx.Request) -> httpx.Response:
        order.append("crm")
        assert json.loads(request.read())["is_primary"] is False
        return httpx.Response(200, json={})

    router.patch(f"{API}/parties/people/34/").mock(side_effect=erp)
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(200, json={"suggestions": [], "contacts": [_crm_primary_row()]})
    )
    router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(side_effect=crm_put)

    done = await web.send("PATCH", "/api/v1/people/contacts/34", json={"is_primary": True})

    assert done.status_code == 200, done.text
    assert done.json()["is_primary"] is True
    assert order == ["erp", "crm", "erp+demoted"]


async def test_primary_mark_with_only_an_archived_crm_primary_goes_straight_to_erp(
    web: Web, be: Any
) -> None:
    """Контакт CRM удалён (в ERP в архиве): ERP не отвечает 409, CRM не трогаем (раньше — 404)."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    erp = router.patch(f"{API}/parties/people/34/").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 34,
                "position": None,
                "is_primary": True,
                "has_email": True,
                "has_phone": False,
            },
        )
    )
    crm_put = router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(
        return_value=httpx.Response(404, json={"detail": "Контакт не найден."})
    )

    done = await web.send("PATCH", "/api/v1/people/contacts/34", json={"is_primary": True})

    assert done.status_code == 200, done.text
    assert done.json()["is_primary"] is True
    assert erp.call_count == 1
    assert not crm_put.called


async def test_primary_mark_fails_after_crm_demoted_leaves_no_primary_not_a_wrong_one(
    web: Web, be: Any
) -> None:
    """Второй шаг (ERP) упал после снятия в CRM: главного нет нигде, ответ — ошибка."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    calls = {"erp": 0, "crm": 0}

    def erp(request: httpx.Request) -> httpx.Response:
        calls["erp"] += 1
        if calls["erp"] == 1:
            return httpx.Response(
                409,
                json={
                    "detail": "PRIMARY_HELD_BY_CRM",
                    "crm_client_id": 77,
                    "crm_contact_ids": [502],
                },
            )
        return httpx.Response(500, json={"detail": "boom"})

    def crm_put(request: httpx.Request) -> httpx.Response:
        calls["crm"] += 1
        return httpx.Response(200, json={})

    router.patch(f"{API}/parties/people/34/").mock(side_effect=erp)
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(200, json={"suggestions": [], "contacts": [_crm_primary_row()]})
    )
    router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(side_effect=crm_put)

    failed = await web.send("PATCH", "/api/v1/people/contacts/34", json={"is_primary": True})

    assert failed.status_code >= 400
    assert calls == {"erp": 2, "crm": 1}, "CRM уже снял, ERP повторили один раз и сдались"


async def test_crm_step_failing_keeps_erp_untouched(web: Web, be: Any) -> None:
    """Первый шаг (CRM) упал: ERP второй раз не вызывается, прежний главный остаётся."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    erp = router.patch(f"{API}/parties/people/34/").mock(
        return_value=httpx.Response(
            409,
            json={"detail": "PRIMARY_HELD_BY_CRM", "crm_client_id": 77, "crm_contact_ids": [502]},
        )
    )
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(200, json={"suggestions": [], "contacts": [_crm_primary_row()]})
    )
    router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(
        return_value=httpx.Response(500, json={})
    )

    failed = await web.send("PATCH", "/api/v1/people/contacts/34", json={"is_primary": True})

    assert failed.status_code >= 400
    assert erp.call_count == 1


async def test_crm_contact_refused_by_erp_checks_never_reaches_crm(web: Web, be: Any) -> None:
    """КОНТ-1: адрес чужой компании с Кабинетом ERP раньше CRM, в CRM ничего не уходит."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    router.patch(f"{API}/parties/people/31/").mock(
        return_value=httpx.Response(409, json={"detail": "CONTACT_EMAIL_AMBIGUOUS"})
    )
    crm_get = router.get(f"{CRM_URL}/api/v1/clients/77/contacts")
    crm_put = router.put(f"{CRM_URL}/api/v1/clients/77/contacts/501")
    response = await web.send(
        "PATCH", "/api/v1/people/contacts/31", json={"email": "boss@b.example.uz"}
    )
    assert response.status_code == 409, response.text
    assert not crm_get.called
    assert not crm_put.called


def _owned_by_crm(router: respx.MockRouter) -> None:
    router.patch(f"{API}/parties/people/35/").mock(
        return_value=httpx.Response(
            409, json={"detail": "CONTACT_OWNED_BY_CRM", "crm_client_id": 77, "crm_contact_id": 502}
        )
    )
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(
            200, json={"suggestions": [], "contacts": [{**_crm_primary_row(), "is_primary": False}]}
        )
    )


async def test_crm_contact_mark_releases_erp_primary_before_crm_marks(web: Web, be: Any) -> None:
    """Явная отметка контакта CRM: СНАЧАЛА ERP снимает своих главных, ПОТОМ CRM ставит отметку."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    order: list[str] = []
    _owned_by_crm(router)

    def release(request: httpx.Request) -> httpx.Response:
        order.append("erp-release")
        return httpx.Response(200, json={"released": [11]})

    def crm_put(request: httpx.Request) -> httpx.Response:
        order.append("crm-mark")
        return httpx.Response(200, json={})

    router.post(f"{API}/parties/people/35/release-primary/").mock(side_effect=release)
    router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(side_effect=crm_put)

    done = await web.send("PATCH", "/api/v1/people/contacts/35", json={"is_primary": True})

    assert done.status_code == 200, done.text
    assert order == ["erp-release", "crm-mark"]


async def test_crm_mark_failing_after_erp_release_leaves_no_primary(web: Web, be: Any) -> None:
    """Второй шаг (CRM) упал после снятия в ERP: главного нет нигде, ответ — ошибка."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    _owned_by_crm(router)
    release = router.post(f"{API}/parties/people/35/release-primary/").mock(
        return_value=httpx.Response(200, json={"released": [11]})
    )
    router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(
        return_value=httpx.Response(500, json={})
    )

    failed = await web.send("PATCH", "/api/v1/people/contacts/35", json={"is_primary": True})

    assert failed.status_code >= 400
    assert release.call_count == 1


async def test_erp_release_failing_never_reaches_crm(web: Web, be: Any) -> None:
    """Первый шаг (ERP) упал: CRM не вызывается, прежний главный остаётся."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    _owned_by_crm(router)
    router.post(f"{API}/parties/people/35/release-primary/").mock(
        return_value=httpx.Response(500, json={})
    )
    put = router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(
        return_value=httpx.Response(200, json={})
    )

    failed = await web.send("PATCH", "/api/v1/people/contacts/35", json={"is_primary": True})

    assert failed.status_code >= 400
    assert put.call_count == 0


async def test_primary_retry_without_crm_demoted_when_the_snapshot_already_cleared_it(
    web: Web, be: Any
) -> None:
    """К повтору снимок CRM уже снял отметку в ERP: пустой список, вызов без `crm_demoted`."""
    await web.login(["DIRECTOR"])
    router: respx.MockRouter = be.router
    bodies: list[dict[str, Any]] = []

    def erp(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        bodies.append(body)
        if len(bodies) == 1:
            return httpx.Response(
                409,
                json={
                    "detail": "PRIMARY_HELD_BY_CRM",
                    "crm_client_id": 77,
                    "crm_contact_ids": [502],
                },
            )
        if len(bodies) == 2:
            return httpx.Response(
                409,
                json={"detail": "PRIMARY_HELD_BY_CRM", "crm_client_id": 77, "crm_contact_ids": []},
            )
        return httpx.Response(
            200,
            json={
                "id": 34,
                "position": None,
                "is_primary": True,
                "has_email": True,
                "has_phone": False,
            },
        )

    router.patch(f"{API}/parties/people/34/").mock(side_effect=erp)
    router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(200, json={"suggestions": [], "contacts": [_crm_primary_row()]})
    )
    router.put(f"{CRM_URL}/api/v1/clients/77/contacts/502").mock(
        return_value=httpx.Response(200, json={})
    )

    done = await web.send("PATCH", "/api/v1/people/contacts/34", json={"is_primary": True})

    assert done.status_code == 200, done.text
    assert [b.get("crm_demoted") for b in bodies] == [None, [502], None]


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("cut"), httpx.Response(502)],
    ids=["timeout", "cut", "502"],
)
async def test_contact_edit_names_a_silent_erp(web: Web, be: Any, failure: Any) -> None:
    """Первый вызов правки — в ERP: обрыв, таймаут и 502 называются так же, как отказ через CRM."""
    await web.login(["DIRECTOR"])
    route = be.router.patch(f"{API}/parties/people/31/")
    if isinstance(failure, httpx.Response):
        route.mock(return_value=failure)
    else:
        route.mock(side_effect=failure)

    response = await web.send("PATCH", "/api/v1/people/contacts/31", json={"position": "Юрист"})

    assert response.status_code == 503, response.text
    assert response.json()["code"] == "BACKEND_UNAVAILABLE"
    assert response.json()["details"]["reason"] == "erp_unavailable"


@pytest.mark.parametrize(
    ("reason", "answered", "status"),
    [
        ("contact_other_company", 409, 409),
        ("contact_refused", 422, 422),
        ("contact_busy", 409, 409),
    ],
)
async def test_a_refusal_of_erp_is_not_called_unavailable(
    web: Web, be: Any, reason: str, answered: int, status: int
) -> None:
    await web.login(["DIRECTOR"])
    be.router.patch(f"{API}/parties/people/31/").mock(
        return_value=httpx.Response(
            409, json={"detail": "CONTACT_OWNED_BY_CRM", "crm_client_id": 77, "crm_contact_id": 501}
        )
    )
    be.router.get(f"{CRM_URL}/api/v1/clients/77/contacts").mock(
        return_value=httpx.Response(
            200, json={"contacts": [{"id": 501, "full_name": "A", "is_primary": False}]}
        )
    )
    be.router.put(f"{CRM_URL}/api/v1/clients/77/contacts/501").mock(
        return_value=httpx.Response(
            answered, json={"code": "x", "details": {"failure_code": reason}}
        )
    )

    response = await web.send("PATCH", "/api/v1/people/contacts/31", json={"position": "Юрист"})

    assert response.status_code == status, response.text
    assert response.json()["details"]["reason"] == reason
