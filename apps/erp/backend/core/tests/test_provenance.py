"""ИМП-1в: общая часть происхождения, служебная функция `core.provenance` и журнал `field_origins` (ADR-0034 §5)."""

import importlib
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.utils import InternalError
from pghistory.models import Context

from catalog.models import Product, SupplierOffer
from core import provenance
from core.models import FieldOrigin
from core.provenance import Author, Origin, ProvenanceError, ProvenanceRequired

pytestmark = pytest.mark.django_db

MANUAL = Origin.manual()


@pytest.fixture
def employee(user_factory):
    return user_factory(email="provenance@example.com", username="provenance")


@pytest.fixture
def no_test_default():
    """Тестовая подстановка начала снята: как в бою, `Model().save()` без начала — ошибка."""
    provenance.set_test_default(None)


@pytest.fixture
def product(employee):
    return provenance.create(
        Product, origin=MANUAL, author=Author.employee(employee), fields={"name": "Тормозная колодка"}
    )


@pytest.fixture
def supplier(company_factory):
    return company_factory(name="Supplier", inn="900000001")


def _journal(record, field):
    return list(FieldOrigin.objects.filter(record_type=record._meta.label_lower, record_id=str(record.pk), field=field))


# ── Служебная функция ──────────────────────────────────────────────────────────


def test_create_stamps_the_beginning_and_author(product, employee):
    product.refresh_from_db()
    assert product.origin_kind == "manual"
    assert product.author_kind == "employee"
    assert product.author_ref == str(employee.pk)


@pytest.mark.parametrize(
    "origin, author",
    [
        (None, Author.system("rule")),
        (MANUAL, None),
        (Origin("import", {}), Author.system("rule")),  # импорт без import_id
        (Origin("before_provenance"), Author.system("rule")),  # «до учёта» только миграцией
        (Origin("unknown"), Author.system("rule")),
        (MANUAL, Author.system("")),  # правило системы без названия
        (MANUAL, Author("robot", "x")),
    ],
)
def test_create_without_valid_origin_or_author_raises_and_saves_nothing(origin, author, no_test_default):
    before = Product.objects.count()
    with pytest.raises(ProvenanceError):
        provenance.create(Product, origin=origin, author=author, fields={"name": "Без начала"})
    assert Product.objects.count() == before
    assert FieldOrigin.objects.count() == 0


def test_saving_a_new_card_directly_without_beginning_is_refused(no_test_default):
    with pytest.raises(ProvenanceRequired):
        Product(name="Мимо службы").save()
    assert not Product.objects.filter(name="Мимо службы").exists()


def test_update_without_origin_raises_and_changes_nothing(product, no_test_default):
    with pytest.raises(ProvenanceError):
        provenance.update(product, origin=None, author=None, fields={"name": "Другое"})
    product.refresh_from_db()
    assert product.name == "Тормозная колодка"


# ── Начало обязательно на уровне базы ─────────────────────────────────────────


def _insert_copy_without_origin(product, *, extra_set: str = "") -> None:
    """Сырой INSERT копии строки карточки, в котором нет `origin_kind` (минуя ORM и службу)."""
    columns = [
        f.column for f in Product._meta.concrete_fields if f.column not in ("id", "sku", "origin_kind", "name_key")
    ]
    names = ", ".join(columns)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO catalog_product ({names}, sku, name_key) "  # noqa: S608 — имена колонок из модели
            f"SELECT {names}, 'RAW-1', 'raw' FROM catalog_product WHERE id = %s",
            [product.pk],
        )


def test_database_rejects_a_card_without_beginning(product):
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert_copy_without_origin(product)


def test_database_rejects_a_card_with_unknown_kind_or_without_author(product):
    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.filter(pk=product.pk).update(origin_kind="from_the_air")
    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.filter(pk=product.pk).update(author_kind="", author_ref="")  # вид не «до учёта» — автор нужен
    Product.objects.filter(pk=product.pk).update(origin_kind="before_provenance", author_kind="", author_ref="")


def test_database_rejects_a_price_without_beginning(product, supplier):
    offer = provenance.create(
        SupplierOffer,
        origin=MANUAL,
        author=Author.system("test"),
        fields={"product": product, "supplier": supplier, "base_price": Decimal("10")},
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SupplierOffer.objects.filter(pk=offer.pk).update(author_kind="")


def test_mutation_without_database_protection_the_raw_insert_passes(product):
    """Проверка самой проверки (ORCHESTRATOR §4.1): без ограничений базы сырой INSERT без начала проходит —
    значит `test_database_rejects_a_card_without_beginning` краснеет именно от их отсутствия."""
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("ALTER TABLE catalog_product ALTER COLUMN origin_kind DROP NOT NULL")
            cursor.execute("ALTER TABLE catalog_product DROP CONSTRAINT catalog_product_origin_kind_valid")
            cursor.execute("ALTER TABLE catalog_product DROP CONSTRAINT catalog_product_author_set")
        _insert_copy_without_origin(product)
        assert Product.objects.filter(sku="RAW-1", origin_kind__isnull=True).exists()
        transaction.set_rollback(True)


# ── Прежнее значение поля остаётся в журнале ───────────────────────────────────


def test_create_journals_the_filled_fields(product, employee):
    rows = _journal(product, "name")
    assert [(r.value, r.previous_value, r.how, r.origin_kind, r.author_kind) for r in rows] == [
        ("Тормозная колодка", None, "manual", "manual", "employee")
    ]


def test_a_field_edit_keeps_the_previous_value(product, employee):
    provenance.update(product, origin=MANUAL, author=Author.employee(employee), fields={"name": "Колодка v2"})
    provenance.update(
        product,
        origin=Origin.imported("0a0a0a0a-0000-4000-8000-000000000001", page=3),
        author=Author.employee(employee),
        fields={"name": "Колодка v3"},
    )
    rows = _journal(product, "name")
    assert [(r.previous_value, r.value) for r in rows] == [
        (None, "Тормозная колодка"),
        ("Тормозная колодка", "Колодка v2"),
        ("Колодка v2", "Колодка v3"),
    ]
    assert rows[-1].origin_kind == "import" and rows[-1].how == "document"
    assert rows[-1].origin_ref == {"import_id": "0a0a0a0a-0000-4000-8000-000000000001", "page": 3}
    product.refresh_from_db()
    assert product.origin_kind == "manual"  # начало записи правкой не меняется


def test_unchanged_value_adds_no_row(product, employee):
    provenance.update(product, origin=MANUAL, author=Author.employee(employee), fields={"name": product.name})
    assert len(_journal(product, "name")) == 1


def test_journal_is_append_only(product):
    row = FieldOrigin.objects.filter(record_id=str(product.pk)).first()
    with pytest.raises(InternalError), transaction.atomic():
        FieldOrigin.objects.filter(pk=row.pk).update(value="подмена")
    with pytest.raises(InternalError), transaction.atomic():
        FieldOrigin.objects.filter(pk=row.pk).delete()


def test_price_edit_keeps_the_previous_price_and_foreign_keys_are_stored_as_ids(product, supplier, employee):
    offer = provenance.create(
        SupplierOffer,
        origin=MANUAL,
        author=Author.employee(employee),
        fields={"product": product, "supplier": supplier, "base_price": Decimal("10.00")},
    )
    provenance.update(
        offer,
        origin=Origin.cabinet("submission-1", type="supply.pricerequestline"),
        author=Author.cabinet_user(5),
        fields={"base_price": Decimal("12.50")},
        partial=True,
    )
    rows = _journal(offer, "base_price")
    assert [(r.previous_value, r.value) for r in rows] == [(None, "10.00"), ("10.00", "12.50")]
    assert rows[-1].how == "cabinet_change" and rows[-1].author_kind == "cabinet_user"
    assert _journal(offer, "supplier")[0].value == supplier.pk


def test_upsert_keeps_the_beginning_of_an_existing_price(product, supplier, employee):
    kwargs = {"lookup": {"product": product, "supplier": supplier}, "author": Author.employee(employee)}
    first, created = provenance.upsert(SupplierOffer, defaults={"base_price": 1}, origin=MANUAL, **kwargs)
    second, created_again = provenance.upsert(
        SupplierOffer, defaults={"base_price": 2}, origin=Origin.imported("imp-1"), **kwargs
    )
    assert (created, created_again) == (True, False) and first.pk == second.pk
    second.refresh_from_db()
    assert second.origin_kind == "manual" and second.base_price == 2
    assert [r.origin_kind for r in _journal(second, "base_price")] == ["manual", "import"]


# ── Данные: прежние записи ─────────────────────────────────────────────────────


def test_author_of_an_old_price_comes_from_the_first_history_snapshot(product, supplier, employee):
    migration = importlib.import_module("catalog.migrations.0020_provenance")
    created = provenance.create(
        SupplierOffer,
        origin=MANUAL,
        author=Author.system("test"),
        fields={"product": product, "supplier": supplier, "base_price": 1},
    )
    # В тестах контекст истории в строку снимка не попадает сам — вешаем его, как делает бой (middleware/`pghistory.context`).
    created.events.update(pgh_context=Context.objects.create(metadata={"user": employee.pk, "source": "price_list"}))
    other = provenance.create(
        SupplierOffer,
        origin=MANUAL,
        author=Author.system("test"),
        fields={
            "product": provenance.create(Product, origin=MANUAL, author=Author.system("t"), fields={"name": "X"}),
            "supplier": supplier,
            "base_price": 1,
        },
    )
    SupplierOffer.objects.update(origin_kind="before_provenance", author_kind="", author_ref="")
    with connection.cursor() as cursor:
        cursor.execute(migration.AUTHOR_FROM_FIRST_SNAPSHOT)
    created.refresh_from_db()
    other.refresh_from_db()
    assert (created.origin_kind, created.author_kind, created.author_ref) == (
        "before_provenance",
        "employee",
        str(employee.pk),
    )
    assert (other.author_kind, other.author_ref) == ("", "")  # нет сохранённого «кто создал» — пусто, не выдумано
