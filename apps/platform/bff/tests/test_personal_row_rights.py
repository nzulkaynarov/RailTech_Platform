"""Права по личной строке (ACCESS-PERSON-WRITE, раунд 6): `/me` CRM отдаёт наборы с их матрицами
и `personal_access`; BFF считает доступ, поля и `require` по строке, а потребители «по роли»
(решающий / исполнитель, «из какой роли», `?role=`) берут набор в пределах строки."""

import json
from typing import Any

import httpx
import pytest
import respx

from app.api.capabilities import _reader
from app.capability_views import Person, RoleView, prepare
from app.capability_views import _from_roles as from_roles
from app.deps import Authed
from app.feeds.work_roles import EXECUTION_KINDS, executor_access, wants_work
from app.rbac import View
from app.session import SessionData, SessionPersonal, SessionRole
from tests.conftest import Web
from tests.roles import ref
from tests.test_admin_roles import CrmRoles
from tests.test_capabilities_api import eds  # noqa: F401
from tests.test_erp_stock import ORDER_ENCODED, STOCK, erp, order_detail  # noqa: F401


def data_of(**fields: Any) -> SessionData:
    """Сессия только с ролями и строкой (прочие поля тесту не нужны)."""
    return SessionData.model_construct(**fields)


RANK = {"read": 1, "full": 2}


def union(*roles: dict[str, Any]) -> dict[str, Any]:
    access: dict[str, str] = {}
    for role in roles:
        for key, level in role["access"].items():
            if RANK[level] > RANK.get(access.get(key, ""), 0):
                access[key] = level
    fields = sorted({f for role in roles for f in role["restricted_fields"]})
    return {"access": access, "restricted_fields": fields}


def lowered(drop_section: bool, drop_field: bool) -> dict[str, Any]:
    supply = ref("SUPPLY")
    return {
        "access": {
            k: v for k, v in supply["access"].items() if not (drop_section and k == "erp.stock")
        },
        "restricted_fields": [] if drop_field else list(supply["restricted_fields"]),
        "version": 4,
    }


async def test_a_row_without_the_stock_section_closes_it_though_the_set_gave_it(
    web: Web,
) -> None:
    supply = ref("SUPPLY")
    assert "erp.stock" in supply["access"]  # набор «Снабженец» раздел даёт
    web.be.profile["personal_access"] = lowered(True, False)
    await web.login([supply])
    assert (await web.client.get("/api/v1/erp/stock/orders")).status_code == 403


async def test_a_row_without_supplier_prices_cuts_them_though_the_set_gave_them(
    web: Web,
    erp: respx.MockRouter,  # noqa: F811
) -> None:
    supply = ref("SUPPLY")
    assert "supplier_prices" in supply["restricted_fields"]
    # цены открывает ещё и зона товаров: строка оставляет только склад на чтение, без зон и полей
    web.be.profile["personal_access"] = {
        "access": {"erp.stock": "read"},
        "restricted_fields": [],
        "version": 4,
    }
    await web.login([supply])
    erp.get(f"{STOCK}/orders/31/").mock(return_value=httpx.Response(200, json=order_detail()))
    card = await web.client.get(f"/api/v1/erp/stock/orders/{ORDER_ENCODED}")
    assert card.status_code == 200, card.text
    assert card.json()["total"] is None
    assert card.json()["rights"]["prices"] is False


def test_the_grant_reader_counts_by_the_row() -> None:
    supply = ref("SUPPLY")
    row = lowered(True, True)
    data = data_of(
        roles=[SessionRole.model_validate(supply)],
        personal=SessionPersonal.model_validate(row),
        is_owner=False,
    )
    reader = _reader(Authed(sid="s", data=data, service=None))  # type: ignore[arg-type]
    assert "erp.stock" not in reader.access
    assert "supplier_prices" not in reader.fields


async def test_the_row_fixes_access_fields_and_reader() -> None:
    supply = ref("SUPPLY")
    data = data_of(
        roles=[SessionRole.model_validate(supply)],
        personal=SessionPersonal(access={"crm.leads": "read"}, restricted_fields=[]),
    )
    view = View.of(data.effective_roles(), data.personal)
    assert view.access == {"crm.leads": "read"}
    assert list(view.fields) == []
    (role,) = data.effective_roles()
    assert role.access == {}  # набор — только в пределах строки: общих разделов нет
    assert list(role.restricted_fields) == []


@pytest.mark.parametrize(
    ("first", "second"), [("DIRECTOR", "MANAGER_ALL"), ("SUPPLY", "ACCOUNTANT")]
)
def test_execution_kinds_and_executor_access_do_not_change_for_an_unedited_row(
    first: str, second: str
) -> None:
    """Строка равна объединению наборов: виды исполнения и матрица исполнителя прежние."""
    a, b = ref(first), ref(second)
    roles = [SessionRole.model_validate(r) for r in (a, b)]
    row = SessionPersonal.model_validate(union(a, b))
    data = data_of(roles=roles, personal=row)
    before = View.of(roles)
    after = View.of(data.effective_roles(), data.personal)
    kinds = sorted(k for k in EXECUTION_KINDS if wants_work(before, k))  # type: ignore[arg-type]
    assert kinds == sorted(k for k in EXECUTION_KINDS if wants_work(after, k))  # type: ignore[arg-type]
    assert executor_access(before) == executor_access(after)
    assert before.access == after.access


async def test_a_raised_row_opens_a_section_no_set_gives(web: Web) -> None:
    """Ручное повышение через PUT действует: у «Снабженца» раздела `admin` нет, строка его даёт."""
    CrmRoles(web.be)  # список ролей CRM для `GET /admin/roles`
    supply = ref("SUPPLY")
    assert "admin" not in supply["access"]
    await web.login([supply])
    assert (await web.client.get("/api/v1/admin/roles")).status_code == 403
    web.be.profile["personal_access"] = {
        "access": {**supply["access"], "admin": "full"},
        "restricted_fields": list(supply["restricted_fields"]),
        "version": 5,
    }
    await web.client.post("/api/v1/auth/logout")
    await web.login([supply])
    assert (await web.client.get("/api/v1/admin/roles")).status_code == 200
    data = data_of(
        roles=[SessionRole.model_validate(supply)],
        personal=SessionPersonal.model_validate(web.be.profile["personal_access"]),
    )
    authed = Authed(sid="s", data=data, service=None)  # type: ignore[arg-type]
    assert authed.access["admin"] == "full"


async def test_me_follows_the_row_in_both_directions(web: Web) -> None:
    supply = ref("SUPPLY")
    assert "erp.stock" in supply["access"]
    assert "totals_only" not in supply["restricted_fields"]
    lowered = {
        "access": {k: v for k, v in supply["access"].items() if k != "erp.stock"},
        "restricted_fields": [],
        "version": 2,
    }
    web.be.profile["personal_access"] = lowered
    await web.login([supply])
    me = (await web.client.get("/api/v1/me")).json()
    assert "erp.stock" not in me["resources"]
    assert me["restricted_fields"] == []
    raised = {
        "access": {**supply["access"], "admin": "full"},
        "restricted_fields": [*supply["restricted_fields"], "totals_only"],
        "version": 3,
    }
    web.be.profile["personal_access"] = raised
    await web.client.post("/api/v1/auth/logout")
    await web.login([supply])
    me = (await web.client.get("/api/v1/me")).json()
    assert me["resources"]["admin"] == "full"
    assert "totals_only" in me["restricted_fields"]


def test_attribution_from_roles_stays_inside_the_row() -> None:
    """SUPPLY + ACCOUNTANT, в строке нет `eds.projects`: «Договор» — только от «Бухгалтера»."""
    a, b = ref("SUPPLY"), ref("ACCOUNTANT")

    def view(raw: dict[str, Any], role_id: int) -> RoleView:
        return RoleView(
            id=role_id,
            name=str(raw["code"]),
            system=True,
            code=raw["code"],
            access=dict(raw["access"]),
            restricted_fields=list(raw["restricted_fields"]),
        )

    sets = [view(a, 1), view(b, 2)]
    merged = union(a, b)
    row = RoleView(
        id=0,
        name="",
        system=False,
        code=None,
        access={k: v for k, v in merged["access"].items() if k != "eds.projects"},
        restricted_fields=merged["restricted_fields"],
    )
    whole = prepare(
        [Person("1", "x", "x", None, None, roles=sets, personal=None)]  # без строки: оба набора
    )[0]
    edited = prepare([Person("1", "x", "x", None, None, roles=sets, personal=row)])[0]
    assert [r.name for r in from_roles(whole, "contract")] == [a["code"], b["code"]]
    assert [r.name for r in from_roles(edited, "contract")] == [b["code"]]
    unedited_row = RoleView(
        id=0,
        name="",
        system=False,
        code=None,
        access=merged["access"],
        restricted_fields=merged["restricted_fields"],
    )
    same = prepare([Person("1", "x", "x", None, None, roles=sets, personal=unedited_row)])[0]
    for key in whole.states:  # строка равна объединению наборов: атрибуция прежняя
        assert [r.name for r in from_roles(same, key)] == [r.name for r in from_roles(whole, key)]


async def test_an_unreadable_row_closes_instead_of_falling_back_to_the_sets(web: Web) -> None:
    supply = ref("SUPPLY")
    web.be.profile["personal_access"] = {"access": "oops", "restricted_fields": None, "version": 1}
    await web.login([supply])
    assert (await web.client.get("/api/v1/erp/stock/orders")).status_code == 403
    me = (await web.client.get("/api/v1/me")).json()
    assert me["resources"] == {}
    assert me["restricted_fields"] == []


async def test_a_null_row_closes_everything(web: Web) -> None:
    """CRM без строки прав не даёт: BFF не даёт больше (`null` и нет поля — закрыто)."""
    from app.auth import personal_of

    assert personal_of({}) == SessionPersonal()
    assert personal_of({"personal_access": None}) == SessionPersonal()
    supply = ref("SUPPLY")
    web.be.profile["personal_access"] = None
    await web.login([supply])
    assert (await web.client.get("/api/v1/erp/stock/orders")).status_code == 403
    assert (await web.client.get("/api/v1/me")).json()["resources"] == {}


async def test_a_session_from_before_the_release_uses_the_sets_until_the_profile_refresh(
    web: Web,
) -> None:
    """Сессия без атрибута `personal` (создана до выкладки): по наборам, пока профиль не обновится;
    после обновления (кэш 60 с) — по строке."""
    supply = ref("SUPPLY")
    web.be.profile["personal_access"] = {
        "access": {"dashboard.queue": "read"},
        "restricted_fields": [],
        "version": 3,
    }
    await web.login([supply])
    key = next(k for k in web.redis.values if k.startswith("session:"))
    stored = json.loads(web.redis.values[key])
    assert stored["personal"] is not None
    stored.pop("personal")  # так выглядит сессия до выкладки
    web.redis.values[key] = json.dumps(stored)
    assert (await web.client.get("/api/v1/erp/stock/orders")).status_code != 403  # по наборам
    web.clock.t += 61  # профиль обновился
    assert (await web.client.get("/api/v1/erp/stock/orders")).status_code == 403  # по строке
