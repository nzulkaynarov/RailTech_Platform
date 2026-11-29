"""СОПОСТ-1: числа с единицами в словах клиента и в карточке — предупреждение до и после выбора, слова клиента не теряются."""

import pytest
from sales.models import CalcLine

from catalog.match_check import mismatches
from catalog.models import Product
from crm.tests.test_calc_start_catalog import (  # noqa: F401
    _api,
    _item,
    _request,
    _start,
    _url,
    catalog_lookups,
    published,
    world,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("asked", "card", "expected"),
    [
        (
            "автомат 250 А, 36 кА",
            "Автомат 3P 63 А, 10 кА",
            [("А", "250", "63"), ("кА", "36", "10")],
        ),
        ("контактор 400 A", "Контактор 32 А", [("А", "400", "32")]),
        ("кабель 2,5 мм2", "Кабель 2.5 мм2", []),  # запятая и точка — одно число
        ("кабель 2,5 мм2", "Кабель 2.5 мм²", []),  # мм2 и мм² — одна единица
        ("кабель 2,5 мм²", "кабель 1,5 мм²", [("мм²", "2.5", "1.5")]),
        ("Кабель ВВГ 3х2,5 мм²", "Кабель ВВГ 3х1,5 мм²", [("мм²", "2.5", "1.5")]),
        ("Кабель ВВГ 3x2,5 мм2", "Кабель ВВГ 3x2,5 мм²", []),
        ("кабель 2,5 мм2", "труба 50 мм", []),  # сечение не смешивается с диаметром
        ("труба 50 мм", "труба 80 мм", [("мм", "50", "80")]),
        ("задвижка DN100", "задвижка DN50", [("DN", "100", "50")]),
        ("задвижка Ду 100", "задвижка Ду 50", [("DN", "100", "50")]),
        ("задвижка Ду 100", "задвижка DN100", []),
        ("реле 24 В", "Реле 48 В", [("В", "24", "48")]),
        ("шкаф 25 м2", "кабель 25 м", []),  # площадь не длина
        (
            "Рельс Р65, длина 25 м",
            "Рельс Р65 ГОСТ Р 51685",
            [],
        ),  # у карточки нет метров — сравнивать нечего
        ("реле 24 В или 48 В", "Реле 48 В", []),  # хотя бы одно число совпало
        ("насос 5 кВт", "Насос 7,5 кВт", [("кВт", "5", "7.5")]),
    ],
)
def test_key_numbers_with_units(asked, card, expected):
    assert [(m["unit"], m["asked"], m["card"]) for m in mismatches(asked, card)] == expected


def test_hint_search_and_matched_line_carry_the_signal(world, published):  # noqa: F811
    card = published("Контактор 3P 32 А ГОСТ 2")
    _request(world, "Контактор 3P 400 А ГОСТ 2", quantity=1)
    body = _start(world)
    [line] = [row for row in body["lines"] if row["name"] == "Контактор 3P 400 А ГОСТ 2"]
    assert line["catalog_hint"]["mismatch"] == [{"unit": "А", "asked": "400", "card": "32"}]

    found = _api(world["supply"]).get("/api/v1/calc/catalog/", {"q": "Контактор", "asked": line["name"]}).json()
    assert [m["unit"] for m in found["results"][0]["mismatch"]] == ["А"]
    assert _api(world["supply"]).get("/api/v1/calc/catalog/", {"q": "Контактор"}).json()["results"][0]["mismatch"] == []

    item = _item(world, line["name"])
    chosen = _api(world["supply"]).patch(_url(world, f"lines/{item.pk}/"), {"product_id": card.pk}, format="json")
    assert chosen.status_code == 200, chosen.json()  # предупреждаем, не блокируем
    [after] = [row for row in chosen.json()["lines"] if row["id"] == item.pk]
    assert after["name"] == "Контактор 3P 400 А ГОСТ 2"  # слова клиента на месте
    assert after["match_mismatch"] == [{"unit": "А", "asked": "400", "card": "32"}]


def test_restore_client_wording_drops_the_match(world, published):  # noqa: F811
    card = published("Контактор 3P 32 А ГОСТ 2")
    _request(world, "Контактор 3P 400 А ГОСТ 2", quantity=1)
    _start(world)
    item = _item(world, "Контактор 3P 400 А ГОСТ 2")
    supply = _api(world["supply"])
    assert supply.patch(_url(world, f"lines/{item.pk}/"), {"product_id": card.pk}, format="json").status_code == 200

    restored = supply.patch(_url(world, f"lines/{item.pk}/"), {"product_id": None}, format="json")

    assert restored.status_code == 200, restored.json()
    [row] = [r for r in restored.json()["lines"] if r["id"] == item.pk]
    assert row["name"] == "Контактор 3P 400 А ГОСТ 2"
    assert row["match_mismatch"] == []
    assert row["catalog_hint"] is None
    assert CalcLine.objects.get(item=item).catalog_hint_dismissed
    assert Product.objects.get(pk=card.pk).name == "Контактор 3P 32 А ГОСТ 2"


def test_quote_item_serializer_marks_a_card_with_other_numbers(world, published):  # noqa: F811
    """Карточка КП сотрудников получает расхождение из ERP: слова клиента остаются в imported_raw_name."""
    from crm.serializers.item import QuoteItemSerializer

    card = published("Контактор 3P 32 А ГОСТ 2")
    _request(world, "Контактор 3P 400 А ГОСТ 2", quantity=1)
    _start(world)
    item = _item(world, "Контактор 3P 400 А ГОСТ 2")
    assert QuoteItemSerializer(item).data["match_mismatch"] == []  # карточки ещё нет
    item.product = card
    item.save(update_fields=["product"])
    assert QuoteItemSerializer(item).data["match_mismatch"] == [{"unit": "А", "asked": "400", "card": "32"}]


def test_hostile_input_is_linear():
    """Недоверенный ввод клиента: длинные серии нулей и пробелов не вешают разбор (ReDoS, CodeQL)."""
    import time

    from catalog.match_check import key_numbers, mismatches

    for text in (
        "0" * 50_000,
        "dn" + " " * 50_000,
        "1" + " " * 50_000 + "мм",
        "3х" * 25_000 + "мм2",
        "0," * 25_000,
    ):
        started = time.perf_counter()
        key_numbers(text)
        mismatches(text, "Автомат 63 А")
        assert time.perf_counter() - started < 1.0
