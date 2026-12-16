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
    base_roles_adds,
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


SYSTEMS = {"with_erp": ("crm", "erp"), "crm_only": ("crm",)}


def _erp_before(roles: tuple[str, ...], systems: tuple[str, ...]) -> set[str]:
    """Права ERP до строки: нет доступа к ERP — нет и прав."""
    return set(erp_access(roles).permissions) if "erp" in systems else set()


@pytest.mark.parametrize("roles", [(), ("viewer",), ("manager",), ("manager", "viewer")], ids=str)
@pytest.mark.parametrize("systems", sorted(SYSTEMS))
def test_the_row_created_from_base_roles_loses_no_right_and_adds_no_system(
    roles: tuple[str, ...], systems: str
) -> None:
    access, fields = matrix_from_base_roles(roles, (), SYSTEMS[systems])
    rbac = _rbac(access, 999)
    assert _granted(rbac, roles) - _granted(rbac, (), [999]) == set()  # CRM
    erp_after = set(erp_permissions_for(access, fields))
    assert _erp_before(roles, SYSTEMS[systems]) - erp_after == set()
    if "erp" not in SYSTEMS[systems]:
        # систем столько же: раздела ERP в матрице нет, значит и учётной записи ERP не выдадут
        assert not [key for key in access if key.startswith("erp.")]
        # права ERP без учётной записи ERP значения не имеют: она не заводится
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
# строки всегда подтверждается вторым фактором): (CRM, ERP, EDS) по ролям и системам. Неустранимо:
# ERP `people.read` даёт раздел `crm.leads` (любой уровень), EDS `files.upload` —
# `crm.clients: full` (права `clients:write` и `deals:write` менеджера иначе не выдать); CRM
# `documents:read` и `kb:read` — `crm.clients: read` и `crm.leads: read` viewer. Разделов ERP без
# доступа к ERP нет.
GAINS = {
    (("viewer",), "with_erp"): ({"documents:read", "kb:read"}, {"people.read"}, set()),
    (("manager",), "with_erp"): (set(), {"people.read"}, {"files.upload"}),
    (("viewer",), "crm_only"): ({"documents:read", "kb:read"}, set(), set()),
    (("manager",), "crm_only"): (set(), set(), {"files.upload"}),
    # Две роли: прежние права — вместе, чтение документов и базы знаний у менеджера уже есть
    (("manager", "viewer"), "with_erp"): (set(), {"people.read"}, {"files.upload"}),
    (("manager", "viewer"), "crm_only"): (set(), set(), {"files.upload"}),
}


@pytest.mark.parametrize(("roles", "systems"), sorted(GAINS), ids=str)
def test_what_the_first_write_adds_beyond_the_prior_rights_is_listed(
    roles: tuple[str, ...], systems: str
) -> None:
    access, fields = matrix_from_base_roles(roles, (), SYSTEMS[systems])
    rbac = _rbac(access, 999)
    crm = _granted(rbac, (), [999]) - _granted(rbac, roles)
    erp = (
        set(erp_permissions_for(access, fields)) - _erp_before(roles, SYSTEMS[systems])
        if "erp" in SYSTEMS[systems]
        else set()  # учётной записи ERP нет, права ERP матрицы ничего не дают
    )
    eds = set(eds_permissions_for(access))
    assert (crm, erp, eds) == GAINS[(roles, systems)]
    # Ключи для экрана («Добавится: …») совпадают с расчётом — таблица не расходится с политиками.
    words = {
        "documents:read": "documents_read",
        "kb:read": "kb_read",
        "people.read": "people_read",
        "files.upload": "files_upload",
    }
    assert base_roles_adds(roles, SYSTEMS[systems]) == sorted(words[c] for c in crm | erp | eds)
