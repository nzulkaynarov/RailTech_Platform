"""Клиенты · Лиды (W16-D1-2b, контракт BFF, тег `leads`): прокси к CRM.

CRM — на respx (`crm_leads_support`), ответы BFF сверяются со схемами platform-bff.yaml. Проверяется
то, что делает BFF: раздел `crm.leads` от чтения (403 — до CRM), вкладка, область и канал →
параметры CRM, словарь строки и карточки (статус CRM-02 и запасной по стадии, просрочка и открытая
передача, номер `L-NNNN`), последние сообщения без вложений и ключей хранилища, карточка без
сообщений и клиента при сбое CRM, 404 лида.
"""

import httpx
import pytest
import respx

from app.cookies import CSRF_HEADER
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.crm_leads_support import CrmLeadsFake
from tests.messages_support import escalation, lead, lead_detail

BASE = "/api/v1/crm/leads"


@pytest.fixture
def crm(be: Backends) -> CrmLeadsFake:
    return CrmLeadsFake(be)


async def test_without_the_leads_section_the_list_is_forbidden_before_crm(
    web: Web, crm: CrmLeadsFake
) -> None:
    await web.login(["SUPPLY"])  # клиенты — да, лиды — нет
    assert (await web.client.get(BASE)).status_code == 403
    assert (await web.client.get(f"{BASE}/L-2041")).status_code == 403
    assert crm.calls == []


async def test_list_maps_rows_and_keeps_the_total_of_crm(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])  # чтение
    response = check(await web.client.get(BASE), "/crm/leads", "get")

    page = response.json()
    assert page["total"] == 42
    first, second = page["items"]
    assert first == {
        "lead": "L-2041",
        "name": "Азиз Демо",
        "status": "wants_quote",
        "channel": "telegram",
        "language": "ru",
        "assigned": None,
        "need": "Насосы Н65, 40 т",
        "last_message_at": "2026-10-27T08:48:00Z",
        "waiting_since": "2026-10-27T08:48:00Z",  # факт CRM, один во всех видах (LEADS-WAIT-1)
        "unread": False,
        "handoff_open": True,
        "take": False,
        "hand_over": False,
        "create_request": False,
        "overdue": True,  # срок передачи 2026-10-27 09:03 уже прошёл
        "client_id": None,
        "company": None,
        "discarded": None,
        "lost_reason": None,
        "lost_reason_code": None,
        "lost_reason_names": None,
    }
    assert second["waiting_since"] is None  # CRM: не ждёт
    assert second["company"] == "ООО Демо-Логистик"  # КОНТР-1а: компания рядом с именем
    assert second["status"] == "client"  # CRM без platform_status — по стадии `customer`
    assert second["channel"] == "web"
    assert second["handoff_open"] is False
    assert second["overdue"] is False
    assert second["assigned"] == {"id": "7", "name": "Дилшод Менеджеров", "initials": "ДМ"}
    assert second["client_id"] == 12
    assert crm.params("GET", "leads") == {"offset": "0", "limit": "25"}
    assert crm.last("GET", "leads").headers["authorization"].startswith("Bearer crm-access-")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("tab=new", {"platform_status": "new"}),
        ("tab=wants_quote&scope=mine", {"platform_status": "wants_quote", "owner": "me"}),
        ("tab=client&scope=overdue", {"platform_status": "client", "view": "overdue"}),
        ("channel=web&q=%20насосы%20", {"source": "web", "q": "насосы"}),
        ("offset=50&limit=100", {"offset": "50", "limit": "100"}),
    ],
)
async def test_tab_scope_and_channel_become_crm_filters(
    web: Web, crm: CrmLeadsFake, query: str, expected: dict[str, str]
) -> None:
    await web.login(["MANAGER"])
    assert (await web.client.get(f"{BASE}?{query}")).status_code == 200
    assert crm.params("GET", "leads") == {"offset": "0", "limit": "25", **expected}


def _list_calls(crm: CrmLeadsFake) -> list[dict[str, str]]:
    return [
        dict(c.url.params) for c in crm.calls if c.method == "GET" and c.url.path == "/api/v1/leads"
    ]


async def test_view_and_owner_go_to_crm_and_override_the_scope(web: Web, crm: CrmLeadsFake) -> None:
    """ЛИД-2: `view` — параметр CRM как есть (одно правило со счётчиками), «Ведёт» — `owner`."""
    await web.login(["MANAGER"])
    response = await web.client.get(f"{BASE}?view=waiting&scope=mine&owner=7&tab=new")
    assert response.status_code == 200
    first = _list_calls(crm)[0]
    assert first == {
        "offset": "0",
        "limit": "25",
        "platform_status": "new",
        "view": "waiting",
        "owner": "7",
    }


async def test_view_validates_the_name_and_the_owner(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    assert (await web.client.get(f"{BASE}?view=everything")).status_code == 422
    assert (await web.client.get(f"{BASE}?owner=7;drop")).status_code == 422
    assert crm.calls == []


async def test_rows_in_the_overdue_view_are_all_overdue_and_in_others_by_the_overdue_set(
    web: Web, crm: CrmLeadsFake
) -> None:
    """Красная «Ждёт» = лид в «Просроченных»: в `overdue` все строки, в `waiting` по набору CRM."""
    await web.login(["MANAGER"])
    rows = (await web.client.get(f"{BASE}?view=overdue")).json()["items"]
    assert [r["overdue"] for r in rows] == [True, True]
    assert len(_list_calls(crm)) == 1

    crm.answer(
        "GET",
        "leads",
        200,
        {"items": [lead(2050, escalation=None, platform_status=None)], "total": 1},
    )
    rows = (await web.client.get(f"{BASE}?view=waiting")).json()["items"]
    assert [r["lead"] for r in rows] == ["L-2050"]
    assert rows[0]["overdue"] is True  # 2050 есть и в наборе `view=overdue`
    assert _list_calls(crm)[-1] == {"view": "overdue", "limit": "100"}


async def test_closed_view_does_not_ask_for_the_overdue_set(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    assert (await web.client.get(f"{BASE}?view=closed")).status_code == 200
    assert len(_list_calls(crm)) == 1


async def test_view_counts_are_the_crm_numbers(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    response = check(await web.client.get(f"{BASE}/view-counts"), "/crm/leads/view-counts", "get")
    assert response.json() == {
        "waiting": 5,
        "mine": 12,
        "unassigned": 2,
        "overdue": 1,
        "all": 64,
        "closed": 31,
        "team": None,
    }


async def test_team_view_goes_to_crm_and_its_count_is_the_crm_number(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """ЛИД-4: «Команда» — вид CRM как есть; число — из CRM, `null` — зоны нет и вида нет."""
    await web.login(["MANAGER"])
    assert (await web.client.get(f"{BASE}?view=team")).status_code == 200
    assert _list_calls(crm)[0]["view"] == "team"
    crm.answer(
        "GET",
        "leads/view-counts",
        body={
            "waiting": 5,
            "mine": 12,
            "unassigned": 2,
            "overdue": 1,
            "all": 64,
            "closed": 31,
            "team": 7,
        },
    )
    response = check(await web.client.get(f"{BASE}/view-counts"), "/crm/leads/view-counts", "get")
    assert response.json()["team"] == 7


async def test_view_counts_need_the_leads_section(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["SUPPLY"])
    assert (await web.client.get(f"{BASE}/view-counts")).status_code == 403
    assert crm.calls == []


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("last_message", {"sort": "last_message", "order": "asc"}),
        ("-last_message", {"sort": "last_message", "order": "desc"}),
        ("-created", {"sort": "created", "order": "desc"}),
        ("-waiting", {"sort": "waiting", "order": "desc"}),
    ],
)
async def test_order_becomes_crm_sort_and_direction(
    web: Web, crm: CrmLeadsFake, sort: str, expected: dict[str, str]
) -> None:
    """Х-15: `sort=field` / `-field` → `sort` и `order` CRM."""
    await web.login(["MANAGER"])
    assert (await web.client.get(f"{BASE}?sort={sort}")).status_code == 200
    assert crm.params("GET", "leads") == {"offset": "0", "limit": "25", **expected}


async def test_order_outside_the_allow_list_is_422_before_crm(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    for sort in ("score", "assigned_user_id", "-id", "last_message;drop", "-"):
        assert (await web.client.get(f"{BASE}?sort={sort}")).status_code == 422, sort
    assert crm.calls == []


async def test_bad_filters_are_422_before_crm(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    for query in ("tab=lost", "scope=team", "channel=Web!", "limit=101", "offset=-1"):
        assert (await web.client.get(f"{BASE}?{query}")).status_code == 422, query
    assert crm.calls == []


async def test_snoozed_handoff_is_open_but_not_overdue(web: Web, crm: CrmLeadsFake) -> None:
    crm.answer(
        "GET",
        "leads",
        body={
            "items": [
                lead(2041, escalation=escalation(status="snoozed"), platform_status="dialog")
            ],
            "total": 1,
        },
    )
    await web.login(["MANAGER"])
    row = (await web.client.get(BASE)).json()["items"][0]
    assert (row["handoff_open"], row["overdue"]) == (True, False)


async def test_card_names_the_contact_of_the_client_that_crm_recognised_as_the_lead(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """CRM decides who the lead's person is among the client contacts; the BFF only passes it on."""
    crm.answer("GET", "leads/2041", body=lead_detail(2041, client_contact_id=51))
    await web.login(["DIRECTOR"])
    card = check(await web.client.get(f"{BASE}/l2041"), "/crm/leads/{lead}", "get").json()
    assert card["client_contact"] == 51


async def test_card_collects_contacts_facts_messages_and_d1_9_notices(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    response = check(await web.client.get(f"{BASE}/l2041"), "/crm/leads/{lead}", "get")

    card = response.json()
    assert card["lead"] == "L-2041"
    assert card["status"] == "wants_quote"
    assert card["contacts"] == {
        "telegram": "aziz_demo",
        "phone": "+998900000000",
        "email": None,
        "company": "ООО Демо-Логистик",
    }
    assert card["consent"] == {"given_at": "2026-10-27T08:48:00Z", "method": "phone"}
    assert card["interest"] == ["Насосы"]
    assert card["facts"]["interest"] == ["Насосы"]
    assert card["facts"]["decision_role"] is None  # неизвестный код CRM не уходит
    assert card["handoff"]["state"] == "open"
    assert [m["author"] for m in card["last_messages"]] == [
        "lead",
        "bot",
        "manager",
        "system",
        "lead",
    ]
    assert card["client"] == {
        "id": 12,
        "name": "ООО Демо-Логистик",
        "inn": "000000001",
        "do_not_work": None,
    }
    assert card["confirmation"] == {
        "channel": "telegram",
        "status": "sent",
        "sent_at": "2026-10-27T08:48:00Z",
        "error_text": None,
    }
    assert card["first_response"] == {"due_at": "2099-01-01T09:00:00Z", "overdue": False}
    assert card["invitation"]["status"] == "failed"
    assert card["invitation"]["suggested_channel"] == "telegram"
    assert crm.params("GET", "leads/2041/messages") == {"limit": "5"}
    text = response.text
    for leak in ("storage_key", "tg/secret", "внутренняя заметка", 'error"'):
        assert leak not in text


async def test_card_opens_without_messages_and_client_when_crm_fails(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    crm.answer("GET", "leads/2041/messages", 503, {"code": "unavailable"})
    crm.answer("GET", "clients/12", 503, {"code": "unavailable"})
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["last_messages"] == []
    assert card["client"] == {
        "id": 12,
        "name": "ООО Демо-Логистик",
        "inn": None,
        "do_not_work": None,
    }


async def test_lead_card_carries_the_do_not_work_mark_of_its_client(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """Х-8: клиент лида с отметкой «Не работать» — карточка лида несёт её для полосы."""
    from tests.crm_leads_support import client_detail

    mark = {
        "reason": "Спор по оплате",
        "set_by": "Менеджер Демо",
        "set_at": "2026-11-23T09:30:00Z",
        "until": None,
    }
    crm.answer("GET", "clients/12", body=client_detail(12, do_not_work=mark))
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["client"]["do_not_work"] == mark


async def test_card_of_a_lead_without_client_and_notices(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    crm.answer("GET", "leads/2041", body=lead_detail(2041, stage="lost", platform_status=None))
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["status"] == "lost"
    assert (card["client"], card["confirmation"], card["invitation"]) == (None, None, None)
    assert card["consent"]["method"] is None
    assert card["first_response"] == {"due_at": None, "overdue": False}
    assert crm.calls
    assert all(c.url.path != "/api/v1/clients/12" for c in crm.calls)


async def test_card_of_a_lead_from_a_letter_carries_subject_and_link_not_a_copy(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            source="email",
            need_summary="Запрос КП на насосные агрегаты",
            consent_method="email",
            letter={"inbound_mail_id": 18, "subject": "Запрос КП на насосные агрегаты"},
        ),
    )
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["letter"] == {"id": 18, "subject": "Запрос КП на насосные агрегаты"}
    assert card["need"] == "Запрос КП на насосные агрегаты"
    assert card["consent"]["method"] == "email"


async def test_card_of_a_lead_not_from_a_letter_has_no_letter(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    crm.answer("GET", "leads/2041", body=lead_detail(2041))
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card.get("letter") is None


async def test_card_carries_what_crm_allows_me_and_who_leads(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """LEAD-CLOSE-PATH: права на закрытие решает CRM; BFF отдаёт их карточке и называет ведущего."""
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            my_access={
                "close": True,
                "discard": True,
                "take": False,
                "reassign": True,
                "led_by_user_id": 7,
                "led_by_name": "Лола Тестова",
            },
        ),
    )
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["my"]["close"] is True
    assert card["my"]["take"] is False
    assert card["my"]["reassign"] is True  # ЛИД-4: держатель зоны владельца может передать коллеге
    assert card["my"]["led_by"]["name"] == "Лола Тестова"


def _erp_hint(be: Backends, hint: str | None) -> respx.Route:
    return be.router.get(url__regex=r".*/api/v1/parties/organizations/partner-hint/.*").mock(
        return_value=httpx.Response(200, json={"partner_hint": hint})
    )


@pytest.fixture(autouse=True)
def _erp_names_nothing(be: Backends) -> None:
    """Карточка лида спрашивает ERP «уже на пути партнёра?»; по умолчанию — нет."""
    _erp_hint(be, None)


async def test_card_names_the_partner_path_of_the_lead_by_mail_and_company_name(
    web: Web, be: Backends, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """PARTNER-GUARD: лид без клиента — ERP спрашивают по его почте и названию компании."""
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            client_id=None,
            platform_status=None,
            email="Liu@Cand.example",
            company_name="ООО Кандидат",
        ),
    )
    route = _erp_hint(be, "application")
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()

    assert card["partner_hint"] == "application"
    assert dict(route.calls.last.request.url.params) == {
        "email": "Liu@Cand.example",
        "name": "ООО Кандидат",
    }


async def test_card_has_no_hint_when_erp_names_nothing_fails_or_the_lead_has_a_client(
    web: Web, be: Backends, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(2041, client_id=None, platform_status=None, email="x@y.example"),
    )
    route = _erp_hint(be, None)
    await web.login(["MANAGER"])
    assert (
        check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()[
            "partner_hint"
        ]
        is None
    )

    route.mock(
        return_value=httpx.Response(500, json={"detail": "boom"})
    )  # ERP упала — карточка открывается
    assert (await web.client.get(f"{BASE}/L-2041")).json()["partner_hint"] is None

    asked = len(route.calls)
    crm.answer(
        "GET", "leads/2041", body=lead_detail(2041, client_id=12, email="x@y.example")
    )  # у лида есть клиент
    assert (await web.client.get(f"{BASE}/L-2041")).json()["partner_hint"] is None
    assert len(route.calls) == asked


async def test_unknown_lead_is_404(web: Web, crm: CrmLeadsFake, check: ContractChecker) -> None:
    await web.login(["MANAGER"])
    response = check(await web.client.get(f"{BASE}/L-9999"), "/crm/leads/{lead}", "get")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


# --- «Создать · Лид» (план 2026-11-12 п. 0.1) ---------------------------------------------------


async def test_create_lead_passes_the_form_and_returns_the_lead_number(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    crm.answer("POST", "leads", 201, {"id": 42})
    form = {
        "source": "phone",
        "name": "Азиз",
        "phone": "+998901234567",
        "need": "Подшипники опорные",
    }
    response = check(await web.send("POST", BASE, json=form), BASE.removeprefix("/api/v1"), "post")
    assert (response.status_code, response.json()) == (201, {"lead": "L-0042"})
    assert crm.body("POST", "leads") == {**form, "language": "ru"}


# --- файл клиента к лиду (ЛИД-ФАЙЛ-1) ---------------------------------------------------------


def _file_body(content: bytes = b"%PDF-1.4 demo") -> tuple[bytes, str]:
    from tests.test_eds_documents import multipart

    return multipart(content, "запрос.pdf")


async def _attach(web: Web, lead: str = "L-0042") -> httpx.Response:
    body, content_type = _file_body()
    return await web.client.post(
        f"{BASE}/{lead}/files",
        content=body,
        headers={"content-type": content_type, CSRF_HEADER: web.csrf},
    )


async def test_lead_file_goes_to_crm_as_is_and_returns_the_message(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    crm.answer("POST", "leads/42/files", 201, {"id": 9001})
    response = check(await _attach(web), "/crm/leads/{lead}/files", "post")
    assert (response.status_code, response.json()) == (201, {"lead": "L-0042", "message": 9001})
    sent = crm.last("POST", "leads/42/files")
    assert sent.headers["content-type"].startswith("multipart/form-data")
    assert b"%PDF-1.4 demo" in sent.content, "файл уходит CRM как есть, не теряется по дороге"


async def test_lead_file_needs_full_leads_section_before_crm(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["DIRECTOR"])  # лиды — только чтение
    assert (await _attach(web)).status_code == 403
    assert not [c for c in crm.calls if c.method == "POST"]


async def test_lead_file_of_another_owner_is_refused_by_crm(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    crm.error("POST", "leads/42/files", 403, "forbidden")
    assert (await _attach(web)).status_code == 403


async def test_lead_file_without_multipart_is_a_422_before_crm(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    response = await web.send("POST", f"{BASE}/L-0042/files", json={"file": "x"})
    assert (response.status_code, response.json()["details"]["reason"]) == (
        422,
        "multipart_required",
    )
    assert not [c for c in crm.calls if c.method == "POST"]


async def test_create_lead_needs_full_leads_section_before_crm(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["DIRECTOR"])  # лиды — только чтение
    assert (
        await web.send("POST", BASE, json={"source": "referral", "name": "X"})
    ).status_code == 403
    assert not [c for c in crm.calls if c.method == "POST"]


async def test_create_lead_duplicate_names_the_lead_and_the_field(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    crm.error("POST", "leads", 409, "conflict", reason="lead_exists", lead_id=7, field="phone")
    response = check(
        await web.send(
            "POST", BASE, json={"source": "phone", "name": "A", "phone": "+998901234567"}
        ),
        BASE.removeprefix("/api/v1"),
        "post",
    )
    assert response.status_code == 409
    details = response.json()["details"]
    assert (details["reason"], details["lead"], details["fields"]) == (
        "lead_exists",
        "L-0007",
        ["phone"],
    )


async def test_create_lead_missing_contact_points_at_the_field(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["MANAGER"])
    crm.error("POST", "leads", 422, "validation_failed", reason="contact_required", field="email")
    response = await web.send("POST", BASE, json={"source": "email", "name": "A"})
    assert response.status_code == 422
    assert response.json()["details"]["fields"] == ["email"]


async def test_card_shows_origin_facts_of_a_web_lead(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """LID-5: form, page, referrer and campaign reach the card; no origin means null."""
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            source="web",
            origin={
                "form": "cabinet_request",
                "page": "/new-client",
                "referrer": "t.me/channel/42",
                "utm": {"utm_source": "tg", "utm_medium": "post", "utm_campaign": "pos-nov"},
                "landing_language": "uz",
            },
        ),
    )
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["channel"] == "web"
    assert card["origin"] == {
        "form": "cabinet_request",
        "page": "/new-client",
        "referrer": "t.me/channel/42",
        "campaign": "pos-nov",
        "utm_source": "tg",
        "utm_medium": "post",
        "language": "uz",
    }

    crm.answer("GET", "leads/2041", body=lead_detail(2041, source="phone"))
    plain = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert plain["origin"] is None


async def test_card_tells_that_letters_to_the_lead_do_not_arrive(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """Delivery reports: the card gets the reason code and the date; no reports mean null."""
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            email_undeliverable={
                "kind": "permanent",
                "reason": "domain_not_found",
                "last_at": "2026-11-24T10:15:00Z",
                "reports": 1,
            },
        ),
    )
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["email_problem"] == {"reason": "domain_not_found", "at": "2026-11-24T10:15:00Z"}

    crm.answer("GET", "leads/2041", body=lead_detail(2041))
    plain = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert plain["email_problem"] is None


async def test_create_lead_with_a_missing_mail_domain_marks_the_email_field(
    web: Web, crm: CrmLeadsFake
) -> None:
    await web.login(["MANAGER"])
    crm.error(
        "POST",
        "leads",
        422,
        "validation_failed",
        reason="invalid_email",
        field="email",
        domain_missing=True,
    )
    response = await web.send(
        "POST", BASE, json={"source": "email", "name": "A", "email": "a@x.io"}
    )
    assert response.status_code == 422
    details = response.json()["details"]
    assert (details["reason"], details["fields"], details["domain_missing"]) == (
        "invalid_email",
        ["email"],
        True,
    )


async def test_card_shows_the_request_created_from_the_lead(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """КЛИЕНТ-1: после «Создать заявку» карточка лида знает свою заявку: номер и ход передачи."""
    await web.login(["DIRECTOR"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["request"] == {"deal": 79, "number": "ПР-2026-007", "transfer": "done"}

    crm.answer("GET", "deals", 200, [])
    empty = (await web.client.get(f"{BASE}/L-2041")).json()
    assert empty["request"] is None, "заявки нет — «Создать заявку» остаётся"

    crm.answer("GET", "deals", 503, {"code": "unavailable"})
    soft = (await web.client.get(f"{BASE}/L-2041")).json()
    assert soft["request"] is None, "CRM не ответила по сделкам — карточка открывается без заявки"


async def test_card_of_a_lead_handed_to_a_partner_names_the_company_and_skips_the_hint(
    web: Web, be: Backends, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """LEAD-CLOSE-2: исход «Передан партнёру» — компания и комментарий, ERP о пути не спрашивают."""
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            client_id=None,
            platform_status="handed_partner",
            stage="lost",
            email="x@y.example",
            handed_to_partner={"company_id": 77, "name": "Партнёр-Юг", "comment": "Их регион"},
        ),
    )
    route = _erp_hint(be, "application")
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/leads/{lead}", "get").json()
    assert card["handed_to_partner"] == {
        "company": "77",
        "name": "Партнёр-Юг",
        "comment": "Их регион",
    }
    assert card["status"] == "handed_partner", "исход, а не «Отказ»"
    assert card["partner_hint"] is None
    assert len(route.calls) == 0


async def test_list_row_of_a_handed_lead_shows_the_outcome_not_a_refusal(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """LEAD-CLOSE-2: в списке закрытый партнёру лид — `handed_partner`, а отказ остаётся `lost`."""
    crm.answer(
        "GET",
        "leads",
        body={
            "items": [
                lead(2041, platform_status="handed_partner", stage="lost"),
                lead(2042, platform_status="lost", stage="lost"),
            ],
            "total": 2,
        },
    )
    await web.login(["MANAGER"])
    rows = check(await web.client.get(f"{BASE}?view=closed"), "/crm/leads", "get").json()["items"]
    assert {r["lead"]: r["status"] for r in rows} == {"L-2041": "handed_partner", "L-2042": "lost"}


async def test_card_carries_the_clients_reply_choice_and_when_the_phone_was_asked(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    """КАН-4: «Куда ответить» — выбор клиента в форме; «просили номер» — след последней просьбы."""
    await web.login(["DIRECTOR"])
    plain = check(await web.client.get(f"{BASE}/l2041"), "/crm/leads/{lead}", "get").json()
    assert (plain["reply_to"], plain["phone_requested_at"]) == (None, None)

    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(2041, reply_to="telegram", phone_requested_at="2026-12-09T08:30:00Z"),
    )
    card = check(await web.client.get(f"{BASE}/l2041"), "/crm/leads/{lead}", "get").json()

    assert card["reply_to"] == "telegram"
    assert card["phone_requested_at"] == "2026-12-09T08:30:00Z"


async def test_row_flags_of_crm_reach_the_screen_untouched(web: Web, crm: CrmLeadsFake) -> None:
    """RESP-1: «Взять», «Разобрать» и «Создать заявку» строки — ответы CRM (`decide`); BFF их не
    считает, а лид без ведущего не даёт ни одной кнопки сам по себе."""
    crm.answer(
        "GET",
        "leads",
        body={
            "items": [
                {**lead(2041), "can_hand_over": True, "can_create_request": True},
                {**lead(2050), "can_hand_over": False, "can_create_request": False},
            ],
            "total": 2,
        },
    )
    await web.login(["DIRECTOR"])

    first, second = (await web.client.get(BASE)).json()["items"]

    assert (first["hand_over"], first["create_request"]) == (True, True)
    assert (second["hand_over"], second["create_request"]) == (False, False)
