"""Подсказка точки входа не делает прайсом документ, которого чтение прайсом не признаёт (IMPORT-TRUE-1).

Строки разобрала модель, а цен в них меньше чем у половины (или строк нет) — тип не определён: окно проверки открывается
на выборе типа, без предложенных строк и без «Создать». Выбор человека не перепроверяется.
"""

from __future__ import annotations

import uuid

import pytest
from ai.models import ImportDraft
from ai.services import imports, recognition, review

from .test_import_recognition import IMPORT_ID, enqueued, file_of, parsed_events, registered, run  # noqa: F401

LETTER = "Уважаемые партнёры! Сообщаем о переносе нашего офиса.".encode()


def goods(*prices: str) -> list[dict]:
    return [{"Наименование": f"Позиция {index}", "Цена": price} for index, price in enumerate(prices, start=1)]


@pytest.fixture
def model_rows(monkeypatch):
    """Подмена разбора прайса моделью; ключ — строки, которые она «прочитала»."""
    answer: dict = {"rows": []}
    monkeypatch.setattr(recognition, "_ai_ready", lambda: True)
    monkeypatch.setattr(recognition.price_list, "extract_price_rows", lambda *_: (answer["rows"], True))
    return answer


@pytest.mark.django_db
@pytest.mark.parametrize("rows", [goods("", ""), goods("150", "", ""), []])
def test_unrelated_document_with_a_price_hint_has_no_rows_and_no_apply(rows, model_rows, file_of):  # noqa: F811
    model_rows["rows"] = rows
    draft = run("letter.txt", LETTER, file_of, type_hint="price_list")
    assert (draft.state, draft.reason, draft.proposed_type_code) == ("awaiting_review", "type_unknown", None)
    assert draft.rows.count() == 0
    assert review.effective_type(draft) is None, "подсказка точки входа не возвращается через эффективный тип"
    view = review.read(draft)
    assert (view["type"]["code"], view["can_apply"], view["rows"]) == (None, False, [])
    [event] = parsed_events()
    assert event["data"]["proposed_type_code"] is None
    assert (event["data"]["state"], event["data"]["reason"]) == ("awaiting_review", "type_unknown")
    with pytest.raises(review.ReviewError, match="apply_not_supported"):
        review.apply(IMPORT_ID, None, resolve_supplier=lambda *_: None)


@pytest.mark.django_db
def test_rows_with_prices_confirm_the_hint(model_rows, file_of):  # noqa: F811
    model_rows["rows"] = goods("150", "200.50", "")
    draft = run("price.txt", LETTER, file_of, type_hint="price_list")
    assert (draft.proposed_type_code, draft.rows.count(), draft.reason) == ("price_list", 3, "")


@pytest.mark.django_db
@pytest.mark.parametrize("way", ["review", "card"])
def test_a_type_chosen_by_a_person_is_not_second_guessed(
    way, model_rows, file_of, enqueued, django_capture_on_commit_callbacks  # noqa: F811
):
    model_rows["rows"] = goods("", "")
    run("catalogue.txt", LETTER, file_of, type_hint="price_list")
    enqueued.clear()
    with django_capture_on_commit_callbacks(execute=True):
        if way == "review":
            review.confirm_type(IMPORT_ID, "price_list")
        else:
            assert imports.apply_reread({"import_id": str(IMPORT_ID), "type_code": "price_list"}) is True
    assert enqueued == [IMPORT_ID]
    assert imports.run_parse(IMPORT_ID) is True
    draft = review.load(IMPORT_ID)
    assert (draft.state, draft.proposed_type_code, draft.rows.count()) == ("awaiting_review", "price_list", 2)
    assert review.effective_type(draft) == "price_list"


@pytest.mark.django_db
def test_a_table_read_by_code_keeps_the_hint(file_of):  # noqa: F811
    from .test_import_recognition import xlsx

    draft = run("catalogue.xlsx", xlsx([{"Наименование": "Задвижка"}]), file_of, type_hint="price_list")
    assert (draft.proposed_type_code, draft.rows.count()) == ("price_list", 1)


@pytest.mark.django_db
@pytest.mark.parametrize("way", ["review", "card"])
def test_a_chosen_type_survives_a_failed_reading_and_a_reread(
    way, model_rows, file_of, enqueued, monkeypatch, django_capture_on_commit_callbacks  # noqa: F811
):
    model_rows["rows"] = goods("", "")
    run("catalogue.txt", LETTER, file_of, type_hint="price_list")
    monkeypatch.setattr(recognition, "_ai_ready", lambda: False)
    with django_capture_on_commit_callbacks(execute=True):
        if way == "review":
            review.confirm_type(IMPORT_ID, "price_list")
        else:
            assert imports.apply_reread({"import_id": str(IMPORT_ID), "type_code": "price_list"}) is True
    assert imports.run_parse(IMPORT_ID) is True
    assert review.load(IMPORT_ID).reason == "ai_unavailable"

    monkeypatch.setattr(recognition, "_ai_ready", lambda: True)
    # «Прочитать заново» не называет тип
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread({"import_id": str(IMPORT_ID)}) is True
    assert imports.run_parse(IMPORT_ID) is True
    draft = review.load(IMPORT_ID)
    assert (draft.reason, draft.proposed_type_code, draft.rows.count()) == ("", "price_list", 2)


def _donor(rows: list[dict], origin: str) -> None:
    ImportDraft.objects.create(
        import_id=uuid.uuid4(),
        number="IMPORT-1",
        file_name="letter.txt",
        file_sha256=registered()["file"]["sha256"],
        source_kind="platform",
        author_kind="employee",
        author_ref=1,
        state="awaiting_review",
        proposed_type_code="price_list",
        recognized_rows=[{"origin": origin, "values": row} for row in rows],
    )


@pytest.mark.django_db
def test_rows_taken_from_another_import_of_the_file_pass_the_same_check(model_rows, file_of):  # noqa: F811
    _donor(goods("", ""), "proposed")
    draft = run("letter.txt", LETTER, file_of, type_hint="price_list")
    assert (draft.reason, draft.proposed_type_code, draft.rows.count()) == ("type_unknown", None, 0)


@pytest.mark.django_db
def test_priced_rows_of_another_import_are_taken(model_rows, file_of):  # noqa: F811
    _donor(goods("10", "20"), "proposed")
    model_rows["rows"] = []
    draft = run("letter.txt", LETTER, file_of, type_hint="price_list")
    assert (draft.reason, draft.proposed_type_code, draft.rows.count()) == ("", "price_list", 2)
