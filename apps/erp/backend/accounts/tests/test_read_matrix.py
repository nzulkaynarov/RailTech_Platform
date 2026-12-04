"""Карта «представление → право чтения» (ACCESS-0, случай B): ERP отказывает на чтении сам, а не доверяет фильтру BFF.

Чтение по умолчанию открыто любому сотруднику компании (`accounts.constants.Permission`: «Чтение открыто любому
сотруднику своей компании», роль «Наблюдатель»). Чувствительные представления называют код права в
`required_read_permissions` (`core.permissions`), и гейт отвечает 403 `ROLE_NOT_PERMITTED` до поиска объекта.

Тест держит три вещи: (а) каждое представление чтения с одним лишь входом объявляет право или стоит в `OPEN_READ_VIEWS`
(новое чтение без решения не появится молча); (б) объявленное право отказывает сотруднику без него, пускает с ним
и администратора; (в) устаревшая строка `OPEN_READ_VIEWS` и строка, у которой право уже объявлено, роняют тест.
"""

import re

import pytest
from drf_spectacular.generators import EndpointEnumerator
from rest_framework.permissions import IsAuthenticated
from rest_framework.test import APIClient

from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from core.permissions import IsCompanyMemberOrPlatformAdmin, RoleGatedViewMixin

# Чтение открыто сотруднику компании: данные справочные или рабочие для всех ролей, а сужает их фильтр по компании и
# сервисы. Решение «какому представлению какое право чтения» по остальным областям — Q-ACCESS-0-ЧТЕНИЕ (docs/QUESTIONS.md):
# для него нужны коды права чтения в каталоге ролей и их выдача из разделов каталога Платформы.
OPEN_READ_VIEWS = {
    "accounts.CompanyRoleViewSet",
    "accounts.CompanyTypeViewSet",
    "accounts.ContactViewSet",
    "accounts.MeView",
    "accounts.PermissionCatalogView",
    "accounts.SessionListView",
    "accounts.SetupStatusView",
    "accounts.WorkspaceRoleViewSet",
    "ai.ImportReviewView",
    "ai.ImportRowCompareView",
    "ai.ProductProvenanceView",
    "catalog.CategoryRequestViewSet",
    "catalog.CategoryViewSet",
    "catalog.ManufacturerViewSet",
    "catalog.MxikSearchView",
    "catalog.ProductStatusViewSet",
    "catalog.ProductViewSet",
    "catalog.StockStatusViewSet",
    "catalog.SupplierOfferViewSet",
    "core.CurrentRateView",
    "core.PageStatsView",
    "core.SystemSettingsView",
    "crm.ActViewSet",
    "crm.CalcCatalogView",
    "crm.CalcCloseReasonsView",
    "crm.CalcDealRefsView",
    "crm.CalcPreviousView",
    "crm.CalcRequestCardView",
    "crm.CalcSheetView",
    "crm.CalcTaskListView",
    "crm.ChargeTemplateViewSet",
    "crm.ChargeTypeViewSet",
    "crm.ContractViewSet",
    "crm.DashboardAnalyticsView",
    "crm.DealStageViewSet",
    "crm.DealViewSet",
    "crm.DocumentSampleViewSet",
    "crm.DocumentTemplateViewSet",
    "crm.FulfillmentViewSet",
    "crm.GeneratedDocumentViewSet",
    "crm.NumberingSchemeView",
    "crm.QuoteChargeViewSet",
    "crm.QuoteItemViewSet",
    "crm.QuoteRequestDiffView",
    "crm.QuoteStatusViewSet",
    "crm.QuoteViewSet",
    "crm.RecentDocumentsView",
    "crm.RequestIntakeView",
    "crm.SearchDocumentsView",
    "crm.TimelineView",
    "crm.TimeToFirstQuoteView",
    "crm.WordingVariantViewSet",
    "finance.DealMarginDeviationView",
    "inventory.StockBalanceListView",
    "inventory.StockProductView",
    "inventory.StockReservationListView",
    "inventory.StockShipmentListView",
    "inventory.StockSupplierListView",
    "inventory.StockTraceView",
    "master_data.CountryViewSet",
    "master_data.CurrencyViewSet",
    "master_data.DeliveryBasisViewSet",
    "master_data.DictionaryCatalogView",
    "master_data.DictionaryItemsView",
    "master_data.hs_code_duties",
    "master_data.UnitOfMeasureViewSet",
    "notifications.NotificationViewSet",
    "sourcing.AIJobStatusView",
    "sourcing.AttachmentViewSet",
    "sourcing.CatalogTemplateView",
    "sourcing.ImportStatusView",
    "supply.OrderListView",
    "supply.OrderPartnerLinksView",
    "supply.OrderView",
    "supply.OverdueListView",
    "supply.PriceRequestListView",
    "supply.PriceRequestPartnerLinksView",
    "supply.ReceiptListView",
    "supply.SupplyTaskListView",
}

# Действия, у которых свой гейт внутри представления (проверка права «отправлять» до выдачи ссылок).
OWN_GUARD_ACTIONS = {("crm.InvoiceViewSet", "client_links"): "`_require_send_right` в DocumentLinksMixin"}

ENTRY_ONLY = {IsAuthenticated, IsCompanyMemberOrPlatformAdmin}


def _read_endpoints():
    rows = []
    for path, _regex, method, callback in EndpointEnumerator().get_api_endpoints():
        if method != "GET" or path.startswith(("/api/portal/", "/api/integration/", "/api/v1/public/", "/api/schema")):
            continue
        actions = getattr(callback, "actions", None) or {}
        view_cls = callback.cls
        pcs = set(getattr(view_cls, "permission_classes", []))
        key = actions.get("get") or "GET"
        rows.append((path, view_cls, key, pcs))
    return sorted(rows, key=lambda r: (r[0], r[2]))


READS = _read_endpoints()


def _name(view_cls):
    return f"{view_cls.__module__.split('.')[0]}.{view_cls.__name__}"


def _declared(view_cls, key):
    return (getattr(view_cls, "required_read_permissions", None) or {}).get(key)


def test_read_inventory_is_not_empty():
    assert len(READS) > 150


@pytest.mark.parametrize("row", READS, ids=lambda r: f"GET {r[0]}")
def test_every_entry_only_read_declares_a_right_or_is_listed_open(row):
    path, view_cls, key, pcs = row
    # Своя разрешающая модель (администратор, право шины, проект, шаблоны писем) или анонимный справочник
    if not pcs <= ENTRY_ONLY or "AllowAny" in {p.__name__ for p in pcs}:
        return
    if (_name(view_cls), key) in OWN_GUARD_ACTIONS:
        return
    if _declared(view_cls, key) is not None:
        assert issubclass(view_cls, RoleGatedViewMixin), f"{view_cls.__name__}: право чтения без RoleGatedViewMixin"
        assert _name(view_cls) not in OPEN_READ_VIEWS or any(
            _declared(v, k) is None for _p, v, k, _pc in READS if v is view_cls
        ), f"{_name(view_cls)}: право чтения объявлено на всех действиях — уберите из OPEN_READ_VIEWS"
        return
    assert _name(view_cls) in OPEN_READ_VIEWS, (
        f"GET {path} ({_name(view_cls)}.{key}): назовите право чтения в `required_read_permissions` "
        "или внесите представление в OPEN_READ_VIEWS с причиной"
    )


def test_open_read_views_has_no_stale_rows():
    seen = {_name(v) for _p, v, _k, _pc in READS}
    stale = sorted(OPEN_READ_VIEWS - seen)
    assert not stale, f"устаревшие строки OPEN_READ_VIEWS: {stale}"


GATED = [row for row in READS if _declared(row[1], row[2]) is not None]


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
    return client.get(re.sub(r"\{[^}]+\}", "999999", path))


def _denied(response):
    return response.status_code == 403 and (getattr(response, "data", None) or {}).get("detail") == "ROLE_NOT_PERMITTED"


def test_gated_reads_exist():
    assert {_name(r[1]) for r in GATED} >= {"crm.InvoiceViewSet", "crm.PaymentViewSet", "catalog.ProductViewSet"}


@pytest.mark.parametrize("row", GATED, ids=lambda r: f"GET {r[0]}")
def test_read_is_refused_without_the_right_and_open_with_it(world, row):
    path, view_cls, key, _pcs = row
    rule = _declared(view_cls, key)
    codes = list(rule) if isinstance(rule, (tuple, list)) else [rule]
    # сотрудник бэк-офиса без права чтения (даже со всеми остальными правами) получает отказ ERP
    others = [c for c in ("deal.manage", "quote.build", "supply.manage", "settings.edit") if c not in codes]
    assert _denied(_call(world["member"]("nobody@own.example", []), path))
    assert _denied(_call(world["member"]("others@own.example", others), path))
    # администратор и держатель права отказа не получают (404 на несуществующий объект — не отказ роли)
    assert not _denied(_call(world["superuser"], path))
    for i, code in enumerate(codes):
        assert not _denied(_call(world["member"](f"holder{i}@own.example", [code]), path)), code
