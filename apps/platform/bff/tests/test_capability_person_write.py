"""Запись возможностей одному человеку (ACCESS-PERSON-WRITE): `PUT /admin/users/{id}/capabilities`,
`POST …/preview` и признаки «правится» и «максимальный уровень» в карточке.

CRM — на respx. Матрицу строят из дельты к личной строке человека, а не пересборкой из уровней;
«вместе с этим изменится» равно фактической разнице; отказы CRM переводятся в коды контракта.
"""

import json
from typing import Any

import httpx
import pytest

from app.capability_write import ROWS, apply_changes, project, requirement, settable_levels
from tests.backends import Backends
from tests.conftest import ContractChecker, Web
from tests.consts import CRM_URL
from tests.roles import ref
from tests.test_admin_users import ADMIN_ID, crm_user, with_refs
from tests.test_capabilities_api import CODES, crm_role, eds  # noqa: F401

pytestmark = pytest.mark.usefixtures("eds")
PERSON = 11
# Ручная правка: раздел вне словаря возможностей, который пересборка из уровней потеряла бы.
EXTRA = {"chats.internal": "full"}


def personal(access: dict[str, str], fields: list[str], version: int = 3) -> dict[str, Any]:
    return {"access": access, "restricted_fields": fields, "version": version}


class Crm:
    def __init__(self, be: Backends, users: dict[int, dict[str, Any]]) -> None:
        self.users = users
        self.puts: list[httpx.Request] = []
        self.put_response: httpx.Response | None = None
        be.router.get(f"{CRM_URL}/api/v1/users").mock(
            side_effect=lambda r: httpx.Response(
                200, json=[with_refs(u) for u in self.users.values()]
            )
        )
        be.router.get(f"{CRM_URL}/api/v1/platform-roles").mock(
            side_effect=lambda r: httpx.Response(200, json=[crm_role(c) for c in CODES])
        )
        be.router.get(f"{CRM_URL}/api/v1/responsibility-zones").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        be.router.put(url__regex=rf"{CRM_URL}/api/v1/users/\d+/access").mock(side_effect=self._put)

    def _put(self, request: httpx.Request) -> httpx.Response:
        self.puts.append(request)
        if self.put_response is not None:
            return self.put_response
        body = json.loads(request.content)
        user_id = int(request.url.path.split("/")[-2])
        own = self.users[user_id].get("personal_access")
        current = own["version"] if own else 0  # строки нет — как CRM: версия 0 заводит её
        if body["version"] != current:  # как CRM: чужая версия — 409 с текущей
            detail = {
                "code": "access_version_conflict",
                "message": "x",
                "details": {"current": current},
            }
            return httpx.Response(409, json=detail)
        self.users[user_id]["personal_access"] = personal(
            body["access"], body["restricted_fields"], body["version"] + 1
        )
        return httpx.Response(200, json={"user_id": user_id, **body})


@pytest.fixture
def crm(be: Backends) -> Crm:
    manager = ref("MANAGER")
    users = {
        ADMIN_ID: crm_user(ADMIN_ID, "Иван Тестов", ("ADMIN",)),
        PERSON: crm_user(
            PERSON,
            "Анна Демова",
            ("MANAGER",),
            personal_access=personal(
                {**manager["access"], **EXTRA}, list(manager["restricted_fields"])
            ),
        ),
        12: crm_user(
            12,
            "Борис Без Строки",
            ("MANAGER",),
            derived_access={
                "access": dict(manager["access"]),
                "restricted_fields": list(manager["restricted_fields"]),
                "version": 0,
            },
            derived_adds=["files_upload", "people_read"],
        ),
        13: crm_user(13, "Вера Без Данных", ("MANAGER",)),
        14: crm_user(14, "Глеб Админ", ("MANAGER",), derived_access_refusal="admin"),
        15: crm_user(15, "Дина Роли Эрп", ("MANAGER",), derived_access_refusal="erp_roles"),
    }
    return Crm(be, users)


def rows(card: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["key"]: r for g in card["groups"] for r in g["rows"]}


async def test_card_carries_version_and_grant_hints_for_the_owner(
    web: Web,
    crm: Crm,
    check: ContractChecker,
) -> None:
    await web.login(["ADMIN"])
    response = await web.client.get(f"/api/v1/admin/users/{PERSON}/capabilities")
    assert response.status_code == 200, response.text
    check(response, "/admin/users/{id}/capabilities", "get")
    body = response.json()
    assert body["version"] == 3
    by_key = rows(body)
    assert by_key["leads"]["editable"] is True
    assert by_key["leads"]["max_level"] == "work"
    assert by_key["exceptional"]["editable"] is False  # только владельцу
    assert by_key["exceptional"]["max_level"] == "none"
    derived = [k for k, spec in ROWS.items() if spec["readonly"] == "derived"]
    assert derived
    assert all(by_key[k]["editable"] is False for k in derived)  # производная строка


async def test_the_card_follows_the_personal_row_not_the_sets(
    web: Web,
    crm: Crm,
) -> None:
    crm.users[PERSON]["personal_access"] = personal({}, [])
    await web.login(["ADMIN"])
    body = (await web.client.get(f"/api/v1/admin/users/{PERSON}/capabilities")).json()
    assert rows(body)["leads"]["level"] == "none"
    assert rows(body)["leads"]["from_roles"] == []  # набор давал, но личная строка уже нет


async def test_a_non_owner_sees_only_levels_he_can_give(web: Web, crm: Crm) -> None:
    await web.login(["DIRECTOR"])
    body = (await web.client.get(f"/api/v1/admin/users/{PERSON}/capabilities")).json()
    director = ref("DIRECTOR")
    have = {k: {"read": 1, "full": 2}[v] for k, v in director["access"].items()}
    gaps = 0
    for key, row in rows(body).items():
        if not row["editable"]:
            continue
        levels = settable_levels(key)
        top = levels.index(row["max_level"])
        for index, level in enumerate(levels):
            sections, fields = requirement(key, level)
            covered = all(have.get(s, 0) >= {"read": 1, "full": 2}[n] for s, n in sections.items())
            covered = covered and fields <= set(director["restricted_fields"])
            assert covered == (index <= top), (key, level)
        gaps += top < len(levels) - 1
    assert gaps, "у директора есть уровни, которые он выдать не может"


async def _as_owner(web: Web) -> httpx.Response:
    await web.login(["ADMIN"])
    return await web.client.get(f"/api/v1/admin/users/{PERSON}/capabilities")


async def test_preview_announces_exactly_the_actual_delta(
    web: Web,
    crm: Crm,
) -> None:
    await web.login(["ADMIN"])
    levels = {"leads": "none"}
    response = await web.send(
        "POST", f"/api/v1/admin/users/{PERSON}/capabilities/preview", json={"levels": levels}
    )
    assert response.status_code == 200, response.text
    announced = response.json()
    old = crm.users[PERSON]["personal_access"]
    new_access, new_fields = apply_changes(old["access"], old["restricted_fields"], levels)
    before, after = (
        project(old["access"], old["restricted_fields"]),
        project(new_access, new_fields),
    )
    actual = {
        k
        for k in after
        if (after[k].level, after[k].partial) != (before[k].level, before[k].partial)
    }
    assert {e["key"] for e in announced["together"]} | set(levels) == actual
    assert announced["reached"] == {"leads": after["leads"].level}
    assert announced["raises"] is False
    assert crm.puts == []  # предпросмотр ничего не пишет


async def test_preview_says_a_raise_needs_a_fresh_code(
    web: Web,
    crm: Crm,
) -> None:
    await web.login(["ADMIN"])
    response = await web.send(
        "POST",
        f"/api/v1/admin/users/{PERSON}/capabilities/preview",
        json={"levels": {"staff": "work"}},
    )
    assert response.json()["raises"] is True


async def test_write_sends_the_delta_to_the_personal_row_and_keeps_what_is_outside(
    web: Web,
    crm: Crm,
    check: ContractChecker,
) -> None:
    await web.login(["ADMIN"])
    old = crm.users[PERSON]["personal_access"]
    levels = {"leads": "view"}
    response = await web.send(
        "PUT", f"/api/v1/admin/users/{PERSON}/capabilities", json={"version": 3, "levels": levels}
    )
    assert response.status_code == 200, response.text
    check(response, "/admin/users/{id}/capabilities", "put")
    (sent,) = crm.puts
    body = json.loads(sent.content)
    expected_access, expected_fields = apply_changes(
        old["access"], old["restricted_fields"], levels
    )
    assert body == {"access": expected_access, "restricted_fields": expected_fields, "version": 3}
    assert body["access"]["chats.internal"] == "full"  # раздел вне словаря не потерян
    assert response.json()["version"] == 4


async def test_write_passes_the_step_up_token_and_translates_crm_refusals(
    web: Web,
    crm: Crm,
) -> None:
    await web.login(["ADMIN"])
    url = f"/api/v1/admin/users/{PERSON}/capabilities"

    async def put(levels: dict[str, str]) -> httpx.Response:
        headers = {"X-CSRF-Token": web.csrf, "X-Step-Up-Token": "fresh"}
        version = crm.users[PERSON]["personal_access"]["version"]
        return await web.client.put(
            url, json={"version": version, "levels": levels}, headers=headers
        )

    assert (await put({"leads": "view"})).status_code == 200
    assert crm.puts[-1].headers["X-Step-Up-Token"] == "fresh"

    crm.put_response = httpx.Response(
        409, json={"code": "access_version_conflict", "message": "x", "details": {"current": 5}}
    )
    stale = await put({"leads": "view"})
    assert stale.status_code == 409
    assert stale.json()["code"] == "CONFLICT"
    assert stale.json()["details"]["reason"] == "access_version_conflict"
    assert stale.json()["details"]["current_version"] == 5

    crm.put_response = httpx.Response(
        403,
        json={
            "code": "grant_exceeds_own",
            "message": "x",
            "details": {
                "sections": ["crm.clients"],
                "fields": [],
                "levels": {"crm.clients": "full"},
            },
        },
    )
    denied = await put({"clients": "work"})
    assert denied.status_code == 403
    assert denied.json()["details"]["reason"] == "grant_exceeds_own"
    assert denied.json()["details"]["sections"] == ["crm.clients"]

    crm.put_response = httpx.Response(
        409, json={"code": "last_admin", "message": "x", "details": {}}
    )
    assert (await put({"leads": "none"})).json()["code"] == "LAST_ADMIN"


async def test_a_level_a_row_cannot_have_is_refused_and_nothing_derivable_is_a_conflict(
    web: Web,
    crm: Crm,
) -> None:
    await web.login(["ADMIN"])
    bad = await web.send(
        "PUT",
        f"/api/v1/admin/users/{PERSON}/capabilities",
        json={"version": 3, "levels": {"exceptional": "decide"}},
    )
    assert bad.status_code == 422
    none = await web.send(
        "PUT",
        "/api/v1/admin/users/13/capabilities",
        json={"version": 0, "levels": {"leads": "view"}},
    )
    assert none.status_code == 409
    assert none.json()["details"]["reason"] == "access_not_materialized"
    assert crm.puts == []


async def test_a_person_without_a_row_is_edited_from_the_derived_matrix_at_version_zero(
    web: Web,
    crm: Crm,
    check: ContractChecker,
) -> None:
    await web.login(["ADMIN"])
    card = await web.client.get("/api/v1/admin/users/12/capabilities")
    assert card.status_code == 200, card.text
    assert card.json()["version"] == 0
    assert card.json()["access_adds"] == [
        "files_upload",
        "people_read",
    ]  # что добавит первая запись
    assert rows(card.json())["leads"]["level"] == "work"  # права по базовой роли видны до записи
    response = await web.send(
        "PUT",
        "/api/v1/admin/users/12/capabilities",
        json={"version": 0, "levels": {"leads": "view"}},
    )
    assert response.status_code == 200, response.text
    check(response, "/admin/users/{id}/capabilities", "put")
    (sent,) = crm.puts
    assert json.loads(sent.content)["version"] == 0
    assert response.json()["version"] == 1  # строка заведена
    assert rows(response.json())["leads"]["level"] == "view"


async def test_write_needs_csrf_and_the_admin_section(web: Web, crm: Crm) -> None:
    await web.login(["ADMIN"])
    url = f"/api/v1/admin/users/{PERSON}/capabilities"
    denied = await web.send("PUT", url, json={"version": 3, "levels": {}}, csrf="x")
    assert denied.json()["code"] == "CSRF_FAILED"
    await web.login(["MANAGER"])
    forbidden = await web.send("PUT", url, json={"version": 3, "levels": {}})
    assert forbidden.status_code == 403


async def test_preview_matches_a_hand_written_expectation(web: Web, crm: Crm) -> None:
    """Ожидание записано руками, не теми же `apply_changes` и `project`, что и код: «Заявки на
    лид» (leads) = none снимает у менеджера бота (раздел только на просмотр) и больше ничего."""
    await web.login(["ADMIN"])
    response = await web.send(
        "POST",
        f"/api/v1/admin/users/{PERSON}/capabilities/preview",
        json={"levels": {"leads": "none"}},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "reached": {"leads": "none"},
        "together": [
            {
                "key": "bot",
                "before": "view",
                "after": "none",
                "partial_before": False,
                "partial_after": False,
            }
        ],
        "raises": False,
        "warnings": [],
    }


@pytest.mark.parametrize("sent", [2, 4])
async def test_write_with_a_version_other_than_the_card_is_a_conflict(
    web: Web, crm: Crm, sent: int
) -> None:
    """Версия «назад» и «вперёд»: CRM получает заведомо чужую версию и ничего не пишет."""
    await web.login(["ADMIN"])
    response = await web.send(
        "PUT",
        f"/api/v1/admin/users/{PERSON}/capabilities",
        json={"version": sent, "levels": {"leads": "view"}},
    )
    assert response.status_code == 409
    assert response.json()["details"]["reason"] == "access_version_conflict"
    assert response.json()["details"]["current_version"] == 3
    assert json.loads(crm.puts[-1].content)["version"] != sent
    assert crm.users[PERSON]["personal_access"]["version"] == 3  # ничего не записано


async def test_the_right_is_refused_before_the_stale_version(web: Web, crm: Crm) -> None:
    await web.login(["ADMIN"])
    crm.put_response = httpx.Response(
        403,
        json={
            "code": "grant_exceeds_own",
            "message": "x",
            "details": {"sections": ["crm.clients"]},
        },
    )
    response = await web.send(
        "PUT",
        f"/api/v1/admin/users/{PERSON}/capabilities",
        json={"version": 9, "levels": {"leads": "view"}},
    )
    assert response.status_code == 403


@pytest.mark.parametrize(("user_id", "kind"), [(14, "admin"), (15, "erp_roles")])
async def test_a_person_whose_rights_a_row_would_take_away_is_explained_not_edited(
    web: Web, crm: Crm, check: ContractChecker, user_id: int, kind: str
) -> None:
    await web.login(["ADMIN"])
    card = await web.client.get(f"/api/v1/admin/users/{user_id}/capabilities")
    assert card.status_code == 200, card.text
    check(card, "/admin/users/{id}/capabilities", "get")
    assert card.json()["access_refusal"] == kind
    assert "version" not in card.json()
    path = f"/api/v1/admin/users/{user_id}/capabilities"
    for suffix, body in (
        ("", {"version": 0, "levels": {"leads": "view"}}),
        ("/preview", {"levels": {"leads": "view"}}),
    ):
        sent = await web.send("PUT" if not suffix else "POST", path + suffix, json=body)
        assert sent.status_code == 409, sent.text
        assert sent.json()["details"]["reason"] == "access_not_derivable"
        assert sent.json()["details"]["kind"] == kind
    assert crm.puts == []


async def test_the_crm_refusal_access_not_derivable_is_passed_on(web: Web, crm: Crm) -> None:
    await web.login(["ADMIN"])
    crm.put_response = httpx.Response(
        409,
        json={
            "code": "access_not_derivable",
            "message": "x",
            "details": {"reason": "erp_roles"},
        },
    )
    sent = await web.send(
        "PUT",
        "/api/v1/admin/users/12/capabilities",
        json={"version": 0, "levels": {"leads": "view"}},
    )
    assert sent.status_code == 409, sent.text
    assert sent.json()["details"]["reason"] == "access_not_derivable"
    assert sent.json()["details"]["kind"] == "erp_roles"


async def test_the_catalog_scope_flag_is_shown_set_and_is_never_a_raise(
    web: Web,
    crm: Crm,
    check: ContractChecker,
) -> None:
    """ACCESS-CATALOG-SCOPE: отметка «свои карточки» стоит в строке «Каталог»,
    ограничивает (кода второго фактора не просит) и записывается в личную строку как поле."""
    await web.login(["ADMIN"])
    card = (await web.client.get(f"/api/v1/admin/users/{PERSON}/capabilities")).json()
    (flag,) = rows(card)["catalog"]["flags"]
    assert flag["field"] == "catalog_own_only"
    assert flag["on"] is False
    assert "flags" not in rows(card)["leads"]

    preview = await web.send(
        "POST",
        f"/api/v1/admin/users/{PERSON}/capabilities/preview",
        json={"flags": {"catalog_own_only": True}},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["raises"] is False

    saved = await web.send(
        "PUT",
        f"/api/v1/admin/users/{PERSON}/capabilities",
        json={"version": 3, "flags": {"catalog_own_only": True}},
    )
    assert saved.status_code == 200, saved.text
    assert "catalog_own_only" in json.loads(crm.puts[-1].content)["restricted_fields"]
    again = (await web.client.get(f"/api/v1/admin/users/{PERSON}/capabilities")).json()
    assert rows(again)["catalog"]["flags"][0]["on"] is True

    lift = await web.send(
        "POST",
        f"/api/v1/admin/users/{PERSON}/capabilities/preview",
        json={"flags": {"catalog_own_only": False}},
    )
    assert lift.status_code == 200, lift.text
    assert lift.json()["raises"] is True  # снять отметку — расширить доступ: нужен второй фактор

    off = await web.send(
        "PUT",
        f"/api/v1/admin/users/{PERSON}/capabilities",
        json={"version": 4, "flags": {"catalog_own_only": False}},
    )
    assert off.status_code == 200
    assert "catalog_own_only" not in json.loads(crm.puts[-1].content)["restricted_fields"]


async def test_a_person_without_a_row_has_the_flag_off(web: Web, crm: Crm) -> None:
    await web.login(["ADMIN"])
    card = (await web.client.get("/api/v1/admin/users/12/capabilities")).json()
    assert rows(card)["catalog"]["flags"][0]["on"] is False


@pytest.mark.parametrize(
    ("section", "level", "lifts"),
    [
        ("erp.stock", "read", True),
        ("erp.calc", "full", True),
        ("erp.calc.goods", "full", True),
        ("erp.calc.services", "full", True),
        ("eds.inbox.register", "full", True),
        ("crm.leads", "read", False),
    ],
)
def test_lifting_the_catalog_mark_raises_only_where_the_matrix_grants_catalog_read(
    section: str, level: str, lifts: bool
) -> None:
    """Те же случаи — в CRM (`test_grant_limit_domain`): BFF и CRM должны совпадать."""
    from app.capability_write import raises_access

    held = ({section: level}, ["catalog_own_only"])
    assert raises_access(held, ({section: level}, [])) is lifts
