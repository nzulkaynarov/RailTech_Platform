"""Чтение по областям (ACCESS-0): ERP проверяет право области сам.

Правило общее (`core.permissions.read_rule_for`): вьюха бизнес-приложения читается по праву своей области — заявки и сделки
(`deal.read`), каталог и снабжение (`catalog.read`), счета и оплаты (`finance.view`) — или объявляет `read_area` /
`open_read_actions`. Тест не знает списка вьюх: он обходит все GET-маршруты API и проверяет само правило.
"""

import re
from types import SimpleNamespace

import pytest
from drf_spectacular.generators import EndpointEnumerator
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.test import APIClient

from accounts.constants import ALL_PERMISSIONS, ROLE_TEMPLATES
from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from core.permissions import READ_AREA_BY_APP, READ_OPEN, IsCompanyMemberOrPlatformAdmin, read_allowed, read_rule_for

# Вход в систему сотрудника: остальные классы доступа вьюхи (администратор, право шины, шаблоны писем) — её собственная
# разрешающая модель, её проверяют свои тесты.
ENTRY = {IsAuthenticated, IsCompanyMemberOrPlatformAdmin, AllowAny}


def _read_endpoints():
    rows = []
    for path, _regex, method, callback in EndpointEnumerator().get_api_endpoints():
        if method != "GET" or path.startswith(("/api/portal/", "/api/integration/", "/api/v1/public/", "/api/schema")):
            continue
        view_cls = callback.cls
        actions = getattr(callback, "actions", None) or {}
        pcs = set(getattr(view_cls, "permission_classes", []))
        rows.append((path, view_cls, actions, pcs))
    return sorted(rows, key=lambda r: r[0])


READS = _read_endpoints()


def _rule(view_cls, actions):
    view = view_cls()
    if actions:
        view.action_map = actions
        view.action = actions.get("get")
    request = SimpleNamespace(method="GET")
    return read_rule_for(view, request)


def _own_gate(pcs):
    return {p.__name__ for p in pcs if p not in ENTRY and p.__name__ not in {"IsBackOfficeStaff", "IsProjectReader"}}


RULED = [row for row in READS if not _own_gate(row[3]) and _rule(row[1], row[2]) is not None]
BUSINESS = [row for row in READS if row[1].__module__.partition(".")[0] in READ_AREA_BY_APP]


def _id(row):
    return f"GET {row[0]}"


def test_read_inventory_is_not_empty():
    assert len(READS) > 150
    assert len(RULED) > 80


@pytest.mark.parametrize("row", BUSINESS, ids=_id)
def test_business_view_reads_by_right_unless_it_declares_otherwise(row):
    _path, view_cls, actions, _pcs = row
    key = actions.get("get")
    explicit_open = (
        getattr(view_cls, "read_area", None) == READ_OPEN
        and getattr(view_cls, "read_area", None) is not None
        or key in getattr(view_cls, "open_read_actions", ())
    )
    assert _rule(view_cls, actions) is not None or explicit_open, f"{view_cls.__name__}: чтение без права области"


@pytest.fixture
def world(db):
    supplier = CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier"})[0]
    own = Company.objects.create(name="Своя компания", inn="300000011")
    own.types.add(supplier)
    ws = WorkspaceRole.objects.get(code="MEMBER")

    def member(email, permissions):
        user = CustomUser.objects.create_user(email=email, username=email, password=None, is_active=True)
        membership = CompanyMember.objects.create(user=user, company=own, role=ws, is_primary=True)
        role = CompanyRole.objects.create(company=own, name=f"r-{email}", permissions=list(permissions))
        membership.company_roles.add(role)
        return user

    return {
        "member": member,
        "superuser": CustomUser.objects.create_superuser(email="root@erp.example", username="root", password=None),
    }


def _call(user, path):
    client = APIClient()
    client.raise_request_exception = False
    client.force_authenticate(user)
    response = client.get(re.sub(r"\{[^}]+\}", "999999", path))
    if response.status_code == 404:  # идентификатор другого вида (например, 32 hex): адрес не разобран до вьюхи
        response = client.get(re.sub(r"\{[^}]+\}", "0" * 32, path))
    return response


def _denied(response):
    return response.status_code == 403 and (getattr(response, "data", None) or {}).get("detail") == "ROLE_NOT_PERMITTED"


#: Worklists and «prepare to send» windows: a right of the person's roles is asked, whoever he is.
ACTION_READS = {
    "/api/v1/stock/orders/{order_id}/partner-links/",
    "/api/v1/stock/overdue/",
    "/api/v1/stock/price-requests/{request_id}/partner-links/",
    "/api/v1/stock/tasks/",
    "/api/v1/calc/{deal_id}/parse-request-file/{file_id}/",
    "/api/v1/calc/{deal_id}/previous/",
    "/api/v1/catalog/products/{product_id}/provenance/",
    "/api/v1/crm/acts/{pk}/client-links/",
    "/api/v1/crm/contracts/{pk}/client-links/",
    "/api/v1/crm/invoices/{pk}/client-links/",
}


@pytest.mark.parametrize("row", RULED, ids=_id)
def test_read_is_refused_without_the_area_right(world, row):
    path, view_cls, actions, _pcs = row
    rule = _rule(view_cls, actions)
    codes = list(rule) if isinstance(rule, (tuple, list)) else [rule]
    # сотрудник без права области (даже со всеми остальными правами) получает отказ ERP; администратор — нет
    assert _denied(_call(world["member"]("nobody@own.example", []), path))
    assert _denied(_call(world["member"]("others@own.example", [c for c in ALL_PERMISSIONS if c not in codes]), path))
    # RESP-OWNER-1: reading stays the superuser's, except where the view itself asks for the right to act
    assert _denied(_call(world["superuser"], path)) is (path in ACTION_READS)


@pytest.mark.parametrize("row", RULED, ids=_id)
def test_each_code_of_the_area_opens_the_read_gate(world, row):
    """Любой код области проходит проверку чтения (свои, более узкие правила действия решает сама вьюха)."""
    _path, view_cls, actions, _pcs = row
    rule = _rule(view_cls, actions)
    codes = list(rule) if isinstance(rule, (tuple, list)) else [rule]
    for i, code in enumerate(codes):
        assert read_allowed(world["member"](f"holder{i}@own.example", [code]), rule), code
    assert not read_allowed(world["member"]("empty@own.example", []), rule)


def test_item_thumbnail_is_open_to_any_staff_member(world):
    """Миниатюра позиции — картинка строки на экранах КП, проектов и платежей: читается без права каталога."""
    user = world["member"]("thumb@own.example", ["deal.read"])
    assert not _denied(_call(user, "/api/v1/catalog/items/{id}/thumbnail/"))


#: Roles whose template holds `deal.assign`: only they read the candidates of a costing zone.
CANDIDATE_READERS = {"HEAD"}


@pytest.mark.parametrize("code", [*ROLE_TEMPLATES, None], ids=lambda code: code or "no rights")
def test_zone_candidates_are_read_by_role(world, code):
    """`read_area = READ_OPEN`: the matrix above does not walk this route, so every role is pinned here (ZONE-EXEC-2)."""
    user = world["member"]("role@own.example", ROLE_TEMPLATES.get(code, []))
    response = _call(user, "/api/v1/calc/{id}/zones/services/candidates/")
    assert _denied(response) is (code not in CANDIDATE_READERS), response.data
