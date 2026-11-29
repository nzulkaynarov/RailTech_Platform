"""МХИК-1: для публикации — код товара от 6 цифр у ввозимой позиции; МХИК, документ соответствия и полный код — «к продаже»."""

import pytest
from parties.models import CompanySettings

from accounts.models import Company, CompanyMember, CompanyType, CustomUser, WorkspaceRole
from accounts.testing import grant_head, make_own_company
from catalog.completeness import completeness
from catalog.models import Category, DomainType, Product, ProductStatus
from catalog.publishing import publish_product
from core.models import Country
from master_data.models import UnitOfMeasure

pytestmark = pytest.mark.django_db

MXIK = "73020010001000001"


@pytest.fixture
def world(db):
    for code, name in (("DRAFT", "Черновик"), ("PUBLISHED", "Опубликован")):
        ProductStatus.objects.get_or_create(code=code, defaults={"name": name, "sort_order": 10})
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Поставщик", "sort_order": 20})
    WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    company = make_own_company(Company.objects.create(name="ООО Издатель", inn="9300000001"))
    user = CustomUser.objects.create_user(email="own@codes.test", username="own@codes.test", password="pw")
    CompanyMember.objects.create(
        user=user, company=company, role=WorkspaceRole.objects.get(code="OWNER"), is_active=True, is_primary=True
    )
    grant_head(user, company)
    uom, _ = UnitOfMeasure.objects.get_or_create(code="H87", defaults={"name": "шт.", "sort_order": 10})
    domain, _ = DomainType.objects.get_or_create(
        code="GENERAL_GOODS", defaults={"name": "Общие товары", "sku_prefix": "GG", "sort_order": 20}
    )
    category, _ = Category.objects.get_or_create(name="Крепёж", defaults={"domain_type": domain})
    return {"company": company, "user": user, "uom": uom, "domain": domain, "category": category}


def _card(world, **kwargs):
    defaults = {
        "name": "Накладка рельсовая",
        "owner_company": world["company"],
        "status": ProductStatus.objects.get(code="DRAFT"),
        "domain_type": world["domain"],
        "uom": world["uom"],
        "category": world["category"],
        "hs_code": "7302100000",
        "mxik_code": MXIK,
    }
    defaults.update(kwargs)
    return Product.objects.create(**defaults)


def _policy(world, **fields):
    CompanySettings.objects.update_or_create(company=world["company"], defaults=fields)


def _sale(card):
    return [item["code"] for item in completeness(card)["sale_missing"]]


def test_card_without_mxik_is_publishable_and_mxik_is_listed_for_sale(world):
    card = _card(world, mxik_code="")

    report = completeness(card)
    assert report["is_publishable"] is True and report["missing"] == [] and report["percent"] == 100
    assert [item["code"] for item in report["sale_missing"]] == ["mxik_code"]
    assert publish_product(card, world["user"])[1] is None


def test_foreign_supplier_card_six_digit_code_no_mxik_no_certificate_is_published(world):
    world["category"].requires_conformity_doc = True
    world["category"].save(update_fields=["requires_conformity_doc"])
    card = _card(world, hs_code="730210", mxik_code="")

    report = completeness(card)
    assert report["is_publishable"] is True and report["percent"] == 100
    assert set(_sale(card)) == {"hs_full", "mxik_code", "conformity_doc"}
    assert publish_product(card, world["user"])[1] is None


def test_sale_items_do_not_change_the_publish_percent(world):
    world["category"].requires_conformity_doc = True
    world["category"].save(update_fields=["requires_conformity_doc"])
    full = completeness(_card(world, name="Полная"))
    bare = completeness(_card(world, name="Без кодов", mxik_code="", hs_code="730210"))

    assert full["percent"] == bare["percent"] == 100
    assert full["missing"] == bare["missing"] == []


def test_mxik_setting_off_removes_it_from_the_sale_list(world):
    _policy(world, catalog_require_mxik=False)

    assert "mxik_code" not in _sale(_card(world, mxik_code=""))


def test_services_publish_without_mxik(world):
    services, _ = DomainType.objects.get_or_create(
        code="SERVICES", defaults={"name": "Услуги", "sku_prefix": "SV", "sort_order": 30}
    )
    card = _card(world, domain_type=services, hs_code="", mxik_code="")

    assert publish_product(card, world["user"])[1] is None
    assert _sale(card) == ["mxik_code"]


def test_hs_code_is_required_for_an_imported_item_whatever_the_threshold(world):
    _policy(world, catalog_publish_threshold=1)
    card = _card(world, hs_code="")  # origin unknown — counts as imported

    assert publish_product(card, world["user"])[1] == "PRODUCT_INCOMPLETE:hs_code"


def test_hs_code_shorter_than_six_digits_does_not_publish_but_six_does(world):
    short = _card(world, name="Короткий", hs_code="7302")
    six = _card(world, name="Шесть", hs_code="7302.10")

    assert publish_product(short, world["user"])[1] == "PRODUCT_INCOMPLETE:hs_code"
    assert publish_product(six, world["user"])[1] is None


def test_hs_code_membership_in_the_classifier_is_not_required_to_publish(world):
    from master_data.models import HSCode

    HSCode.objects.create(code="8544490000", name="Кабели", level=10)  # classifier is populated, our code is not in it
    card = _card(world, hs_code="730210")

    assert publish_product(card, world["user"])[1] is None
    assert "hs_full" in _sale(card)


def test_full_code_in_classifier_closes_the_sale_item(world):
    from master_data.models import HSCode

    HSCode.objects.create(code="7302100000", name="Рельсы", level=10)
    card = _card(world, hs_code="7302100000")

    assert "hs_full" not in _sale(card)


def test_domestic_item_does_not_need_hs_code(world):
    uzbekistan, _ = Country.objects.get_or_create(code="UZ", defaults={"name": "Узбекистан", "sort_order": 10})
    card = _card(world, hs_code="", country_of_origin=uzbekistan)

    assert publish_product(card, world["user"])[1] is None
    assert "hs_full" not in _sale(card)


def test_hs_code_not_required_when_the_company_turns_the_setting_off(world):
    _policy(world, catalog_require_hs_imported=False)
    card = _card(world, hs_code="")

    assert publish_product(card, world["user"])[1] is None


def test_admin_publish_action_publishes_a_card_without_mxik(world):
    from catalog import services

    without = _card(world, name="Без МХИК", mxik_code="")
    short = _card(world, name="Короткий код", hs_code="73")

    updated, skipped = services.publish_products(Product.objects.filter(pk__in=[without.pk, short.pk]))

    without.refresh_from_db()
    short.refresh_from_db()
    assert updated == 1 and skipped == ["Короткий код"]
    assert without.status.code == "PUBLISHED" and short.status.code == "DRAFT"


def test_import_summary_does_not_count_sale_items_as_unpublishable(world):
    from catalog.completeness import summarize_completeness

    summary = summarize_completeness([_card(world, mxik_code=""), _card(world, name="Другая", mxik_code="")])

    assert summary == {"unpublishable": 0, "missing_breakdown": []}
