"""RESP-2: признак «служебная запись» в контракте учётных записей (событие, провижининг ERP)."""

import json
from pathlib import Path
from typing import Any

from app.bus.snapshots import user_fields
from app.integrations.erp_users import ProvisionPayload
from app.models.auth import User

DEFS = (
    Path(__file__).resolve().parents[5]
    / "packages"
    / "contracts"
    / "events"
    / "identity"
    / "_defs.v1.json"
)


def person(*, is_service: bool) -> User:
    return User(
        email="Service@Example.org",
        full_name="Служебный Вход",
        is_active=True,
        is_service=is_service,
        language="ru",
        platform_access=["crm", "erp"],
        erp_role_codes=[],
    )


def test_snapshot_carries_the_flag_both_ways() -> None:
    assert user_fields(person(is_service=True), [])["is_service"] is True
    assert user_fields(person(is_service=False), [])["is_service"] is False


def test_the_flag_is_part_of_the_published_user_schema() -> None:
    schema = json.loads(DEFS.read_text(encoding="utf-8"))
    assert schema["$defs"]["User"]["properties"]["is_service"] == {
        "type": "boolean",
        "description": schema["$defs"]["User"]["properties"]["is_service"]["description"],
    }
    assert (
        "is_service" not in schema["$defs"]["User"]["required"]
    )  # аддитивно: старый снимок остаётся верным


def test_provisioning_body_carries_the_flag_only_when_known() -> None:
    base = ProvisionPayload(1, "a@example.org", "A", "backoffice", ())
    assert "is_service" not in base.as_json()
    assert (
        ProvisionPayload(1, "a@example.org", "A", "backoffice", (), is_service=True).as_json()[
            "is_service"
        ]
        is True
    )


def test_a_view_flagged_service_makes_the_state_and_a_provision_for_a_user_with_erp() -> None:
    from types import SimpleNamespace

    from app.domain.erp_sync import sync_action
    from app.services.user_views import access_state_of

    def view(is_service: bool) -> Any:
        return SimpleNamespace(
            platform_access=["erp"],
            is_active=True,
            roles=["manager"],
            full_name="A",
            erp_role_codes=[],
            platform_role_ids=[],
            is_service=is_service,
            position_code=None,
            position=None,
        )

    before, after = access_state_of(view(False)), access_state_of(view(True))
    assert after.is_service is True
    assert sync_action(before, after) == "provision"
    assert sync_action(after, after) is None
