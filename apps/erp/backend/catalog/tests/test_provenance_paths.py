"""ИМП-1в: экранные пути (API каталога и стол каталога) заводят и правят карточку и цену через `core.provenance`."""

import pytest

from catalog.models import Product
from core.models import FieldOrigin
from core.tests.rights import grant_all_rights

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(api_client, user_factory):
    user = user_factory(email="root@example.com", username="root", is_superuser=True, is_staff=True)
    api_client.force_authenticate(grant_all_rights(user))
    api_client.user = user
    return api_client


def test_api_create_and_edit_record_manual_origin_and_employee(admin_client, company_factory):
    owner = company_factory(name="Owner", inn="500000002")
    created = admin_client.post(
        "/api/v1/catalog/products/", {"name": "Реле", "owner_company": owner.pk}, format="json", SERVER_NAME="localhost"
    )
    assert created.status_code == 201, created.content
    product = Product.objects.get(pk=created.json()["id"])
    assert (product.origin_kind, product.author_kind, product.author_ref) == (
        "manual",
        "employee",
        str(admin_client.user.pk),
    )

    edited = admin_client.patch(
        f"/api/v1/catalog/products/{product.pk}/", {"name": "Реле 2"}, format="json", SERVER_NAME="localhost"
    )
    assert edited.status_code == 200, edited.content
    rows = FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(product.pk), field="name")
    assert [(r.previous_value, r.value) for r in rows] == [(None, "Реле"), ("Реле", "Реле 2")]


def test_desk_create_and_edit_keep_the_trail(admin_client):
    created = admin_client.post(
        "/api/v1/catalog/items/", {"name": "Клапан", "kind": "stock"}, format="json", SERVER_NAME="localhost"
    )
    assert created.status_code == 201, created.content
    product = Product.objects.get(pk=created.json()["id"])
    assert (product.origin_kind, product.author_kind) == ("manual", "employee")

    edited = admin_client.patch(
        f"/api/v1/catalog/items/{product.pk}/", {"description": "Новый"}, format="json", SERVER_NAME="localhost"
    )
    assert edited.status_code == 200, edited.content
    rows = FieldOrigin.objects.filter(record_type="catalog.product", record_id=str(product.pk), field="description")
    assert [r.value for r in rows] == ["Новый"]
