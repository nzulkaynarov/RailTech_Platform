"""Контрагенты (КОНТР-1, контракт BFF, тег `clients`): виды одной таблицы, страницы и счётчики.

CRM — на respx (`crm_leads_support`), ERP — на respx. Проверяется то, что делает BFF: виды считает
сервер (тип строки говорит ERP), страницы и порядок, один счёт для таблицы и счётчиков, дубль
«клиент и партнёр» схлопывается, очередь «Ждут решения» суммирует две очереди, доступ по разделам
(`crm.clients` — клиенты, `erp.stock` — партнёры; вид без права — 403 до источников).
"""

import httpx
import pytest

from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import ERP_URL
from tests.crm_leads_support import CrmLeadsFake

BASE = "/api/v1/crm/counterparties"
API = f"{ERP_URL}/api/v1"


def supplier(ident: int, name: str, tin: str, **over: object) -> dict[str, object]:
    return {
        "id": ident,
        "name": name,
        "tin": tin,
        "registration_number": "",
        "country": "Узбекистан",
        "country_id": 3,
        "currency": "USD",
        "is_manufacturer": False,
        "offers_count": 3,
        "expired_count": 0,
        "expiring_count": 0,
        "nearest_valid_until": None,
        **over,
    }


SUPPLIERS = [
    supplier(9, "ООО Поставщик Север", "300000777", expired_count=1),
    supplier(10, "ООО Закрытый", "300000888", do_not_work=True),
    # та же компания ERP, что у клиента 12 (501): в таблице одна строка
    supplier(501, "ООО Демо-Логистик", "000000001"),
]
ORGS = [
    {"id": 77, "name": "ООО Без Роли", "inn": "300000999", "roles": {"organization": True}},
    {"id": 78, "name": "ООО Клиент Вне CRM", "inn": None, "roles": {"client": True}},
]
ROLE_STATES = {
    "501": [{"role": "client", "state": "active", "kind": None}],
    "502": [
        {"role": "client", "state": "active", "kind": None},
        {"role": "partner", "state": "active", "kind": "supplier"},
    ],
}


@pytest.fixture(autouse=True)
def erp(be: Backends) -> None:
    r = be.router
    r.get(f"{API}/parties/organizations/logos/").mock(
        return_value=httpx.Response(200, json={"results": {"501": "a1b2c3d4e5"}})
    )
    r.get(f"{API}/parties/organizations/role-states/").mock(
        return_value=httpx.Response(200, json={"results": ROLE_STATES})
    )
    r.get(f"{API}/catalog/suppliers/").mock(
        return_value=httpx.Response(200, json={"results": SUPPLIERS, "count": len(SUPPLIERS)})
    )
    r.get(f"{API}/parties/organizations/").mock(
        return_value=httpx.Response(200, json={"results": ORGS})
    )
    r.get(f"{API}/catalog/partner-applications/").mock(
        return_value=httpx.Response(200, json={"items": [], "pending_count": 2})
    )
    r.get(f"{API}/finance/bank-changes/").mock(
        return_value=httpx.Response(200, json={"items": [], "pending_count": 3})
    )


@pytest.fixture
def crm(be: Backends) -> CrmLeadsFake:
    fake = CrmLeadsFake(be)
    fake.answer(
        "GET",
        "clients",
        200,
        [
            {**_client(13, "ИП Тихий"), "last_activity_at": None, "erp_company_id": None},
            _client(12, "ООО Демо-Логистик", 501),
            {**_client(14, "АО Свежий", 502), "last_activity_at": "2026-10-29T08:48:00Z"},
        ],
    )
    return fake


def _client(ident: int, name: str, company: int | None = None) -> dict[str, object]:
    from tests.crm_leads_support import client_item

    return client_item(ident, name=name, inn=f"00000001{ident}", erp_company_id=company)


def ids(response: httpx.Response) -> list[int]:
    return [i["id"] for i in response.json()["items"]]


async def test_all_is_one_table_with_clients_first_then_partners_then_roleless(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    response = check(await web.client.get(BASE), "/crm/counterparties", "get")

    body = response.json()
    # клиенты (недавно активные первыми), партнёры без клиента, компании без клиента CRM и без роли;
    # компания 501 — одна строка (клиент 12), у «Клиент вне CRM» роль есть, её таблица не добавляет
    assert ids(response) == [14, 12, 13, -9, -10, -77]
    assert (body["total"], body["page"], body["page_size"], body["view"]) == (6, 1, 25, "all")
    rows = {i["id"]: i for i in body["items"]}
    assert rows[14]["relation"] == "both"
    assert rows[12]["relation"] == "client"
    assert rows[12]["logo_url"] == "/api/v1/people/counterparties/501/logo?v=a1b2c3d4e5"
    assert rows[13]["relation"] == "client"
    assert rows[-9]["relation"] == "partner"
    assert rows[-9]["price_terms"] == {"expired_count": 1, "expiring_count": 0}
    assert rows[12]["price_terms"] is None
    assert rows[-77]["relation"] == "none"


async def test_views_are_filtered_by_the_server(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["DIRECTOR"])
    clients = await web.client.get(BASE, params={"view": "clients"})
    partners = await web.client.get(BASE, params={"view": "partners"})
    marked = await web.client.get(BASE, params={"view": "do_not_work"})

    assert ids(clients) == [14, 12, 13]
    assert ids(partners) == [14, -9, -10]
    assert ids(marked) == [-10]
    assert marked.json()["total"] == 1


async def test_pages_slice_the_same_order_and_report_the_total(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["DIRECTOR"])
    first = await web.client.get(BASE, params={"page_size": 4})
    second = await web.client.get(BASE, params={"page_size": 4, "page": 2})
    beyond = await web.client.get(BASE, params={"page_size": 4, "page": 3})

    assert ids(first) == [14, 12, 13, -9]
    assert ids(second) == [-10, -77]
    assert ids(beyond) == []
    assert {first.json()["total"], second.json()["total"], beyond.json()["total"]} == {6}
    assert (await web.client.get(BASE, params={"page_size": 101})).status_code == 422


async def test_search_goes_to_the_sources(web: Web, crm: CrmLeadsFake, be: Backends) -> None:
    await web.login(["DIRECTOR"])
    await web.client.get(BASE, params={"q": "  демо "})

    assert crm.params("GET", "clients") == {"q": "демо"}


async def test_test_view_asks_sources_for_test_companies_only(web: Web, crm: CrmLeadsFake) -> None:
    await web.login(["DIRECTOR"])
    await web.client.get(BASE, params={"view": "test"})

    assert crm.params("GET", "clients") == {"test": "only"}


async def test_counts_follow_the_table_rule_and_sum_both_queues(
    web: Web, crm: CrmLeadsFake, check: ContractChecker
) -> None:
    await web.login(["DIRECTOR"])
    counts = check(await web.client.get(f"{BASE}/counts"), "/crm/counterparties/counts", "get")

    body = counts.json()
    for view in ("all", "clients", "partners", "do_not_work"):
        listed = await web.client.get(BASE, params={"view": view})
        assert body[view] == listed.json()["total"], view
    assert body["waiting"] == 5  # 2 заявки партнёров + 3 смены реквизитов


async def test_partner_only_role_sees_partners_and_never_reaches_crm(
    web: Web, crm: CrmLeadsFake
) -> None:
    await web.login(["SUPPLY"])  # раздел `erp.stock`, клиентов CRM нет
    assert (await web.client.get(BASE)).status_code == 403
    assert (await web.client.get(BASE, params={"view": "clients"})).status_code == 403
    partners = await web.client.get(BASE, params={"view": "partners"})
    counts = await web.client.get(f"{BASE}/counts")

    assert partners.status_code == 200
    assert ids(partners) == [-9, -10, -501]  # без клиентов CRM компания 501 — партнёр
    body = counts.json()
    assert (body["all"], body["clients"]) == (None, None)
    assert (body["partners"], body["do_not_work"]) == (3, 1)
    assert crm.calls == []


async def test_without_clients_and_partners_sections_it_is_forbidden_before_sources(
    web: Web, crm: CrmLeadsFake
) -> None:
    await web.login(["ADMIN"])

    assert (await web.client.get(BASE)).status_code == 403
    assert (await web.client.get(f"{BASE}/counts")).status_code == 403
    assert crm.calls == []


async def test_a_dead_extra_source_does_not_empty_the_table_of_a_client_reader(
    web: Web, crm: CrmLeadsFake, be: Backends
) -> None:
    await web.login(["ENGINEER"])  # клиенты и каталог есть
    be.router.get(f"{API}/parties/organizations/").mock(return_value=httpx.Response(503))
    response = await web.client.get(BASE)

    assert response.status_code == 200
    assert ids(response) == [14, 12, 13, -9, -10]  # roleless -77 dropped
