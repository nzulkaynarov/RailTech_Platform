"""Матрица из базовых ролей CRM не отнимает прав (ACCESS-PERSON-ROW).

У личной строки базовые роли CRM права уже не дают (`Principal.rbac_roles`), поэтому заведённая
строка обязана покрывать всё, что у человека было: права CRM (casbin), ERP и EDS до — подмножество
прав после. Образец сравнения — `Rbac.from_rules` по сидам политик.
"""

from pathlib import Path

import pytest

from app.domain.erp_permissions import erp_access
from app.domain.platform_roles import (
    BaseRolesNotExpressibleError,
    crm_policies,
    eds_permissions_for,
    eds_permissions_of,
    erp_permissions_for,
    matrix_from_base_roles,
    role_subject,
)
from app.security.rbac import Rbac, read_seed

CASBIN = Path(__file__).resolve().parents[3] / ".." / "infra" / "casbin"


def _granted(rbac: Rbac, roles: tuple[str, ...], ids: list[int] | None = None) -> set[str]:
    perms = rbac.permissions(roles, ids) if ids else rbac.permissions(roles)
    return {f"{res}:{act}" for res, acts in perms.items() for act, ok in acts.items() if ok}


def _rbac(access: dict[str, str], pid: int) -> Rbac:
    seed = read_seed(CASBIN / "policy.seed.csv")
    rules = [[role_subject(pid), "crm", res, act] for res, act in crm_policies(access)]
    return Rbac.from_rules(CASBIN, seed + [list(r) for r in rules])


@pytest.mark.parametrize("roles", [(), ("viewer",), ("manager",), ("manager", "viewer")], ids=str)
def test_the_row_created_from_base_roles_loses_no_right(roles: tuple[str, ...]) -> None:
    access, fields = matrix_from_base_roles(roles)
    rbac = _rbac(access, 999)
    before = _granted(rbac, roles)
    after = _granted(rbac, (), [999])
    assert before - after == set()  # CRM
    assert set(erp_access(roles).permissions) - set(erp_permissions_for(access, fields)) == set()
    assert eds_permissions_of([]) == ()  # базовые роли EDS не дают: терять нечего


@pytest.mark.parametrize("roles", [("admin",), ("admin", "manager")], ids=str)
def test_admin_by_base_role_is_not_expressible(roles: tuple[str, ...]) -> None:
    with pytest.raises(BaseRolesNotExpressibleError) as refused:
        matrix_from_base_roles(roles)
    assert refused.value.reason == "admin"


def test_chosen_erp_roles_are_not_expressible() -> None:
    with pytest.raises(BaseRolesNotExpressibleError) as refused:
        matrix_from_base_roles(("manager",), ["FINANCE"])
    assert refused.value.reason == "erp_roles"


# Что первая запись добавляет сверх прежних прав (в PR — «Хвосты»; допустимо, потому что заведение
# строки всегда подтверждается вторым фактором): (CRM, ERP, EDS). Неустранимо: ERP `people.read`
# даёт и `erp.calc`, и `erp.stock`; EDS `files.upload` — `erp.calc`, единственный раздел с
# правами расчёта менеджера.
GAINS = {
    "viewer": ({"documents:read", "kb:read"}, {"people.read"}, set()),
    "manager": (set(), {"people.read"}, {"files.upload"}),
}


@pytest.mark.parametrize("role", sorted(GAINS))
def test_what_the_first_write_adds_beyond_the_prior_rights_is_listed(role: str) -> None:
    access, fields = matrix_from_base_roles((role,))
    rbac = _rbac(access, 999)
    crm = _granted(rbac, (), [999]) - _granted(rbac, (role,))
    erp = set(erp_permissions_for(access, fields)) - set(erp_access((role,)).permissions)
    eds = set(eds_permissions_for(access))
    assert (crm, erp, eds) == GAINS[role]
