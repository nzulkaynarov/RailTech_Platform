"""Назначение ответственным за зону не выше своего уровня (ADR-0033 п. 6, ACCESS-ZONES-SIGNING).

Назначающий без пометки владельца держит все разделы зоны не ниже чтения; иначе 403
`grant_exceeds_own` (тот же формат, что у выдачи ролей). Владелец назначает любого.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.repositories import platform_roles as prepo
from app.security.audit import Actor
from app.services.user_views import UserPatch
from app.services.users import UserService
from tests.integration.crm_helpers import login, make_user

pytestmark = pytest.mark.integration
ZONES = "/api/v1/responsibility-zones"
ZONE = {
    "code": "quality",
    "name": {"ru": "Качество", "uz": "Sifat", "en": "Quality"},
    "description": {"ru": "", "uz": "", "en": ""},
    "sections": ["crm.clients", "erp.stock"],
}
# Назначает людей (company.settings), видит реестр, но раздела erp.stock у него нет.
ASSIGNER = {"company.settings": "full", "admin": "read", "crm.clients": "read"}


@pytest.fixture
def client(
    sessions: async_sessionmaker[AsyncSession], live_settings: Settings
) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings)) as test_client:
        yield test_client


async def _person(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
    email: str,
    *,
    code: str | None = None,
    access: dict[str, str] | None = None,
    admin: dict[str, str] | None = None,
) -> tuple[int, dict[str, str]]:
    account, password = await make_user(sessions, email, ["viewer"])
    if access is not None:
        assert admin is not None
        made = client.post(
            "/api/v1/platform-roles",
            json={"name": f"Набор {email}", "access": access},
            headers=admin,
        )
        assert made.status_code in (200, 201), made.text
        # выдача через API: он же перечитывает политики доступа
        given = client.patch(
            f"/api/v1/users/{account.id}",
            json={"platform_role_ids": [made.json()["id"]]},
            headers=admin,
        )
        assert given.status_code == 200, given.text
    else:
        async with sessions() as session:
            role_ids = [r.id for r in await prepo.by_codes(session, [code or "ADMIN"])]
        await UserService(sessions).update(
            Actor.system(), account.id, UserPatch(platform_role_ids=role_ids)
        )
    return account.id, login(client, account.email, password)


async def _stand(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> tuple[dict[str, str], int, int]:
    """Владелец платформы и заведённая им зона: (заголовки владельца, его id, id зоны)."""
    owner_id, owner = await _person(client, sessions, "zxowner@railtech.uz")
    created = client.post(ZONES, json=ZONE, headers=owner)
    assert created.status_code == 201, created.text
    return owner, owner_id, int(created.json()["id"])


async def test_assigning_without_the_zone_sections_is_refused_for_self_and_others(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    owner, _, zid = await _stand(client, sessions)
    me_id, me = await _person(client, sessions, "zxa1@railtech.uz", access=ASSIGNER, admin=owner)
    other_id, _ = await _person(client, sessions, "zxb1@railtech.uz", access=ASSIGNER, admin=owner)
    for target in (me_id, other_id):  # себя и другого — одно правило
        for field in ("responsible_user_id", "deputy_user_id", "curator_user_id"):
            denied = client.patch(f"{ZONES}/{zid}", json={field: target}, headers=me)
            assert denied.status_code == 403, denied.text
            body = denied.json()
            assert body["code"] == "grant_exceeds_own"
            assert body["details"]["sections"] == ["erp.stock"]
    zone = client.get(f"{ZONES}/{zid}", headers=owner).json()
    assert [zone[k] for k in ("responsible", "deputy", "curator")] == [None, None, None]


async def test_assigning_within_own_sections_and_clearing_are_allowed(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    owner, _, zid = await _stand(client, sessions)
    full = {**ASSIGNER, "erp.stock": "read"}
    me_id, me = await _person(client, sessions, "zxa1@railtech.uz", access=full, admin=owner)
    ok = client.patch(f"{ZONES}/{zid}", json={"responsible_user_id": me_id}, headers=me)
    assert ok.status_code == 200, ok.text
    assert ok.json()["responsible"]["id"] == me_id
    # правка основания без нового человека и снятие ответственного проверки уровня не требуют
    _, narrow = await _person(client, sessions, "zxc1@railtech.uz", access=ASSIGNER, admin=owner)
    assert (
        client.patch(f"{ZONES}/{zid}", json={"basis": "приказ"}, headers=narrow).status_code == 200
    )
    cleared = client.patch(f"{ZONES}/{zid}", json={"responsible_user_id": None}, headers=narrow)
    assert cleared.status_code == 200, cleared.text


async def test_the_platform_owner_assigns_anyone(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    owner, owner_id, zid = await _stand(client, sessions)
    other_id, _ = await _person(client, sessions, "zxb1@railtech.uz", access=ASSIGNER, admin=owner)
    for target in (owner_id, other_id):
        ok = client.patch(f"{ZONES}/{zid}", json={"responsible_user_id": target}, headers=owner)
        assert ok.status_code == 200, ok.text


async def test_a_lead_zone_needs_full_leads_not_only_reading(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Держатель лидовой зоны передаёт чужих лидов (LID-4): одного чтения `crm.leads` мало."""
    owner, _, _ = await _stand(client, sessions)
    lead = {
        **ZONE,
        "code": "first_contact",
        "sections": ["crm.leads.triage", "crm.leads", "crm.mail"],
    }
    created = client.post(ZONES, json=lead, headers=owner)
    assert created.status_code == 201, created.text
    lead_zone = created.json()["id"]
    base = {"company.settings": "full", "admin": "read", "crm.leads.triage": "full"}
    reader_id, reader = await _person(
        client,
        sessions,
        "zxr1@railtech.uz",
        access={**base, "crm.leads": "read", "crm.mail": "read"},
        admin=owner,
    )
    denied = client.patch(
        f"{ZONES}/{lead_zone}", json={"responsible_user_id": reader_id}, headers=reader
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["details"]["sections"] == ["crm.leads"]
    assert denied.json()["details"]["levels"] == {"crm.leads": "full"}
    full_id, full = await _person(
        client,
        sessions,
        "zxf1@railtech.uz",
        access={**base, "crm.leads": "full", "crm.mail": "read"},
        admin=owner,
    )
    ok = client.patch(f"{ZONES}/{lead_zone}", json={"responsible_user_id": full_id}, headers=full)
    assert ok.status_code == 200, ok.text


async def test_extending_the_term_of_an_assignment_goes_through_the_same_rule(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Истёкший ответственный не продлевает себе срок: продление возвращает права держателя."""
    owner, _, zid = await _stand(client, sessions)
    narrow_id, narrow = await _person(
        client, sessions, "zxn1@railtech.uz", access=ASSIGNER, admin=owner
    )
    expired = {
        "responsible_user_id": narrow_id,
        "valid_from": "2019-06-01",
        "valid_to": "2020-01-01",
    }
    assert client.patch(f"{ZONES}/{zid}", json=expired, headers=owner).status_code == 200
    url = f"{ZONES}/{zid}"
    widening = ({"valid_to": None}, {"valid_to": "2030-01-01"}, {"valid_from": None})
    for patch in (*widening, {"valid_from": "2019-01-01"}):
        refused = client.patch(url, json=patch, headers=narrow)
        assert refused.status_code == 403, (patch, refused.text)
        assert refused.json()["code"] == "grant_exceeds_own"
    # сужение срока и правка основания — можно
    assert client.patch(url, json={"valid_to": "2019-12-01"}, headers=narrow).status_code == 200
    assert client.patch(url, json={"basis": "приказ"}, headers=narrow).status_code == 200
    # тот, у кого разделы зоны есть, и владелец продлевают
    _, full = await _person(
        client, sessions, "zxu1@railtech.uz", access={**ASSIGNER, "erp.stock": "read"}, admin=owner
    )
    assert client.patch(url, json={"valid_to": None}, headers=full).status_code == 200
    assert client.patch(url, json={"valid_to": "2020-01-01"}, headers=owner).status_code == 200
    assert client.patch(url, json={"valid_to": None}, headers=owner).status_code == 200


async def test_switching_a_zone_back_on_goes_through_the_same_limit(
    client: TestClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    owner, _, zone_id = await _stand(client, sessions)
    holder_id, _ = await _person(client, sessions, "zxholder@railtech.uz", code="tpl:MANAGER")
    _, assigner = await _person(
        client,
        sessions,
        "zxadmin@railtech.uz",
        access={**ASSIGNER, "admin": "full"},
        admin=owner,
    )
    url = f"{ZONES}/{zone_id}"
    assigned = client.patch(url, json={"responsible_user_id": holder_id}, headers=owner)
    assert assigned.status_code == 200, assigned.text
    assert client.post(f"{url}/deactivate", headers=owner).status_code == 200

    denied = client.post(f"{url}/activate", headers=assigner)
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "grant_exceeds_own"
    assert client.post(f"{url}/activate", headers=owner).status_code == 200
