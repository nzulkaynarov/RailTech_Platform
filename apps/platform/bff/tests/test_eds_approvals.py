"""EDS · КП на одобрение и документы на согласовании (контракт BFF 0.24.0, D1-4).

EDS и ERP — на respx (`eds_approvals_support`), ответы BFF проверяются по схемам platform-bff.yaml.
Проверяется то, что делает BFF: разделы каталога (КП — `eds.drafts`, служебки — `eds.memo.approve`
и чтение `eds.memo.create`; роль без раздела — 403 до EDS), токен доступа EDS из обмена токена CRM,
адресация по id и по номеру, состав КП и контакт клиента из ERP с частичным ответом `sources`,
себестоимость и маржа только с группой `cost_margin` (негативный тест), перевод ошибок решения EDS.
Решения (чек-лист, права шага, статусы) принимает EDS.
"""

import json
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL
from tests.eds_approvals_support import (
    MEMO_DOC,
    MEMO_NUMBER,
    MEMO_ROUTE,
    QUOTE_NUMBER,
    QUOTE_ROUTE,
    QUOTE_ROUTE_OLD,
    ApprovalsFake,
    availability,
    checklist_green,
    erp_quote,
    handed_over_record,
    memo_doc,
    memo_route,
    quote_route,
    snapshot,
    staff_decision,
    step,
)
from tests.eds_letters_support import person
from tests.roles import Role, custom

BASE = "/api/v1/eds"
QUOTE = f"{BASE}/quotes/{QUOTE_ROUTE}"
MEMO = f"{BASE}/memo-approvals/{MEMO_DOC}"


@pytest.fixture
def eds(be: Backends) -> ApprovalsFake:
    return ApprovalsFake(be)


async def _director(web: Web) -> None:
    assert (await web.login(["DIRECTOR"])).status_code == 200


def _red(*codes: str) -> list[dict[str, Any]]:
    """Чек-лист, где перечисленные строки красные."""
    return [{**c, "ok": False} if c["code"] in codes else c for c in checklist_green()]


# --- КП: список ----------------------------------------------------------------------------------


async def test_quote_list_maps_rows_with_snapshot_and_the_eds_token(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes", params=[("limit", 20)])

    check(response, "/eds/quotes", "get")
    assert response.json() == {
        "items": [
            {
                "id": QUOTE_ROUTE,
                "number": QUOTE_NUMBER,
                "version": 2,
                "superseded_by": None,
                "request_number": "ЗВ-2026-104",
                "client_name": "ООО «Демо-Трейд»",
                "total": {"amount": "125000000.00", "currency": "UZS"},
                "due": "2026-10-29",
                "status": "open",
                "quote_state": None,
                "can_decide": True,
                "outgoing_number": None,
                "created_at": "2026-10-28T08:56:00Z",
            }
        ],
        "next_cursor": None,
    }
    [call] = eds.made("GET", "approvals")
    assert call.url.params["mine"] == "true"
    assert call.url.params.get_list("template") == ["quote"]
    assert call.url.params["limit"] == "20"
    assert call.headers["authorization"] == "Bearer eds-access-1"
    assert eds.sso_auds == ["erp", "eds"]


async def test_manager_sees_all_quotes_without_snapshot_data(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """EDS не отдаёт снимок КП тому, кто не решает шаг: клиент и сумма в списке пусты."""
    eds.routes[QUOTE_ROUTE] = quote_route(quote=None, can_decide=False, allowed_decisions=[])
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(
        f"{BASE}/quotes", params=[("scope", "all"), ("status", "open"), ("status", "approved")]
    )

    check(response, "/eds/quotes", "get")
    [row] = response.json()["items"]
    assert row["client_name"] is None
    assert row["total"] is None
    assert row["can_decide"] is False
    [call] = eds.made("GET", "approvals")
    assert call.url.params["mine"] == "false"
    assert call.url.params.get_list("status") == ["open", "approved"]


@pytest.mark.parametrize("roles", [["ADMIN"], ["SUPPLY"], ["ENGINEER"], ["ACCOUNTANT"]])
async def test_roles_without_the_drafts_section_get_403_before_eds(
    web: Web, eds: ApprovalsFake, roles: list[Role]
) -> None:
    assert (await web.login(roles)).status_code == 200
    for method, url, body in (
        ("GET", f"{BASE}/quotes", None),
        ("GET", QUOTE, None),
        ("POST", f"{QUOTE}/decision", {"decision": "approve"}),
    ):
        response = (
            await web.client.get(url) if method == "GET" else await web.send("POST", url, json=body)
        )
        assert response.status_code == 403, url
        assert response.json()["details"]["resource"] == "eds.drafts"
    assert eds.calls == []
    assert eds.exchange.call_count == 0


def _eds_forbids(eds: ApprovalsFake, route_id: str) -> None:
    """EDS не пускает не-заместителя на чужой шаг: 403 `forbidden` (`access.acting_on_behalf`)."""
    eds.overrides[("POST", f"approvals/{route_id}/decision")] = lambda _r: httpx.Response(
        403, json={"code": "FORBIDDEN", "message": "Не ваш шаг.", "source": "eds", "details": {}}
    )


async def test_deputy_manager_decides_the_quote_step_of_the_replaced_director(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """СЦ-9: у менеджера `eds.drafts` только на чтение, но шаг замещаемого он решает: BFF не режет
    по разделу, право и замещение проверяет EDS."""
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == 200
    check(response, "/eds/quotes/{id}/decision", "post")
    assert len(eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision")) == 1


async def test_manager_who_is_not_a_deputy_gets_eds_403_on_a_quote_step(
    web: Web, eds: ApprovalsFake
) -> None:
    _eds_forbids(eds, QUOTE_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == 403
    assert response.json()["source"] == "eds"


def _not_your_step(eds: ApprovalsFake, route: str) -> None:
    eds.overrides[("POST", f"approvals/{route}/decision")] = lambda _r: httpx.Response(
        403,
        json={
            "code": "FORBIDDEN",
            "message": "Не ваш шаг.",
            "source": "eds",
            "details": {"reason": "not_your_step"},
        },
    )


async def test_quote_not_your_step_names_holders_to_one_who_lacks_the_section(
    web: Web, eds: ApprovalsFake, be: Backends
) -> None:
    asked: list[str] = []

    def crm_holders(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["section"])
        return httpx.Response(
            200, json=[{"id": 9, "full_name": "Дарья Директорова", "position": "Директор"}]
        )

    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(side_effect=crm_holders)
    _not_your_step(eds, QUOTE_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.json()["who_can"] == [{"name": "Дарья Директорова", "position": "Директор"}]
    assert asked == ["eds.drafts"]  # право текущего шага `approvals.decide`


async def test_memo_not_your_step_names_the_addressee_of_the_step(
    web: Web, eds: ApprovalsFake, be: Backends
) -> None:
    """Реальная форма EDS: шаг 1 служебки назначен адресату (`crm_user_id`, без имени), имя —
    в `Document.addressee`. CRM не спрашиваем."""
    crm = be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(return_value=httpx.Response(403))
    eds.documents[MEMO_DOC] = memo_doc(addressee=person(9, "Дарья Директорова"))
    eds.routes[MEMO_ROUTE] = memo_route(
        steps=[
            step(1, "Директор", "current", assignee={"crm_user_id": 9, "permission": None}),
            step(2, "Бухгалтер", "pending"),
        ]
    )
    _not_your_step(eds, MEMO_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert response.status_code == 403
    assert response.json()["who_can"] == [{"name": "Дарья Директорова"}]
    assert not crm.called


_MEMO_PERM, _PAY_PERM = "memos.approve", "payments.confirm"


def _memo_steps_by_permission() -> list[dict[str, Any]]:
    """Форма EDS: служебка без адресата — шаг 1 по праву `memos.approve`, шаг 2 — оплата."""
    return [
        step(
            1, "Директор", "current", assignee={"crm_user_id": None, "permission": "memos.approve"}
        ),
        step(
            2,
            "Бухгалтер",
            "pending",
            assignee={"crm_user_id": None, "permission": "payments.confirm"},
        ),
    ]


async def _decide_memo(web: Web) -> Any:
    return await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )


async def test_memo_not_your_step_by_permission_says_so_when_crm_will_not_name_holders(
    web: Web, eds: ApprovalsFake, be: Backends
) -> None:
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(return_value=httpx.Response(403))
    eds.routes[MEMO_ROUTE] = memo_route(steps=_memo_steps_by_permission())
    _not_your_step(eds, MEMO_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await _decide_memo(web)

    assert "who_can" not in response.json()
    assert response.json()["message"] == "Шаг назначен другому сотруднику."


async def test_memo_not_your_step_by_permission_names_holders_of_the_section(
    web: Web, eds: ApprovalsFake, be: Backends
) -> None:
    asked: list[str] = []

    def crm_holders(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["section"])
        return httpx.Response(
            200, json=[{"id": 9, "full_name": "Дарья Директорова", "position": "Директор"}]
        )

    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(side_effect=crm_holders)
    eds.routes[MEMO_ROUTE] = memo_route(steps=_memo_steps_by_permission())
    _not_your_step(eds, MEMO_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await _decide_memo(web)

    assert response.json()["who_can"] == [{"name": "Дарья Директорова", "position": "Директор"}]
    assert asked == ["eds.memo.approve"]


async def test_memo_extra_approver_step_does_not_name_the_addressee(
    web: Web, eds: ApprovalsFake, be: Backends
) -> None:
    """Шаг дополнительного согласующего: его `crm_user_id` ≠ адресата — адресата не называем."""
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(return_value=httpx.Response(403))
    eds.documents[MEMO_DOC] = memo_doc(addressee=person(9, "Дарья Директорова"))
    eds.routes[MEMO_ROUTE] = memo_route(
        steps=[
            step(1, "Согласующий", "current", assignee={"crm_user_id": 12, "permission": None}),
            step(
                2,
                "Бухгалтер",
                "pending",
                assignee={"crm_user_id": None, "permission": "payments.confirm"},
            ),
        ]
    )
    _not_your_step(eds, MEMO_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await _decide_memo(web)

    assert response.status_code == 403
    assert "who_can" not in response.json()
    assert response.json()["message"] == "Шаг назначен другому сотруднику."


async def test_quote_not_your_step_says_so_when_crm_will_not_name_holders(
    web: Web, eds: ApprovalsFake, be: Backends
) -> None:
    """Раздел шага у спрашивающего есть: CRM 403, имён нет — «шаг назначен другому сотруднику»."""
    be.router.get(f"{CRM_URL}/api/v1/team/holders").mock(return_value=httpx.Response(403))
    _not_your_step(eds, QUOTE_ROUTE)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == 403
    assert "who_can" not in response.json()
    assert response.json()["message"] == "Шаг назначен другому сотруднику."


async def test_quote_routes_need_a_session(web: Web, eds: ApprovalsFake) -> None:
    for url in (f"{BASE}/quotes", QUOTE, f"{BASE}/memo-approvals", MEMO):
        assert (await web.client.get(url)).status_code == 401, url
    assert eds.calls == []


# --- КП: карточка --------------------------------------------------------------------------------


async def test_quote_card_collects_route_erp_lines_and_the_internal_block(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    await _director(web)

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    card = response.json()
    assert card["number"] == QUOTE_NUMBER
    assert card["version"] == 2
    assert card["stage"] == "QUOTE"
    assert card["can_decide"] is True
    assert card["allowed_decisions"] == ["approve", "return", "reject"]
    assert card["client_name"] == "ООО «Демо-Трейд»"
    assert card["request"] == {
        "number": "ЗВ-2026-104",
        "title": "Приводы задвижек",
        "path": "/erp/requests?request=%D0%97%D0%92-2026-104&panel=open&tab=task",
    }
    assert card["letter"] == {"number": "ВХ-104/26", "path": "/eds/inbox/%D0%92%D0%A5-104%2F26"}
    assert card["calculated_by"] == [
        {"name": "Снабженец Демо", "zone": "goods"},
        {"name": "Инженер Демо", "zone": "services"},
    ]
    # секции и опциональные строки: секция не строка КП; опциональная помечена
    assert [(ln["position"], ln["name"]) for ln in card["lines"]] == [
        (1, "Привод задвижки ПЗ-6"),
        (2, "Шефмонтаж"),
    ]
    assert card["lines"][0] == {
        "position": 1,
        "name": "Привод задвижки ПЗ-6",
        "item": {
            "id": "31",
            "name": "СП-6",
            "sku": "RT-00031",
            "kind": "goods",
            "thumbnail": "/api/v1/erp/catalog/items/31/thumbnail?v=5",
        },
        "quantity": 12,
        "unit": "шт",
        "unit_price": "8500000.00",
        "amount": "102000000.00",
        "lead_time_days": 45,
        "optional": False,
        "asked_name": None,
        "mismatch": [],
    }
    assert card["lines"][1]["optional"] is True
    assert card["totals"] == {
        "currency": "UZS",
        "subtotal": "111607142.86",
        "vat_rate": "12",
        "vat_amount": "13392857.14",
        "total": "125000000.00",
    }
    assert card["internal"] == {
        "cost": "103000000.00",
        "margin_amount": "22000000.00",
        "margin_pct": "17.6",
        "margin_basis": "deal",
        "min_margin_pct": "15",
        "payment_terms": "100% предоплата",
        "valid_until": "2026-11-27",
        "supplier_price_until": "2026-12-15",
    }
    assert [c["code"] for c in card["checklist"]] == [
        "visa_goods",
        "visa_services",
        "margin",
        "due",
    ]
    assert card["checklist"][0]["by_name"] == "Снабженец Демо"
    assert card["checklist"][2]["value"] == "17.6 % ≥ 15 %"
    assert card["checklist"][3]["blocking"] is False
    assert card["channels"] == {
        "contact_name": "Алия Демо",
        "company_id": 7,
        "contact_id": 31,
        "contact_archived": False,
        "from_name": None,
        "signature_executor_id": None,
        "language": None,
        "contact_email": None,
        "reply_to": [],
        "reply_to_company_mailbox": False,
        "telegram": True,
        "cabinet": True,
        "email": True,
        "reasons": {"telegram": None, "cabinet": None, "email": None},
    }
    assert card["delivery"] is None  # КП ещё на одобрении
    assert card["steps"][0]["label"] == "Директор"
    # комментарий клиента из кабинета (B-CABFIX-1); запись с битой датой пропущена
    assert card["client_comments"] == [
        {
            "author": "client",
            "author_name": "Алия Демо",
            "text": "Можно срок 30 дней?",
            "created_at": "2026-10-20T10:00:00+05:00",
        }
    ]
    assert card["sources"] == {"crm": "ok", "erp": "ok"}
    # адреса и идентификаторы контакта наружу не уходят
    assert "aliya@example.org" not in response.text
    assert "9001" not in response.text
    # D17G-2: контакт — не по `deal.client` (это пользователь ERP), а из проверки каналов КП в ERP
    assert eds.erp_paths == ["/api/v1/crm/quotes/1203/"]


@pytest.mark.parametrize(
    "ref", [QUOTE_NUMBER, quote(QUOTE_NUMBER, safe="")], ids=["slash", "encoded"]
)
async def test_quote_card_by_number_picks_the_open_version(
    web: Web, eds: ApprovalsFake, check: ContractChecker, ref: str
) -> None:
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes/{ref}")

    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["id"] == QUOTE_ROUTE
    [reg] = eds.made("GET", "registry")
    assert reg.url.params["number"] == QUOTE_NUMBER
    assert reg.url.params["kind"] == "quote"


async def test_quote_card_by_number_falls_back_to_the_latest_version(
    web: Web, eds: ApprovalsFake
) -> None:
    eds.registry[1]["status"] = "approved"
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes/{quote(QUOTE_NUMBER, safe='')}")

    assert response.status_code == 200
    assert response.json()["id"] == QUOTE_ROUTE


@pytest.mark.parametrize("ref", ["КП-2026/999", "ВХ-104/26", "garbage"])
async def test_unknown_quote_number_is_404(web: Web, eds: ApprovalsFake, ref: str) -> None:
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes/{quote(ref, safe='')}")

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


async def test_a_memo_route_is_not_a_quote(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes/{MEMO_ROUTE}")

    assert response.status_code == 404


async def test_quote_card_shows_client_wording_and_number_mismatch(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """СОПОСТ-1: строка на другой ток — согласующий видит слова клиента и расхождение."""
    base = erp_quote()
    first = next(i for i in base["items"] if i.get("display_type") == "ITEM")
    first.update(
        {
            "imported_raw_name": "Контактор 400 А",
            "name_canonical": "Контактор 32 А",
            "match_mismatch": [{"unit": "А", "asked": "400", "card": "32"}],
        }
    )
    eds.erp_quote = base
    await _director(web)

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    line = response.json()["lines"][0]
    assert line["name"] == "Контактор 32 А"
    assert line["asked_name"] == "Контактор 400 А"
    assert line["mismatch"] == [{"unit": "А", "asked": "400", "card": "32"}]


async def test_manager_card_has_no_internal_block_and_no_margin_value(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """Менеджер видит КП и чек-лист, но не себестоимость и маржу; кнопок решения нет."""
    eds.routes[QUOTE_ROUTE] = quote_route(quote=None, can_decide=False, allowed_decisions=[])
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    card = response.json()
    assert "internal" not in card
    assert "value" not in card["checklist"][2]
    assert card["can_decide"] is False
    assert card["allowed_decisions"] == []
    assert card["lines"] is not None
    assert "103000000" not in response.text


async def test_cost_and_margin_are_cut_without_the_cost_margin_group(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """Негативный тест: EDS отдал экономику, а у роли нет `cost_margin` — в ответе её нет."""
    role = custom(92, "Директор без маржи", {"eds.drafts": "full"})
    assert (await web.login([role])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    card = response.json()
    assert "internal" not in card
    assert all("value" not in c for c in card["checklist"] if c["code"] == "margin")
    for secret in ("103000000", "22000000", "17.6", "min_margin"):
        assert secret not in response.text, secret
    # состав и итоги без экономики остаются
    assert card["totals"]["total"] == "125000000.00"
    assert "landed_cost" not in response.text
    # а с группой — есть
    with_group = custom(93, "Директор с маржой", {"eds.drafts": "full"}, fields=("cost_margin",))
    assert (await web.login([with_group])).status_code == 200
    assert (await web.client.get(QUOTE)).json()["internal"]["cost"] == "103000000.00"


async def test_card_without_erp_is_partial(web: Web, eds: ApprovalsFake) -> None:
    eds.erp_quote = httpx.ConnectError("down")
    eds.deal = httpx.ConnectError("down")
    await _director(web)

    response = await web.client.get(QUOTE)

    assert response.status_code == 200
    card = response.json()
    assert card["lines"] is None
    assert card["totals"] is None
    assert card["channels"] is None
    assert card["request"]["title"] is None
    assert card["client_name"] == "ООО «Демо-Трейд»"  # из снимка
    assert card["sources"]["erp"] == "unavailable"
    assert card["internal"]["margin_pct"] == "17.6"
    assert card["internal"]["margin_basis"] == "deal"
    assert card["allowed_decisions"] == ["approve", "return", "reject"]


async def test_card_when_erp_refuses_the_quote(web: Web, eds: ApprovalsFake) -> None:
    eds.erp_quote = 403
    await _director(web)

    response = await web.client.get(QUOTE)

    assert response.status_code == 200
    assert response.json()["lines"] is None
    assert response.json()["sources"]["erp"] == "ok"


async def test_unavailable_channels_come_with_reasons_from_erp_and_crm(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """D17G-2: клиент без e-mail и без кабинета — оба канала выключены с причиной ERP; Telegram
    есть."""
    eds.erp_quote = erp_quote(
        channel_availability=availability(
            cabinet="CABINET_NOT_INVITED", email="CONTACT_EMAIL_REQUIRED"
        )
    )
    await _director(web)

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["channels"] == {
        "contact_name": "Алия Демо",
        "company_id": 7,
        "contact_id": 31,
        "contact_archived": False,
        "from_name": None,
        "signature_executor_id": None,
        "language": None,
        "contact_email": None,
        "reply_to": [],
        "reply_to_company_mailbox": False,
        "telegram": True,
        "cabinet": False,
        "email": False,
        "reasons": {"telegram": None, "cabinet": "no_cabinet", "email": "no_email"},
    }


async def test_deleted_deal_contact_is_passed_to_the_window(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """ERP: контакт заявки удалён (`contact_archived`) — окно получает признак: получателя нет."""
    found = availability()
    found.update(contact_name=None, contact_id=None, contact_archived=True)
    eds.erp_quote = erp_quote(channel_availability=found)
    await _director(web)

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    channels = response.json()["channels"]
    assert channels["contact_name"] is None
    assert channels["contact_archived"] is True


async def test_email_is_off_while_mail_is_not_configured(web: Web, eds: ApprovalsFake) -> None:
    """E-mail у контакта есть, но почта в CRM не настроена — канал выключен с этой причиной."""
    eds.smtp_ready = {"configured": False}
    await _director(web)

    channels = (await web.client.get(QUOTE)).json()["channels"]

    assert channels["email"] is False
    assert channels["reasons"]["email"] == "mail_not_configured"


async def test_unknown_mail_state_does_not_switch_email_off(web: Web, eds: ApprovalsFake) -> None:
    eds.smtp_ready = 403
    await _director(web)

    channels = (await web.client.get(QUOTE)).json()["channels"]

    assert channels["email"] is True
    assert channels["reasons"]["email"] is None


def _approved(eds: ApprovalsFake, status_code: str, report: dict[str, Any], **over: Any) -> None:
    eds.routes[QUOTE_ROUTE] = quote_route(
        status="approved", can_decide=False, allowed_decisions=[], outgoing_number="ИСХ-001/26"
    )
    eds.erp_quote = erp_quote(status_code=status_code, send_report=report, **over)


async def test_delivery_report_after_approval_says_what_went_where(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """Отчёт по каналам из `send_report` ERP: Telegram ушёл, почта не ушла (почта не настроена),
    кабинет — опубликовано; менеджер может отправить почту повторно, когда канал снова доступен."""
    _approved(
        eds,
        "SENT",
        {
            "requested": ["telegram", "cabinet", "email"],
            "sent_via": ["telegram", "cabinet"],
            "skipped": [
                {
                    "channel": "email",
                    "reason": "EMAIL_DELIVERY_FAILED",
                    "detail": "smtp_not_configured",
                }
            ],
            "error": None,
        },
    )
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["delivery"] == {
        "state": "sent",
        "lines": [
            {"channel": "telegram", "status": "sent", "reason": None, "can_send": False},
            {"channel": "cabinet", "status": "published", "reason": None, "can_send": False},
            {
                "channel": "email",
                "status": "failed",
                "reason": "mail_not_configured",
                "can_send": True,
            },
        ],
        "error": None,
        "can_hand_over": False,
        "handed_over": None,
        "send_who_can": [],
    }


@pytest.mark.parametrize(
    ("link_state", "offered"),
    [("revoked", True), ("expired", True), ("active", False), ("superseded", False)],
)
async def test_a_dead_client_link_offers_the_send_again(
    web: Web, eds: ApprovalsFake, link_state: str, offered: bool
) -> None:
    """WAY-OUT-3: the letter was sent, the link is dead — the same channel is offered again to the
    one who may send, and to nobody else."""
    report = {"requested": ["email"], "sent_via": ["email"], "email_sent_at": "2026-12-01T10:00"}
    _approved(eds, "SENT", report, client_link={"state": link_state})
    assert (await web.login(["MANAGER"])).status_code == 200

    lines = (await web.client.get(QUOTE)).json()["delivery"]["lines"]

    email = next(line for line in lines if line["channel"] == "email")
    assert (email["status"], email["can_send"]) == ("sent", offered)
    eds.erp_quote = {**eds.erp_quote, "can_send": False}  # type: ignore[dict-item]
    assert not any(
        ln["can_send"] for ln in (await web.client.get(QUOTE)).json()["delivery"]["lines"]
    )


async def test_a_dead_link_is_not_sent_again_through_telegram(web: Web, eds: ApprovalsFake) -> None:
    """WAY-OUT-3: a dead link is replaced by mail only — no send through Telegram."""
    report = {"requested": ["telegram"], "sent_via": ["telegram"]}
    _approved(eds, "SENT", report, client_link={"state": "revoked"})
    assert (await web.login(["MANAGER"])).status_code == 200

    lines = (await web.client.get(QUOTE)).json()["delivery"]["lines"]

    telegram = next(line for line in lines if line["channel"] == "telegram")
    assert (telegram["status"], telegram["can_send"]) == ("sent", False)


async def test_ready_quote_without_channels_can_be_sent_by_the_manager_only(
    web: Web, eds: ApprovalsFake
) -> None:
    """Директор одобрил без каналов: КП «Готово к отправке», каналы «не выбраны»; отправить может
    тот, у кого раздел «Клиенты» полный и ERP разрешила (`can_send`), кабинет не отправляется."""
    _approved(
        eds, "READY_TO_SEND", {}, channel_availability=availability(email="CONTACT_EMAIL_REQUIRED")
    )
    assert (await web.login(["MANAGER"])).status_code == 200

    lines = (await web.client.get(QUOTE)).json()["delivery"]["lines"]

    assert [(ln["status"], ln["can_send"]) for ln in lines] == [
        ("not_selected", True),
        ("not_selected", False),
        ("skipped", False),  # нет e-mail: причина настоящая, а не «не выбрано»
    ]
    assert lines[2]["reason"] == "no_email"
    eds.erp_quote = {**eds.erp_quote, "can_send": False}  # type: ignore[dict-item]
    assert not any(
        ln["can_send"] for ln in (await web.client.get(QUOTE)).json()["delivery"]["lines"]
    )


_SENT_ONLY_CABINET = {
    "requested": ["telegram", "cabinet"],
    "sent_via": ["telegram", "cabinet"],
    "skipped": [],
    "error": None,
}


async def test_cabinet_line_follows_live_availability_not_sent_via(
    web: Web, eds: ApprovalsFake
) -> None:
    """ERP listed the cabinet in `sent_via`, but the client cannot sign in (no invitation
    delivered): the line is «skipped» with the reason, not «published»."""
    _approved(
        eds,
        "SENT",
        _SENT_ONLY_CABINET,
        channel_availability=availability(cabinet="CABINET_NOT_INVITED"),
    )
    await _director(web)

    cabinet = (await web.client.get(QUOTE)).json()["delivery"]["lines"][1]

    assert (cabinet["status"], cabinet["reason"]) == ("skipped", "no_cabinet")


async def test_cabinet_line_is_unknown_when_availability_is_unknown(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "SENT", _SENT_ONLY_CABINET, channel_availability=None)
    await _director(web)

    cabinet = (await web.client.get(QUOTE)).json()["delivery"]["lines"][1]

    assert (cabinet["status"], cabinet["reason"]) == ("unknown", None)


async def test_unrequested_unavailable_channel_is_skipped_with_its_reason(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(
        eds,
        "SENT",
        {"requested": ["telegram"], "sent_via": ["telegram"], "skipped": [], "error": None},
        channel_availability=availability(email="CONTACT_EMAIL_REQUIRED"),
    )
    await _director(web)

    email = (await web.client.get(QUOTE)).json()["delivery"]["lines"][2]

    assert (email["status"], email["reason"]) == ("skipped", "no_email")


async def test_gate_error_marks_the_requested_channels_failed(web: Web, eds: ApprovalsFake) -> None:
    _approved(
        eds,
        "READY_TO_SEND",
        {"requested": ["telegram"], "sent_via": [], "skipped": [], "error": "QUOTE_BELOW_COST"},
    )
    await _director(web)

    delivery = (await web.client.get(QUOTE)).json()["delivery"]

    assert delivery["error"] == "below_cost"
    assert delivery["lines"][0] == {
        "channel": "telegram",
        "status": "failed",
        "reason": "below_cost",
        "can_send": True,
    }


async def test_send_by_channel_calls_erp_deliver_and_returns_the_card(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(
        eds,
        "SENT",
        {
            "requested": ["telegram", "email"],
            "sent_via": ["telegram"],
            "skipped": [{"channel": "email", "reason": "CONTACT_EMAIL_REQUIRED"}],
            "error": None,
        },
    )
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/send", json={"channel": "email"})

    check(response, "/eds/quotes/{id}/send", "post")
    assert response.status_code == 200, response.text
    assert eds.delivered == [{"channel": "email", "document_ids": []}]
    email = response.json()["delivery"]["lines"][2]
    assert email["channel"] == "email"
    assert email["status"] == "pending"


@pytest.mark.parametrize(
    ("code", "reason"),
    [("CONTACT_EMAIL_REQUIRED", "no_email"), ("INVALID_STATUS", "invalid_status")],
)
async def test_send_refused_by_erp_is_a_conflict_with_a_reason(
    web: Web, eds: ApprovalsFake, check: ContractChecker, code: str, reason: str
) -> None:
    _approved(eds, "SENT", {})
    eds.deliver_error = (400, code)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/send", json={"channel": "email"})

    check(response, "/eds/quotes/{id}/send", "post")
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == reason


async def test_send_needs_the_clients_section_and_rejects_the_cabinet(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "SENT", {})
    reader = custom(94, "Только КП", {"eds.drafts": "read"})
    assert (await web.login([reader])).status_code == 200
    denied = await web.send("POST", f"{QUOTE}/send", json={"channel": "telegram"})
    assert denied.status_code == 403
    assert (await web.login(["MANAGER"])).status_code == 200
    cabinet = await web.send("POST", f"{QUOTE}/send", json={"channel": "cabinet"})
    assert cabinet.status_code == 422
    assert eds.delivered == []


# --- КП: ссылка клиента в Кабинете и «Отозвать ссылку» (ДК-1) ---------------------------------

CLIENT_LINK = {
    "state": "active",
    "recipient_hint": "a***@vostok.uz",
    "expires_at": "2026-12-27T23:59:59.999999+05:00",
    "first_opened_at": "2026-11-20T10:00:00+05:00",
    "last_opened_at": "2026-11-21T09:00:00+05:00",
}


async def test_sent_quote_card_shows_the_client_link_and_who_may_revoke_it(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(eds, "SENT", {}, client_link=CLIENT_LINK)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["client_link"] == {
        **CLIENT_LINK,
        "can_revoke": True,
        "new_link_possible": True,
    }


async def test_reader_without_the_clients_section_cannot_revoke_in_the_card(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "SENT", {}, client_link=CLIENT_LINK)
    reader = custom(95, "Только КП", {"eds.drafts": "read"})
    assert (await web.login([reader])).status_code == 200

    assert (await web.client.get(QUOTE)).json()["client_link"]["can_revoke"] is False


async def test_revoked_link_is_not_offered_for_revoking_again(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {}, client_link={**CLIENT_LINK, "state": "revoked"})
    assert (await web.login(["MANAGER"])).status_code == 200

    link = (await web.client.get(QUOTE)).json()["client_link"]

    assert (link["state"], link["can_revoke"]) == ("revoked", False)
    # the quote still waits for the answer: a new send gives a new link
    assert link["new_link_possible"] is True


async def test_an_answered_quote_takes_no_new_link(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "APPROVED", {}, client_link=CLIENT_LINK)
    assert (await web.login(["MANAGER"])).status_code == 200

    assert (await web.client.get(QUOTE)).json()["client_link"]["new_link_possible"] is False


async def test_a_quote_not_sent_yet_has_no_client_link(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "READY_TO_SEND", {})
    assert (await web.login(["MANAGER"])).status_code == 200

    assert (await web.client.get(QUOTE)).json()["client_link"] is None


async def test_revoke_link_calls_erp_and_returns_the_refreshed_card(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(eds, "SENT", {}, client_link=CLIENT_LINK)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/revoke-link")

    check(response, "/eds/quotes/{id}/revoke-link", "post")
    assert response.status_code == 200, response.text
    assert eds.revoked == ["/api/v1/crm/quotes/1203/revoke-public-link/"]
    assert response.json()["client_link"]["state"] == "revoked"
    assert response.json()["client_link"]["can_revoke"] is False


async def test_revoke_link_needs_the_clients_section(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {}, client_link=CLIENT_LINK)
    reader = custom(96, "Только КП", {"eds.drafts": "read"})
    assert (await web.login([reader])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/revoke-link")

    assert response.status_code == 403
    assert eds.revoked == []


async def test_revoke_link_refused_by_erp_is_forbidden(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {}, client_link=CLIENT_LINK)
    eds.revoke_error = (403, "ROLE_NOT_PERMITTED")
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send("POST", f"{QUOTE}/revoke-link")

    assert response.status_code == 403
    assert eds.revoked == []


# --- КП: решение клиента по его подтверждению (A1 волны 18a) --------------------------------------


def _decision_form(decision: str = "accept") -> dict[str, Any]:
    data = {
        "decision": decision,
        "channel": "email",
        "counterparty_person": "Каримов А., снабженец",
        "occurred_on": "2026-11-02",
        "comment": "Письмо клиента",
    }
    return {"data": data, "files": {"file": ("letter.pdf", b"%PDF-1.4 letter", "application/pdf")}}


async def _post_decision(web: Web, form: dict[str, Any]) -> httpx.Response:
    return await web.client.post(
        f"{QUOTE}/client-decision", headers={"X-CSRF-Token": web.csrf}, **form
    )


async def test_sent_quote_card_offers_to_record_the_client_decision(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(eds, "SENT", {}, can_record_client_decision=True, client_decision=None)
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(QUOTE)
    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["client_decision"] == {
        "state": "awaiting",
        "decided_at": None,
        "reason": None,
        "recorded_by_staff": None,
        "can_record": True,
        "withdrawn_by": None,
        "can_withdraw": False,
        "erp_quote_id": 1203,
    }


async def test_sent_quote_offers_to_withdraw_and_revise_only_with_the_calc_right(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """QUOTE-WITHDRAW-REVISE: «Отозвать и исправить» — ERP `can_withdraw` и «Расчёт» полный."""
    _approved(eds, "SENT", {}, can_withdraw=True, client_decision=None)
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    response = await web.client.get(QUOTE)
    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["client_decision"]["can_withdraw"] is True
    assert response.json()["client_decision"]["erp_quote_id"] == 1203


async def test_approved_unsent_quote_offers_to_revise_only_with_the_calc_right(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """REVISE-BEFORE-SEND: «Исправить» — ERP `can_revise_before_send` и «Расчёт» полный."""
    _approved(eds, "READY_TO_SEND", {}, can_revise_before_send=True, client_decision=None)
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    body = (await web.client.get(QUOTE)).json()
    assert body["can_revise_before_send"] is True
    assert body["erp_quote_id"] == 1203
    response = await web.client.get(QUOTE)
    check(response, "/eds/quotes/{ref}", "get")


async def test_version_replaced_before_sending_reads_superseded_not_closed_with_the_request(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """REVISE-BEFORE-SEND: у заменённой до отправки версии слово «Заменена версией N»."""
    _approved(eds, "CLOSED", {}, can_revise_before_send=False, superseded_by_version=2)
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    response = await web.client.get(QUOTE)
    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["superseded_by"] == 2
    assert response.json()["quote_state"] is None, "у заменённой версии нет состояния"
    # версии 2 нет в EDS: из истории ведём в расчёт заявки, а не в «КП на одобрение»
    assert response.json()["superseded_in_calc"] is True


async def test_closed_with_the_request_stays_closed_without_a_later_version(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "CLOSED", {}, can_revise_before_send=False, superseded_by_version=None)
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    body = (await web.client.get(QUOTE)).json()
    assert body["superseded_by"] is None
    assert body["quote_state"] == "closed"


async def test_revise_is_hidden_when_the_erp_says_no(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "READY_TO_SEND", {}, can_revise_before_send=False)
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    assert (await web.client.get(QUOTE)).json()["can_revise_before_send"] is False


async def test_withdraw_is_hidden_when_the_erp_says_no(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {}, can_withdraw=False)
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    assert (await web.client.get(QUOTE)).json()["client_decision"]["can_withdraw"] is False


async def test_withdrawn_quote_is_ours_with_reason_author_and_time_not_a_client_rejection(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(
        eds,
        "WITHDRAWN",
        {},
        can_withdraw=False,
        withdrawn={
            "reason": "Ошибка в цене",
            "by_name": "Менеджер",
            "at": "2026-12-14T09:30:00+05:00",
        },
    )
    assert (await web.login(["MANAGER_ALL"])).status_code == 200
    card = await web.client.get(QUOTE)
    check(card, "/eds/quotes/{ref}", "get")
    body = card.json()
    assert body["quote_state"] == "withdrawn"
    decision = body["client_decision"]
    assert decision["state"] == "withdrawn"
    assert decision["reason"] == "Ошибка в цене"
    assert decision["withdrawn_by"] == "Менеджер"
    assert decision["decided_at"].startswith("2026-12-14")
    assert decision["can_record"] is False
    assert decision["can_withdraw"] is False


@pytest.mark.parametrize(
    ("erp_status", "word"),
    [
        ("READY_TO_SEND", None),
        ("SENT", "sent"),
        ("APPROVED", "accepted"),
        ("REJECTED", "declined"),
        ("EXPIRED", "expired"),
        ("CLOSED", "closed"),
        ("WITHDRAWN", "withdrawn"),
    ],
)
async def test_approved_quote_has_one_state_word_on_card_and_in_the_list(
    web: Web, eds: ApprovalsFake, check: ContractChecker, erp_status: str, word: str | None
) -> None:
    """КП-СТАТУС: маршрут «одобрено» не остаётся словом «Одобрено» после отправки и ответа клиента —
    карточка и список называют состояние КП ERP одним словом."""
    _approved(eds, erp_status, {})
    assert (await web.login(["MANAGER"])).status_code == 200
    card = await web.client.get(QUOTE)
    check(card, "/eds/quotes/{ref}", "get")
    assert card.json()["status"] == "approved"
    assert card.json()["quote_state"] == word
    listing = await web.client.get(
        f"{BASE}/quotes", params=[("scope", "all"), ("status", "approved")]
    )
    check(listing, "/eds/quotes", "get")
    [row] = listing.json()["items"]
    assert row["quote_state"] == word


@pytest.mark.parametrize("route_status", ["draft", "open", "returned", "rejected", "cancelled"])
def test_quote_state_word_only_for_an_approved_route(route_status: str) -> None:
    """КП-СТАТУС: слово состояния КП даёт ERP только одобренному маршруту; черновик, согласование и
    возврат остаются словом статуса маршрута, даже если ERP уже отдаёт «Отправлено»."""
    from app.eds_approvals import quote_lifecycle

    assert quote_lifecycle(route_status, {"status_code": "SENT"}) is None
    assert quote_lifecycle("approved", {"status_code": "SENT"}) == "sent"
    assert quote_lifecycle("approved", None) is None


async def test_replaced_version_does_not_borrow_the_state_of_the_new_one(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """КП-СТАТУС: v2 принята клиентом, а одобренный маршрут v1 того же КП остаётся одобренным в EDS.
    Строка v1 в списке не берёт слово «Принято» у v2: у неё слова состояния нет (шапка говорит
    «Заменена версией 2»)."""
    _approved(eds, "APPROVED", {}, version=2)
    eds.routes[QUOTE_ROUTE]["object"]["quote_version"] = 1
    eds.routes[QUOTE_ROUTE]["object"]["superseded_by_version"] = 2
    assert (await web.login(["MANAGER"])).status_code == 200
    card = await web.client.get(QUOTE)
    assert card.json()["quote_state"] is None
    assert card.json()["superseded_by"] == 2
    # версия 2 уже есть в EDS: ведём на её карточку
    assert card.json()["superseded_in_calc"] is False
    listing = await web.client.get(
        f"{BASE}/quotes", params=[("scope", "all"), ("status", "approved")]
    )
    check(listing, "/eds/quotes", "get")
    [row] = listing.json()["items"]
    assert row["quote_state"] is None


async def test_registry_row_of_a_sent_quote_carries_the_same_word(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """КП-СТАТУС: реестр «Исходящие» не называет отправленное КП «Одобрено»."""
    _approved(eds, "SENT", {})
    eds.answer(
        "GET",
        "registry",
        httpx.Response(
            200,
            json={
                "items": [
                    {
                        "kind": "quote",
                        "id": QUOTE_ROUTE,
                        "number": QUOTE_NUMBER,
                        "title": "КП",
                        "status": "approved",
                        "registered_at": "2026-10-28T08:56:00Z",
                        "responsible": None,
                        "links": {},
                        "amount": None,
                    },
                    {
                        "kind": "memo",
                        "id": MEMO_DOC,
                        "number": MEMO_NUMBER,
                        "title": "Записка",
                        "status": "approved",
                        "registered_at": "2026-10-27T10:00:00Z",
                        "responsible": None,
                        "links": {},
                        "amount": None,
                    },
                ],
                "next_cursor": None,
            },
        ),
    )
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{BASE}/documents", params=[("scope", "all")])
    check(response, "/eds/documents", "get")
    quote, memo = response.json()["items"]
    assert quote["quote_state"] == "sent"
    assert memo["quote_state"] is None


async def test_replaced_before_sending_reads_superseded_in_the_list_and_the_registry(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """REVISE-BEFORE-SEND, раунд 2: ERP отдаёт `superseded_by_version` — список КП и реестр говорят
    «Заменена версией N», а не «Закрыто с заявкой»."""
    _approved(eds, "CLOSED", {}, superseded_by_version=2)
    eds.answer(
        "GET",
        "registry",
        httpx.Response(
            200,
            json={
                "items": [
                    {
                        "kind": "quote",
                        "id": QUOTE_ROUTE,
                        "number": QUOTE_NUMBER,
                        "title": "КП",
                        "status": "approved",
                        "registered_at": "2026-10-28T08:56:00Z",
                        "responsible": None,
                        "links": {},
                        "amount": None,
                    }
                ],
                "next_cursor": None,
            },
        ),
    )
    assert (await web.login(["MANAGER"])).status_code == 200
    listing = await web.client.get(
        f"{BASE}/quotes", params=[("scope", "all"), ("status", "approved")]
    )
    check(listing, "/eds/quotes", "get")
    [row] = listing.json()["items"]
    assert row["superseded_by"] == 2
    assert row["quote_state"] is None
    registry = await web.client.get(f"{BASE}/documents", params=[("scope", "all")])
    check(registry, "/eds/documents", "get")
    [reg_row] = registry.json()["items"]
    assert reg_row["superseded_by"] == 2
    assert reg_row["quote_state"] is None


async def test_open_quote_has_no_state_word_beyond_the_route(web: Web, eds: ApprovalsFake) -> None:
    """Пока КП на одобрении, слово даёт маршрут: состояние ERP не подмешивается."""
    eds.routes[QUOTE_ROUTE] = quote_route(status="open")
    eds.erp_quote = erp_quote(status_code="SENT", send_report={})
    assert (await web.login(["MANAGER"])).status_code == 200
    assert (await web.client.get(QUOTE)).json()["quote_state"] is None


async def test_record_decision_without_the_erp_right_is_hidden(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "SENT", {}, can_record_client_decision=False)
    assert (await web.login(["MANAGER"])).status_code == 200
    body = (await web.client.get(QUOTE)).json()
    assert body["client_decision"]["can_record"] is False


async def test_record_acceptance_goes_to_the_erp_as_is_and_returns_the_card(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(eds, "SENT", {}, can_record_client_decision=True)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await _post_decision(web, _decision_form())

    check(response, "/eds/quotes/{id}/client-decision", "post")
    assert response.status_code == 200, response.text
    [call] = eds.decisions
    assert call.url.path == "/api/v1/crm/quotes/1203/record-client-decision/"
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert b"%PDF-1.4 letter" in call.content
    decision = response.json()["client_decision"]
    assert decision["state"] == "accepted"
    assert decision["can_record"] is False
    assert decision["recorded_by_staff"] == {
        "staff_name": "Менеджер Демо",
        "channel": "email",
        "counterparty_person": "Каримов А., снабженец",
        "occurred_on": "2026-11-02",
        "comment": "Письмо клиента",
        "evidence_name": "letter.pdf",
        "evidence_url": f"/api/v1/eds/quotes/{QUOTE_ROUTE}/client-decision/evidence",
    }
    assert decision["decided_at"] is not None


async def test_rejected_by_staff_carries_the_reason(web: Web, eds: ApprovalsFake) -> None:
    _approved(
        eds,
        "REJECTED",
        {},
        client_reject_reason="Дорого",
        client_decision=staff_decision("reject"),
    )
    assert (await web.login(["MANAGER"])).status_code == 200
    decision = (await web.client.get(QUOTE)).json()["client_decision"]
    assert decision["state"] == "rejected"
    assert decision["reason"] == "Дорого"
    assert decision["recorded_by_staff"]["comment"] == "Дорого"


async def test_online_acceptance_has_no_staff_attribution(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "APPROVED", {}, approved_at="2026-11-02T09:00:00+05:00", client_decision=None)
    assert (await web.login(["MANAGER"])).status_code == 200
    decision = (await web.client.get(QUOTE)).json()["client_decision"]
    assert decision["state"] == "accepted"
    assert decision["recorded_by_staff"] is None
    assert decision["decided_at"] is not None


async def test_send_forwards_the_idempotency_key_to_erp(web: Web, eds: ApprovalsFake) -> None:
    """Ключ повтора из окна отправки уходит в ERP заголовком: повтор с ним не шлёт второе письмо."""
    _approved(eds, "SENT", {"requested": ["telegram"], "sent_via": ["telegram"], "skipped": []})
    assert (await web.login(["MANAGER"])).status_code == 200

    token = "send-attempt-0001"
    assert (
        await web.send("POST", f"{QUOTE}/send", json={"channel": "email", "idempotency_key": token})
    ).status_code == 200
    assert (await web.send("POST", f"{QUOTE}/send", json={"channel": "email"})).status_code == 200
    assert eds.deliver_keys == [token, None]


async def test_quote_pdf_file_is_named_by_the_quote_number(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {})
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{QUOTE}/pdf")
    assert response.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''%D0%9A%D0%9F-2026-115.pdf"
    )


@pytest.mark.parametrize(
    ("erp_code", "reason"),
    [
        ("QUOTE_BELOW_COST", "below_cost"),
        ("FX_RATE_MISSING", "fx_missing"),
        ("QUOTE_NOT_CLAIMED", "not_claimed"),
    ],
)
async def test_quote_pdf_erp_guard_409_says_why(
    web: Web, eds: ApprovalsFake, erp_code: str, reason: str
) -> None:
    _approved(eds, "READY_TO_SEND", {})
    eds.pdf_status = 409
    eds.pdf_detail = erp_code
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{QUOTE}/pdf")
    assert response.status_code == 409
    assert response.json()["code"] == "CONFLICT"
    assert response.json()["details"]["reason"] == reason


@pytest.mark.parametrize(
    ("status", "code", "http", "reason", "field"),
    [
        (400, "EVIDENCE_REQUIRED", 422, "evidence_required", "file"),
        (400, "EVIDENCE_INVALID", 422, "evidence_invalid", "file"),
        (400, "OCCURRED_ON_IN_FUTURE", 422, "occurred_on_in_future", "occurred_on"),
        (409, "QUOTE_NOT_SENT", 409, "quote_not_sent", None),
        (409, "QUOTE_EXPIRED", 409, "quote_expired", None),
        (403, "ROLE_NOT_PERMITTED", 403, "role_not_permitted", None),
    ],
)
async def test_record_decision_refusals_of_the_erp_are_translated(
    web: Web,
    eds: ApprovalsFake,
    check: ContractChecker,
    status: int,
    code: str,
    http: int,
    reason: str,
    field: str | None,
) -> None:
    _approved(eds, "SENT", {}, can_record_client_decision=True)
    eds.decision_error = (status, code)
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await _post_decision(web, _decision_form())
    check(response, "/eds/quotes/{id}/client-decision", "post")
    assert response.status_code == http
    assert response.json()["details"]["reason"] == reason
    if code == "QUOTE_EXPIRED":  # свой текст, не общее «Объект изменился»
        assert "истёк" in response.json()["message"]
    if field:
        assert response.json()["details"]["fields"] == [field]


async def test_record_decision_must_be_multipart(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {}, can_record_client_decision=True)
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.send("POST", f"{QUOTE}/client-decision", json={"decision": "accept"})
    assert response.status_code == 422
    assert eds.decisions == []


async def test_record_decision_needs_the_clients_section(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {}, can_record_client_decision=True)
    reader = custom(95, "Только КП", {"eds.drafts": "read"})
    assert (await web.login([reader])).status_code == 200
    response = await _post_decision(web, _decision_form())
    assert response.status_code == 403
    assert eds.decisions == []


async def test_evidence_file_is_streamed_as_an_attachment(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "APPROVED", {}, client_decision=staff_decision())
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{QUOTE}/client-decision/evidence")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.4 letter"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["content-type"].startswith("application/octet-stream")
    assert eds.erp_paths[-1] == "/api/v1/sourcing/attachments/77/download/", "id файла — из КП"


async def test_evidence_of_an_online_decision_is_not_found(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "APPROVED", {}, client_decision=None)
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{QUOTE}/client-decision/evidence")
    assert response.status_code == 404


async def test_quote_pdf_is_streamed_to_a_card_reader(web: Web, eds: ApprovalsFake) -> None:
    """Читающий карточку КП получает файл ERP потоком (`download-pdf` — клиентская проекция)."""
    _approved(eds, "SENT", {})
    reader = custom(96, "Только КП", {"eds.drafts": "read"})
    assert (await web.login([reader])).status_code == 200
    response = await web.client.get(f"{QUOTE}/pdf")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.4 quote"
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["content-disposition"].startswith("attachment;")
    assert eds.erp_paths[-1] == "/api/v1/crm/quotes/1203/download-pdf/", "КП — из маршрута"


async def test_quote_pdf_is_denied_to_one_who_cannot_read_the_card(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "SENT", {})
    outsider = custom(97, "Без КП", {"crm.clients": "read"})
    assert (await web.login([outsider])).status_code == 200
    assert (await web.client.get(QUOTE)).status_code == 403
    response = await web.client.get(f"{QUOTE}/pdf")
    assert response.status_code == 403
    assert not any(path.endswith("download-pdf/") for path in eds.erp_paths)


async def test_quote_pdf_still_generating_answers_202(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "READY_TO_SEND", {})
    eds.pdf_status = 202
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{QUOTE}/pdf")
    assert response.status_code == 202
    assert response.json() == {"detail": "GENERATING", "retry_after": 2}
    assert response.headers["retry-after"] == "2"


async def test_quote_pdf_of_a_foreign_number_is_not_found(web: Web, eds: ApprovalsFake) -> None:
    """Маршрут служебной записки — не КП: ERP не спрашиваем."""
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{BASE}/quotes/{MEMO_ROUTE}/pdf")
    assert response.status_code == 404
    assert not any(path.endswith("download-pdf/") for path in eds.erp_paths)


async def test_quote_pdf_erp_refusal_is_passed_on(web: Web, eds: ApprovalsFake) -> None:
    """КП вне видимости сотрудника для ERP (404) — файла нет."""
    _approved(eds, "SENT", {})
    eds.pdf_status = 404
    assert (await web.login(["MANAGER"])).status_code == 200
    assert (await web.client.get(f"{QUOTE}/pdf")).status_code == 404


async def test_quote_stage_follows_the_deal(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)
    for stage, expected in (
        ("CONTRACT_SIGNED", "CONTRACT"),
        ("CLOSED_LOST", "LOST"),
        ("SOURCING", "QUOTE"),
    ):
        eds.deal = {**eds.deal, "stage_code": stage}  # type: ignore[dict-item]
        assert (await web.client.get(QUOTE)).json()["stage"] == expected


async def test_red_blocking_rows_come_from_eds_and_the_due_row_only_warns(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """BFF не решает: чек-лист и `allowed_decisions` — как у EDS; «срок» только предупреждает."""
    eds.routes[QUOTE_ROUTE] = quote_route(
        checklist=_red("visa_services", "due"), allowed_decisions=["return", "reject"]
    )
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["allowed_decisions"] == ["return", "reject"]
    red = [(c["code"], c["blocking"]) for c in card["checklist"] if not c["ok"]]
    assert red == [("visa_services", True), ("due", False)]


async def test_card_shows_the_snapshot_total_and_no_mismatch_when_erp_agrees(
    web: Web, eds: ApprovalsFake
) -> None:
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["snapshot_total"] == {"amount": "125000000.00", "currency": "UZS"}
    assert card["totals_mismatch"] is False


async def test_card_flags_a_total_that_differs_from_the_snapshot(
    web: Web, eds: ApprovalsFake
) -> None:
    eds.erp_quote = erp_quote(total_incl_vat="126000000.00")
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["totals"]["total"] == "126000000.00"
    assert card["snapshot_total"]["amount"] == "125000000.00"
    assert card["totals_mismatch"] is True


async def test_another_erp_revision_hides_the_lines_of_a_closed_round(
    web: Web, eds: ApprovalsFake
) -> None:
    """У ERP уже версия 3, а круг — версии 2: строки ERP не показываем, остаётся снимок EDS."""
    eds.erp_quote = erp_quote(version=3)
    eds.routes[QUOTE_ROUTE] = quote_route(status="returned", can_decide=False, allowed_decisions=[])
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["lines"] is None
    assert card["totals"] is None
    assert card["totals_mismatch"] is False
    assert card["snapshot_total"]["amount"] == "125000000.00"
    assert card["sources"]["erp"] == "ok"


async def test_same_erp_revision_keeps_the_lines(web: Web, eds: ApprovalsFake) -> None:
    eds.erp_quote = erp_quote(version=2)
    await _director(web)

    assert (await web.client.get(QUOTE)).json()["lines"] is not None


async def test_manager_without_erp_access_gets_a_card_without_lines(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """ERP отказал роли в КП (403): карточка 200 без строк и итогов, снимка у менеджера нет."""
    eds.routes[QUOTE_ROUTE] = quote_route(quote=None, can_decide=False, allowed_decisions=[])
    eds.erp_quote = 403
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    card = response.json()
    assert card["lines"] is None
    assert card["totals"] is None
    assert card["snapshot_total"] is None
    assert card["totals_mismatch"] is False
    assert card["checklist"][0]["code"] == "visa_goods"


async def test_supplier_prices_from_erp_never_reach_the_card(web: Web, eds: ApprovalsFake) -> None:
    """Негативный тест: ERP отдал цену и оффер поставщика — в карточке их нет ни у одной роли."""
    items = erp_quote()["items"]
    items[1].update(
        offer=77,
        offer_supplier_name="ООО «Секретный Поставщик»",
        supplier_price="6500000.00",
        purchase_price="6400000.00",
        unit_cost="6300000.00",
        frozen_base_price="6200000.00",
    )
    eds.erp_quote = erp_quote(items=items, cost_price="1", gross_profit="2", landed_cost="3")
    cases: list[list[Role]] = [["DIRECTOR"], [custom(95, "Директор", {"eds.drafts": "full"})]]
    for roles in cases:
        assert (await web.login(roles)).status_code == 200

        response = await web.client.get(QUOTE)

        assert response.status_code == 200
        for secret in (
            "Секретный Поставщик",
            "6500000",
            "6400000",
            "6300000",
            "6200000",
            '"supplier_price"',
            "purchase_price",
            "unit_cost",
            '"offer"',
        ):
            assert secret not in response.text, secret


# --- КП: решения ---------------------------------------------------------------------------------


async def test_approve_sends_channels_and_returns_the_updated_card(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    await _director(web)

    response = await web.send(
        "POST",
        f"{QUOTE}/decision",
        json={"decision": "approve", "channels": ["telegram", "cabinet", "telegram"]},
    )

    check(response, "/eds/quotes/{id}/decision", "post")
    card = response.json()
    assert card["status"] == "approved"
    assert card["outgoing_number"] == "ИСХ-031/26"
    assert card["allowed_decisions"] == []
    [call] = eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision")
    assert json.loads(call.content) == {"decision": "approve", "channels": ["telegram", "cabinet"]}
    assert call.headers["authorization"] == "Bearer eds-access-1"


async def test_approve_without_channels_sends_none(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == 200
    [call] = eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision")
    assert json.loads(call.content) == {"decision": "approve"}


async def test_return_and_reject_need_a_comment_before_eds(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)
    for decision in ("return", "reject"):
        for body in ({"decision": decision}, {"decision": decision, "comment": "   "}):
            response = await web.send("POST", f"{QUOTE}/decision", json=body)
            assert response.status_code == 422, body
            assert response.json()["code"] == "VALIDATION_FAILED"
    assert eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision") == []

    ok = await web.send(
        "POST",
        f"{QUOTE}/decision",
        json={"decision": "return", "comment": "  Пересчитать доставку  "},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "returned"
    [call] = eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision")
    assert json.loads(call.content) == {"decision": "return", "comment": "Пересчитать доставку"}


async def test_channels_are_for_approve_only(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)

    response = await web.send(
        "POST",
        f"{QUOTE}/decision",
        json={"decision": "reject", "comment": "x", "channels": ["email"]},
    )

    assert response.status_code == 422
    assert eds.calls == []


async def test_approve_with_a_red_checklist_is_409_with_failed_codes(
    web: Web, eds: ApprovalsFake
) -> None:
    eds.routes[QUOTE_ROUTE] = quote_route(checklist=_red("visa_goods", "margin"))
    await _director(web)

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "CONFLICT"
    assert body["source"] == "eds"
    assert body["details"]["reason"] == "checklist_not_green"
    assert body["details"]["failed"] == ["visa_goods", "margin"]


async def test_late_quote_is_approved_with_a_mark(web: Web, eds: ApprovalsFake) -> None:
    """Красная строка «срок» не блокирует (C1-G-1); отметку «с опозданием» ставит EDS."""
    eds.routes[QUOTE_ROUTE] = quote_route(checklist=_red("due"))
    eds.answer(
        "POST",
        f"approvals/{QUOTE_ROUTE}/decision",
        httpx.Response(
            200,
            json=quote_route(
                status="approved",
                approved_late=True,
                outgoing_number="ИСХ-031/26",
                can_decide=False,
                allowed_decisions=[],
            ),
        ),
    )
    await _director(web)

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == 200
    assert response.json()["approved_late"] is True


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [(409, "route_closed", 409), (403, "not_your_step", 403), (404, None, 404)],
)
async def test_decision_errors_keep_the_eds_reason(
    web: Web, eds: ApprovalsFake, status: int, reason: str | None, expected: int
) -> None:
    details = {"reason": reason} if reason else {}
    eds.answer(
        "POST",
        f"approvals/{QUOTE_ROUTE}/decision",
        httpx.Response(
            status,
            json={
                "code": "X",
                "message": "Решено другим директором.",
                "source": "eds",
                "details": details,
            },
        ),
    )
    await _director(web)

    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert response.status_code == expected
    body = response.json()
    assert body["source"] == "eds"
    # «не ваш шаг» без названного исполнителя: текст «шаг назначен другому сотруднику» (WAY-1a)
    expected_message = (
        "Шаг назначен другому сотруднику."
        if reason == "not_your_step"
        else "Решено другим директором."
    )
    assert body["message"] == expected_message
    assert body["details"].get("reason") == reason


async def test_a_closed_route_cannot_be_decided_twice(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)
    assert (
        await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})
    ).status_code == 200

    again = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})

    assert again.status_code == 409
    assert again.json()["details"]["reason"] == "route_closed"


async def test_a_superseded_version_is_reachable_by_id(web: Web, eds: ApprovalsFake) -> None:
    eds.routes[QUOTE_ROUTE_OLD] = quote_route(
        id=QUOTE_ROUTE_OLD, status="returned", can_decide=False, allowed_decisions=[]
    )
    await _director(web)

    card = (await web.client.get(f"{BASE}/quotes/{QUOTE_ROUTE_OLD}")).json()

    assert card["status"] == "returned"
    assert card["allowed_decisions"] == []
    assert card["superseded_by"] is None


async def test_superseded_version_is_marked_in_the_card_and_the_list(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """D26G-2: версия 2 заменена версией 3 (EDS `superseded_by_version`) — «Заменена» в истории;
    у ERP версия 3, строки заменённой версии не показываются."""
    old_object = {**quote_route()["object"], "superseded_by_version": 3}
    eds.routes[QUOTE_ROUTE] = quote_route(
        object=old_object, status="returned", can_decide=False, allowed_decisions=[]
    )
    eds.erp_quote = erp_quote(version=3)
    await _director(web)

    response = await web.client.get(QUOTE)
    check(response, "/eds/quotes/{ref}", "get")
    card = response.json()
    assert card["superseded_by"] == 3
    assert card["version"] == 2
    assert card["lines"] is None


async def test_current_version_after_rework_shows_erp_lines_and_can_be_approved(
    web: Web, eds: ApprovalsFake
) -> None:
    """D26G-2: КП после доработки — версия 3 и в ERP, и в EDS: состав из ERP, «Одобрить»."""
    current = {**quote_route()["object"], "quote_version": 3}
    eds.routes[QUOTE_ROUTE] = quote_route(object=current, quote=snapshot(version=3), round=3)
    eds.erp_quote = erp_quote(version=3)
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["version"] == 3
    assert card["superseded_by"] is None
    assert card["lines"] is not None
    assert "approve" in card["allowed_decisions"]


# --- документы на согласовании -------------------------------------------------------------------


async def test_memo_list_maps_rows_from_the_approval_and_the_document(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    await _director(web)

    response = await web.client.get(f"{BASE}/memo-approvals")

    check(response, "/eds/memo-approvals", "get")
    assert response.json() == {
        "items": [
            {
                "id": MEMO_DOC,
                "approval_id": MEMO_ROUTE,
                "number": MEMO_NUMBER,
                "kind": "memo",
                "subject": "Оплата аренды склада за ноябрь",
                "author": {"crm_user_id": 2, "full_name": "Менеджер Демо"},
                "amount": {"amount": "8500000.00", "currency": "UZS"},
                "due_date": "2026-10-31",
                "status": "open",
                "step_label": "Директор",
                "can_decide": True,
                "created_at": "2026-10-27T10:01:00Z",
            }
        ],
        "next_cursor": None,
    }
    [call] = eds.made("GET", "approvals")
    assert call.url.params["mine"] == "true"
    assert call.url.params.get_list("template") == ["memo", "application", "report"]


async def test_memo_list_survives_a_missing_document(web: Web, eds: ApprovalsFake) -> None:
    eds.documents.clear()
    await _director(web)

    [row] = (await web.client.get(f"{BASE}/memo-approvals")).json()["items"]

    assert row["author"] is None
    assert row["amount"] is None
    assert row["subject"] == "Оплата аренды склада за ноябрь"


async def test_deputy_manager_decides_the_memo_step_of_the_replaced_director(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert response.status_code == 200
    check(response, "/eds/memo-approvals/{id}/decision", "post")
    assert len(eds.made("POST", f"approvals/{MEMO_ROUTE}/decision")) == 1


async def test_author_reads_own_memos_but_cannot_decide(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """Менеджер — автор: раздел `eds.memo.create` открывает список и карточку, решения — 403."""
    eds.routes[MEMO_ROUTE] = memo_route(can_decide=False, allowed_decisions=[])
    assert (await web.login(["MANAGER"])).status_code == 200

    listing = await web.client.get(f"{BASE}/memo-approvals", params={"scope": "all"})
    card = await web.client.get(MEMO)
    _eds_forbids(eds, MEMO_ROUTE)
    decision = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert listing.status_code == 200
    assert card.status_code == 200
    check(card, "/eds/memo-approvals/{ref}", "get")
    assert card.json()["can_decide"] is False
    # BFF пропускает автора до EDS (замещение, СЦ-9); чужой шаг EDS закрывает 403
    assert decision.status_code == 403
    assert decision.json()["source"] == "eds"
    assert eds.made("GET", "approvals")[0].url.params["mine"] == "false"


async def test_roles_without_memo_sections_get_403_before_eds(web: Web, eds: ApprovalsFake) -> None:
    role = custom(94, "Только письма", {"eds.inbox": "full"})
    assert (await web.login([role])).status_code == 200
    for method, url in (
        ("GET", f"{BASE}/memo-approvals"),
        ("GET", MEMO),
        ("POST", f"{MEMO}/decision"),
    ):
        response = (
            await web.client.get(url)
            if method == "GET"
            else await web.send("POST", url, json={"decision": "approve"})
        )
        assert response.status_code == 403, url
    assert eds.calls == []


async def test_memo_card_is_found_by_the_previous_number(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """After the one-off Latin renumbering an old link still opens the document."""
    old = "СЗ-2026/014"
    eds.registry[2] = {**eds.registry[2], "number": "MEMO-2026/014", "previous_number": old}
    await _director(web)

    response = await web.client.get(f"{BASE}/memo-approvals/{quote(old, safe='')}")

    check(response, "/eds/memo-approvals/{ref}", "get")
    assert response.json()["id"] == MEMO_DOC
    [reg] = eds.made("GET", "registry")
    assert reg.url.params["number"] == old


async def test_memo_card_by_id_collects_document_route_and_files(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    await _director(web)

    response = await web.client.get(MEMO)

    check(response, "/eds/memo-approvals/{ref}", "get")
    card = response.json()
    assert card["id"] == MEMO_DOC
    assert card["approval_id"] == MEMO_ROUTE
    assert card["number"] == MEMO_NUMBER
    assert card["kind"] == "memo"
    assert card["document_status"] == "on_approval"
    assert card["status"] == "open"
    assert card["text"].startswith("Прошу согласовать")
    assert card["author"] == {"crm_user_id": 2, "full_name": "Менеджер Демо"}
    assert card["amount"] == {"amount": "8500000.00", "currency": "UZS"}
    assert card["due_date"] == "2026-10-31"
    assert [s["label"] for s in card["steps"]] == ["Директор", "Бухгалтер"]
    assert card["files"][0]["name"] == "счёт-аренда.pdf"
    assert card["can_decide"] is True
    assert card["allowed_decisions"] == ["approve", "return", "reject"]


@pytest.mark.parametrize(
    "ref", [MEMO_NUMBER, quote(MEMO_NUMBER, safe="")], ids=["slash", "encoded"]
)
async def test_memo_card_by_number_goes_through_the_registry(
    web: Web, eds: ApprovalsFake, ref: str
) -> None:
    await _director(web)

    response = await web.client.get(f"{BASE}/memo-approvals/{ref}")

    assert response.status_code == 200
    assert response.json()["id"] == MEMO_DOC
    [reg] = eds.made("GET", "registry")
    assert reg.url.params["number"] == MEMO_NUMBER


async def test_memo_card_rejects_other_kinds_and_unsent_documents(
    web: Web, eds: ApprovalsFake
) -> None:
    eds.documents[MEMO_DOC] = memo_doc(approval_id=None, status="draft")
    await _director(web)
    assert (await web.client.get(MEMO)).status_code == 404

    eds.documents[MEMO_DOC] = memo_doc(kind="letter_out")
    assert (await web.client.get(MEMO)).status_code == 404
    assert (
        await web.client.get(f"{BASE}/memo-approvals/{quote(QUOTE_NUMBER, safe='')}")
    ).status_code == 404


@pytest.mark.parametrize(
    ("decision", "status"),
    [("approve", "approved"), ("return", "returned"), ("reject", "rejected")],
)
async def test_memo_decisions_return_the_updated_card(
    web: Web, eds: ApprovalsFake, check: ContractChecker, decision: str, status: str
) -> None:
    await _director(web)
    body: dict[str, Any] = {"decision": decision}
    if decision != "approve":
        body["comment"] = "Нужен счёт на бланке"

    response = await web.send("POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json=body)

    check(response, "/eds/memo-approvals/{id}/decision", "post")
    assert response.json()["status"] == status
    assert response.json()["can_decide"] is False
    [call] = eds.made("POST", f"approvals/{MEMO_ROUTE}/decision")
    assert json.loads(call.content) == body


async def test_memo_return_and_reject_need_a_comment_before_eds(
    web: Web, eds: ApprovalsFake
) -> None:
    await _director(web)
    for decision in ("return", "reject"):
        response = await web.send(
            "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": decision}
        )
        assert response.status_code == 422
    assert eds.made("POST", f"approvals/{MEMO_ROUTE}/decision") == []


async def test_memo_conflict_is_reported_in_words_of_eds(web: Web, eds: ApprovalsFake) -> None:
    eds.routes[MEMO_ROUTE] = memo_route(status="approved")
    await _director(web)

    response = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "route_closed"


async def test_memo_list_can_decide_comes_from_the_eds_route(web: Web, eds: ApprovalsFake) -> None:
    """BFF не вычисляет `can_decide` по `scope`: слово EDS по маршруту; не прочитан — `false`."""
    eds.routes[MEMO_ROUTE] = memo_route(can_decide=False, allowed_decisions=[])
    await _director(web)

    [row] = (await web.client.get(f"{BASE}/memo-approvals")).json()["items"]
    assert row["can_decide"] is False

    eds.answer(
        "GET",
        f"approvals/{MEMO_ROUTE}",
        httpx.Response(404, json={"code": "NOT_FOUND", "message": "x"}),
    )
    [row] = (await web.client.get(f"{BASE}/memo-approvals")).json()["items"]
    assert row["can_decide"] is False


def _accountant_route(**over: Any) -> dict[str, Any]:
    return memo_route(
        steps=[
            step(
                1,
                "Директор",
                "approved",
                assignee={"crm_user_id": None, "permission": "approvals.decide"},
            ),
            step(
                2,
                "Бухгалтер",
                "current",
                assignee={"crm_user_id": None, "permission": "payments.confirm"},
            ),
        ],
        **over,
    )


async def test_accountant_decides_the_memo_on_his_step(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """Шаг бухгалтера (`payments.confirm`): раздел `eds.payments` — полный; чей шаг, решает EDS."""
    eds.routes[MEMO_ROUTE] = _accountant_route()
    eds.documents[MEMO_DOC] = memo_doc(status="to_accountant")
    assert (await web.login(["ACCOUNTANT"])).status_code == 200

    listing = await web.client.get(f"{BASE}/memo-approvals")
    card = await web.client.get(MEMO)
    decision = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert listing.status_code == 200
    assert listing.json()["items"][0]["step_label"] == "Бухгалтер"
    check(card, "/eds/memo-approvals/{ref}", "get")
    assert card.json()["accountant_step"] is True
    assert card.json()["can_decide"] is True
    check(decision, "/eds/memo-approvals/{id}/decision", "post")
    assert decision.status_code == 200
    assert eds.made("POST", f"approvals/{MEMO_ROUTE}/decision")


async def test_director_step_is_not_an_accountant_step(web: Web, eds: ApprovalsFake) -> None:
    await _director(web)

    assert (await web.client.get(MEMO)).json()["accountant_step"] is False


async def test_not_your_step_for_the_accountant_comes_from_eds(
    web: Web, eds: ApprovalsFake
) -> None:
    """Бухгалтер до своей очереди: раздел пропускает, EDS отвечает 403 `not_your_step`."""
    eds.answer(
        "POST",
        f"approvals/{MEMO_ROUTE}/decision",
        httpx.Response(
            403,
            json={
                "code": "FORBIDDEN",
                "message": "Не ваш шаг.",
                "source": "eds",
                "details": {"reason": "not_your_step"},
            },
        ),
    )
    assert (await web.login(["ACCOUNTANT"])).status_code == 200

    response = await web.send(
        "POST", f"{BASE}/memo-approvals/{MEMO_ROUTE}/decision", json={"decision": "approve"}
    )

    assert response.status_code == 403
    assert response.json()["details"]["reason"] == "not_your_step"


# --- общее ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["denied", "not_provisioned"])
async def test_eds_not_granted(web: Web, eds: ApprovalsFake, failure: str) -> None:
    if failure == "denied":
        eds.sso_status = 403
    else:
        eds.exchange_status = 403
    await _director(web)

    for url in (f"{BASE}/quotes", QUOTE, f"{BASE}/memo-approvals", MEMO):
        response = await web.client.get(url)
        assert response.status_code == 403, url
        assert response.json()["details"] == {"reason": "eds_not_granted"}
    response = await web.send("POST", f"{QUOTE}/decision", json={"decision": "approve"})
    assert response.json()["details"] == {"reason": "eds_not_granted"}
    assert (await web.client.get("/api/v1/me")).status_code == 200


@pytest.mark.parametrize("status", [500, 503])
async def test_eds_down_is_503(web: Web, eds: ApprovalsFake, status: int) -> None:
    eds.answer("GET", "approvals", httpx.Response(status, text="boom"))
    await _director(web)

    for url in (f"{BASE}/quotes", f"{BASE}/memo-approvals"):
        response = await web.client.get(url)
        assert response.status_code == 503, url
        assert response.json()["code"] == "BACKEND_UNAVAILABLE"
        assert response.json()["source"] == "eds"
    assert (await web.client.get("/api/v1/me")).status_code == 200


@pytest.mark.parametrize("number", ["RFQ-1126-01", "ACME-RFQ-1126-02"])
async def test_quote_card_by_a_latin_erp_number(web: Web, eds: ApprovalsFake, number: str) -> None:
    """СЦ-2 (2026-11-19): номер КП ERP латиницей открывает карточку — префикс не разбирается."""
    eds.registry.append(
        {
            "kind": "quote",
            "id": QUOTE_ROUTE,
            "number": number,
            "status": "open",
            "registered_at": "2026-11-19T08:00:00Z",
        }
    )
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes/{quote(number, safe='')}")

    assert response.status_code == 200
    assert response.json()["id"] == QUOTE_ROUTE


async def test_memo_card_by_a_latin_number(web: Web, eds: ApprovalsFake) -> None:
    """СЦ-2: служебная записка `MEMO-2026/001` (обозначение по умолчанию) открывается по номеру."""
    eds.registry[2]["number"] = "MEMO-2026/001"
    await _director(web)

    response = await web.client.get(f"{BASE}/memo-approvals/{quote('MEMO-2026/001', safe='')}")

    assert response.status_code == 200
    assert response.json()["id"] == MEMO_DOC


async def test_quote_card_by_the_erp_number(web: Web, eds: ApprovalsFake) -> None:
    """Номер КП ERP (`КП-2026-00001`) — ссылка из уведомления «КП не отправлено» (D17G-2)."""
    eds.registry.append(
        {
            "kind": "quote",
            "id": QUOTE_ROUTE,
            "number": "КП-2026-00001",
            "status": "approved",
            "registered_at": "2026-10-29T08:00:00Z",
        }
    )
    await _director(web)

    response = await web.client.get(f"{BASE}/quotes/{quote('КП-2026-00001', safe='')}")

    assert response.status_code == 200
    assert response.json()["id"] == QUOTE_ROUTE


async def test_quote_card_shows_the_request_number_and_links_to_the_live_deal(
    web: Web, eds: ApprovalsFake
) -> None:
    """EDS keeps `ЗВ-2026-104`; after acceptance ERP calls the deal `PRJ-2026-104`:
    the label stays the request number, the link follows the live deal."""
    eds.deal = {**eds.deal, "number": "PRJ-2026-104"}  # type: ignore[dict-item]
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["request"]["number"] == "ЗВ-2026-104"
    assert "PRJ-2026-104" in card["request"]["path"]


async def test_quote_card_keeps_the_stored_deal_number_when_erp_is_down(
    web: Web, eds: ApprovalsFake
) -> None:
    eds.deal = 503
    await _director(web)

    card = (await web.client.get(QUOTE)).json()

    assert card["request"]["number"] == "ЗВ-2026-104"


async def test_memo_card_shows_the_live_deal_number_from_erp(web: Web, eds: ApprovalsFake) -> None:
    eds.documents[MEMO_DOC] = memo_doc(erp_deal_id=5, deal_number="ЗВ-2026-104")
    eds.deal = {**eds.deal, "number": "PRJ-2026-104"}  # type: ignore[dict-item]
    await _director(web)

    card = (await web.client.get(MEMO)).json()

    assert card["deal"] == {"erp_deal_id": 5, "number": "PRJ-2026-104"}


async def test_memo_card_keeps_the_stored_deal_number_when_erp_is_down(
    web: Web, eds: ApprovalsFake
) -> None:
    eds.documents[MEMO_DOC] = memo_doc(erp_deal_id=5, deal_number="ЗВ-2026-104")
    eds.deal = 503
    await _director(web)

    card = (await web.client.get(MEMO)).json()

    assert card["deal"] == {"erp_deal_id": 5, "number": "ЗВ-2026-104"}


async def test_cards_carry_the_replaced_person_when_the_deputy_decides(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """СЦ-9: EDS отдал заместителю шаг замещаемого (`acting_for`) — карточки КП и служебки несут его
    имя («Согласовать за {имя}»); свой шаг — `null`."""
    madina = {"crm_user_id": 12, "full_name": "Мадина Р."}
    eds.routes[MEMO_ROUTE] = memo_route(acting_for=madina)
    eds.routes[QUOTE_ROUTE] = quote_route(acting_for=madina)
    await _director(web)

    memo = await web.client.get(MEMO)
    quote = await web.client.get(QUOTE)

    check(memo, "/eds/memo-approvals/{ref}", "get")
    check(quote, "/eds/quotes/{ref}", "get")
    assert memo.json()["acting_for"] == madina
    assert quote.json()["acting_for"] == madina

    eds.routes[MEMO_ROUTE] = memo_route()
    own = await web.client.get(MEMO)
    assert own.json()["acting_for"] is None


async def test_quote_line_amount_rounds_half_up_like_erp(web: Web, eds: ApprovalsFake) -> None:
    """10.05 × 0.5 = 5.025: в карточке 5.03, как в ERP, PDF и портале (а не 5.02 от half-even)."""
    items = erp_quote()["items"]
    items[1].update(quantity=0.5, final_price_excl_vat="10.05")
    eds.erp_quote = erp_quote(items=items)
    await _director(web)

    response = await web.client.get(QUOTE)

    assert response.status_code == 200
    assert response.json()["lines"][0]["amount"] == "5.03"


# --- КП: «Передано клиенту» вне системы (КЛИЕНТ-ЗА-1) ---------------------------------------------


def _hand_over_form(**over: str) -> dict[str, Any]:
    data = {"how": "in_person", "to_name": "Алия Демо", "occurred_on": "2026-11-29", **over}
    return {"data": data, "files": {"file": ("scan.pdf", b"%PDF-1.4 scan", "application/pdf")}}


async def _post_hand_over(web: Web, form: dict[str, Any]) -> httpx.Response:
    return await web.client.post(f"{QUOTE}/hand-over", headers={"X-CSRF-Token": web.csrf}, **form)


async def test_ready_quote_without_any_channel_offers_the_handover(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    unreachable = availability(
        telegram="CONTACT_TELEGRAM_REQUIRED",
        cabinet="CABINET_NOT_INVITED",
        email="CONTACT_EMAIL_REQUIRED",
    )
    _approved(eds, "READY_TO_SEND", {}, can_send=True, channel_availability=unreachable)
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(QUOTE)
    check(response, "/eds/quotes/{ref}", "get")
    delivery = response.json()["delivery"]
    assert delivery["can_hand_over"] is True
    assert delivery["handed_over"] is None
    assert [line["can_send"] for line in delivery["lines"]] == [False, False, False]


async def test_hand_over_goes_to_the_erp_as_is_and_the_card_shows_it(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(eds, "READY_TO_SEND", {}, can_send=True)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await _post_hand_over(web, _hand_over_form())

    check(response, "/eds/quotes/{id}/hand-over", "post")
    assert response.status_code == 200, response.text
    [call] = eds.handed_over
    assert call.url.path == "/api/v1/crm/quotes/1203/hand-over/"
    assert call.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert b"%PDF-1.4 scan" in call.content
    delivery = response.json()["delivery"]
    assert delivery["can_hand_over"] is False
    assert delivery["handed_over"] == {
        "how": "in_person",
        "to_name": "Алия Демо",
        "occurred_on": "2026-11-29",
        "note": None,
        "staff_name": "Менеджер Демо",
        "file_name": "scan.pdf",
        "file_url": f"/api/v1/eds/quotes/{QUOTE_ROUTE}/hand-over/file",
    }


async def test_after_the_handover_the_client_decision_can_be_recorded(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "READY_TO_SEND", {}, can_send=True, can_record_client_decision=False)
    assert (await web.login(["MANAGER"])).status_code == 200
    assert (await _post_hand_over(web, _hand_over_form(how="paper"))).status_code == 200
    eds.erp_quote = {**eds.erp_quote, "can_record_client_decision": True, "client_decision": None}  # type: ignore[dict-item]
    decision = (await web.client.get(QUOTE)).json()["client_decision"]
    assert decision["state"] == "awaiting"
    assert decision["can_record"] is True


async def test_hand_over_file_is_streamed_from_the_record(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {"handed_over": handed_over_record()})
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await web.client.get(f"{QUOTE}/hand-over/file")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.4 letter"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert eds.erp_paths[-1] == "/api/v1/sourcing/attachments/88/download/"


async def test_hand_over_file_is_not_found_without_a_record(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {})
    assert (await web.login(["MANAGER"])).status_code == 200
    assert (await web.client.get(f"{QUOTE}/hand-over/file")).status_code == 404


@pytest.mark.parametrize(
    ("status", "code", "http", "reason", "field"),
    [
        (400, "RECIPIENT_NAME_REQUIRED", 422, "recipient_name_required", "to_name"),
        (400, "OCCURRED_ON_IN_FUTURE", 422, "occurred_on_in_future", "occurred_on"),
        (400, "FILE_INVALID", 422, "file_invalid", "file"),
        (400, "QUOTE_BELOW_COST", 409, "below_cost", None),
        (400, "FX_RATE_MISSING", 409, "fx_missing", None),
        (400, "INVALID_STATUS", 409, "invalid_status", None),
        (403, "ROLE_NOT_PERMITTED", 403, "role_not_permitted", None),
    ],
)
async def test_hand_over_refusals_of_the_erp_are_translated(
    web: Web,
    eds: ApprovalsFake,
    check: ContractChecker,
    status: int,
    code: str,
    http: int,
    reason: str,
    field: str | None,
) -> None:
    _approved(eds, "READY_TO_SEND", {}, can_send=True)
    eds.hand_over_error = (status, code)
    assert (await web.login(["MANAGER"])).status_code == 200
    response = await _post_hand_over(web, _hand_over_form())
    check(response, "/eds/quotes/{id}/hand-over", "post")
    assert response.status_code == http
    assert response.json()["details"]["reason"] == reason
    if field:
        assert response.json()["details"]["fields"] == [field]


async def test_hand_over_needs_the_clients_section(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "READY_TO_SEND", {}, can_send=True)
    reader = custom(95, "Только КП", {"eds.drafts": "read"})
    assert (await web.login([reader])).status_code == 200
    assert (await _post_hand_over(web, _hand_over_form())).status_code == 403
    assert eds.handed_over == []


# --- КП: документы товаров в письме (QUOTE-ITEM-DOCS) ---------------------------------------------

_MAIL_DOC = {
    "id": 51,
    "title": "Certificate A",
    "kind_name": "Certificate",
    "number": "",
    "file_name": "Certificate_A.pdf",
    "size_bytes": 2048,
}


async def test_card_lists_the_documents_visible_to_the_client(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    _approved(eds, "READY_TO_SEND", {})
    eds.erp_quote = {**eds.erp_quote, "mail_documents": [_MAIL_DOC]}  # type: ignore[dict-item]
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    assert response.json()["mail_documents"] == [_MAIL_DOC]


async def test_card_without_item_documents_has_an_empty_list(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "READY_TO_SEND", {})
    assert (await web.login(["MANAGER"])).status_code == 200

    assert (await web.client.get(QUOTE)).json()["mail_documents"] == []


async def test_send_passes_the_checked_documents_to_erp(web: Web, eds: ApprovalsFake) -> None:
    _approved(eds, "SENT", {})
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send(
        "POST", f"{QUOTE}/send", json={"channel": "email", "document_ids": [51, 52]}
    )

    assert response.status_code == 200, response.text
    assert eds.delivered == [{"channel": "email", "document_ids": [51, 52]}]


@pytest.mark.parametrize(
    "code", ["DOCUMENT_NOT_AVAILABLE", "DOCUMENTS_TOO_MANY", "DOCUMENTS_TOO_LARGE"]
)
async def test_send_refused_for_documents_is_a_conflict_with_the_erp_code(
    web: Web, eds: ApprovalsFake, code: str
) -> None:
    _approved(eds, "SENT", {})
    eds.deliver_error = (400, code)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send(
        "POST", f"{QUOTE}/send", json={"channel": "email", "document_ids": [51]}
    )

    assert response.status_code == 409
    assert response.json()["details"]["backend_code"] == code


async def test_send_rejects_more_documents_than_a_letter_holds(
    web: Web, eds: ApprovalsFake
) -> None:
    _approved(eds, "SENT", {})
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.send(
        "POST", f"{QUOTE}/send", json={"channel": "email", "document_ids": list(range(10))}
    )

    assert response.status_code == 422


async def test_approve_stages_the_documents_before_the_decision(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    await _director(web)

    response = await web.send(
        "POST",
        f"{QUOTE}/decision",
        json={"decision": "approve", "channels": ["email"], "document_ids": [51]},
    )

    check(response, "/eds/quotes/{id}/decision", "post")
    assert response.status_code == 200, response.text
    assert eds.staged_documents == [[51]]
    [call] = eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision")
    assert json.loads(call.content) == {"decision": "approve", "channels": ["email"]}


async def test_approve_with_a_refused_document_takes_no_decision(
    web: Web, eds: ApprovalsFake
) -> None:
    """Невидимый клиенту документ: ERP отказывает до решения — решения нет, письмо не уходит."""
    await _director(web)
    eds.documents_error = (400, "DOCUMENT_NOT_AVAILABLE")

    response = await web.send(
        "POST",
        f"{QUOTE}/decision",
        json={"decision": "approve", "channels": ["email"], "document_ids": [99]},
    )

    assert response.status_code == 409
    assert response.json()["details"]["backend_code"] == "DOCUMENT_NOT_AVAILABLE"
    assert eds.made("POST", f"approvals/{QUOTE_ROUTE}/decision") == []


async def test_approve_without_the_email_channel_stages_nothing(
    web: Web, eds: ApprovalsFake
) -> None:
    await _director(web)

    response = await web.send(
        "POST",
        f"{QUOTE}/decision",
        json={"decision": "approve", "channels": ["telegram"], "document_ids": [51]},
    )

    assert response.status_code == 200
    assert eds.staged_documents == []


async def test_signing_window_gets_the_client_and_the_pdf_of_the_document(
    web: Web, eds: ApprovalsFake, check: ContractChecker
) -> None:
    """CONTRACT-SIGN-1: по маршруту — клиент, номер и PDF документа из ERP."""
    await _director(web)
    route_id = "40000000-0000-4000-8000-000000000777"
    eds.routes[route_id] = {
        "id": route_id,
        "object": {"kind": "signing", "signing_kind": "contract", "signing_object_id": 41},
    }
    told = {  # OUT-A2: что уйдёт клиенту с нашей подписью — как ответил ERP
        "code": "contract_your_signature",
        "title": "Договор CT-41 ждёт вашей подписи",
        "attachment_pdf": False,
        "recipients": [{"name": "Client Person", "address": "", "channels": ["cabinet"]}],
        "reaches_nobody": False,
    }
    card = web.be.router.get(url__regex=r".*/api/v1/crm/contracts/41/signing-card/").respond(
        200,
        json={
            "number": "CT-41",
            "client_name": "Client LLC",
            "deal_number": None,
            "client_receives": told,
        },
    )
    pdf = web.be.router.get(url__regex=r".*/api/v1/crm/contracts/41/signing-pdf/").respond(
        200, content=b"%PDF-1.4", headers={"content-type": "application/pdf"}
    )

    response = await web.client.get(f"/api/v1/eds/signing-approvals/{route_id}/document")
    check(response, "/eds/signing-approvals/{id}/document", "get")
    assert response.json() == {
        "kind": "contract",
        "number": "CT-41",
        "client_name": "Client LLC",
        "deal_number": None,
        "client_receives": told,
    }
    file = await web.client.get(f"/api/v1/eds/signing-approvals/{route_id}/file")
    assert (file.status_code, file.content) == (200, b"%PDF-1.4")
    assert card.called
    assert pdf.called

    pdf.respond(202, headers={"Retry-After": "3"}, json={})
    pending = await web.client.get(f"/api/v1/eds/signing-approvals/{route_id}/file")
    assert (pending.status_code, pending.headers["retry-after"]) == (202, "3")


@pytest.mark.parametrize("path", ["document", "file"])
async def test_signing_document_is_closed_to_one_outside_the_route_without_projects(
    web: Web, eds: ApprovalsFake, path: str
) -> None:
    """CONTRACT-SIGN-1: «Письма» без шага и без «Проектов» не открывают ни клиента, ни PDF."""
    await web.login([custom(61, "Только записки", {"eds.memo.create": "full"})])
    route_id = "40000000-0000-4000-8000-000000000778"
    other = {"crm_user_id": 99, "permission": None}
    route: dict[str, Any] = {
        "id": route_id,
        "object": {"kind": "signing", "signing_kind": "contract", "signing_object_id": 41},
        "steps": [{"assignee": other, "decided_by": None}],
        "can_decide": False,
    }
    eds.routes[route_id] = route
    erp = web.be.router.get(url__regex=r".*/api/v1/crm/contracts/41/.*").respond(
        200, json={"number": "CT-41", "client_name": "Client LLC", "deal_number": None}
    )
    url = f"/api/v1/eds/signing-approvals/{route_id}/{path}"

    refused = await web.client.get(url)
    assert refused.status_code == 403, refused.text
    assert not erp.called

    # a visa step is given to a permission, not to a person: EDS says it waits for this employee
    route["can_decide"] = True
    assert (await web.client.get(url)).status_code == 200
    route["can_decide"] = False
    route["steps"] = [{"assignee": {"crm_user_id": 7}, "decided_by": None}]
    assert (await web.client.get(url)).status_code == 200


@pytest.mark.parametrize(("can_send", "named"), [(False, ["Вера Счетова"]), (True, [])])
async def test_delivery_names_who_sends_the_quote_when_the_viewer_cannot(
    web: Web, eds: ApprovalsFake, check: ContractChecker, can_send: bool, named: list[str]
) -> None:
    """WAY-TAILS-1: the buttons are hidden by the ERP answer; the report then says who sends."""
    who = [] if can_send else [{"name": "Вера Счетова", "position": "Директор"}]
    _approved(eds, "READY_TO_SEND", {}, can_send=can_send, send_who_can=who)
    assert (await web.login(["MANAGER"])).status_code == 200

    response = await web.client.get(QUOTE)

    check(response, "/eds/quotes/{ref}", "get")
    assert [p["name"] for p in response.json()["delivery"]["send_who_can"]] == named
