"""Сверка личных строк (ДОСТ-2): расхождение системного набора с каталогом ловится."""

from app.cli.verify_personal_rows import catalog_drift
from tests.platform_role_data import make_role


def test_a_system_row_equal_to_the_catalog_is_fine_and_a_changed_one_is_reported() -> None:
    admin = make_role("ADMIN")
    assert catalog_drift([admin, make_role("DIRECTOR")]) == []

    admin.access = {**admin.access, "eds.payments": "full"}
    assert catalog_drift([admin]) == ["system role ADMIN differs from the catalog"]
