"""«Сделать клиентом», «Принято к сведению», потеря рабочей роли (аудит 2026-10-12)."""

import pytest

from app.domain.lead_access import loses_work_role, may_acknowledge, may_make_customer


@pytest.mark.parametrize(
    ("stage", "allowed"),
    [("won", True), ("customer", True), ("in_progress", False), ("lost", False)],
)
def test_may_make_customer(stage: str, allowed: bool) -> None:
    assert may_make_customer(stage=stage) is allowed


def test_may_make_customer_erp_mode() -> None:
    from app.domain.backoffice import BackofficeMode

    assert may_make_customer(stage="in_progress", mode=BackofficeMode.ERP)
    assert not may_make_customer(stage="lost", mode=BackofficeMode.ERP)


@pytest.mark.parametrize(
    ("priority", "status", "allowed"),
    [
        ("info", "open", True),
        ("info", "snoozed", True),
        ("info", "taken", False),
        ("info", "closed", False),
        ("warm", "open", False),
        ("hot", "open", False),
    ],
)
def test_may_acknowledge(priority: str, status: str, allowed: bool) -> None:
    assert may_acknowledge(priority=priority, status=status) is allowed


@pytest.mark.parametrize(
    ("before", "after", "loses"),
    [
        (["manager"], ["viewer"], True),
        (["admin"], ["viewer"], True),
        (["admin", "manager"], ["manager"], False),
        (["manager"], ["admin"], False),
        (["viewer"], ["viewer"], False),
    ],
)
def test_loses_work_role(before: list[str], after: list[str], loses: bool) -> None:
    assert loses_work_role(before, after) is loses
