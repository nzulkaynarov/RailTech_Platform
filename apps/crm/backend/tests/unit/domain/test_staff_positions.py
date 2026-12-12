"""Должности сотрудников: показ по языку и очередь «не из справочника» (DM-POSITIONS-1)."""

from app.domain.staff_positions import (
    StaffPosition,
    display,
    find,
    label,
    norm_text,
    offered,
    unlisted,
)

NAMES = {"ru": "Инженер", "uz": "Muhandis", "en": "Engineer"}


def test_chosen_position_is_shown_in_the_reader_language() -> None:
    assert display("Инженер", NAMES, "uz") == "Muhandis"
    assert display("Инженер", NAMES, "en") == "Engineer"
    assert display("Инженер", NAMES, "ru") == "Инженер"


def test_empty_translation_falls_back_to_russian_not_to_empty() -> None:
    names = {"ru": "Инженер", "uz": "", "en": "  "}
    assert display("Инженер", names, "uz") == "Инженер"
    assert display("Инженер", names, "en") == "Инженер"
    assert label(names, "fr") == "Инженер"  # неизвестный язык — русский


def test_title_always_follows_the_language_not_always_russian() -> None:
    assert display("Инженер", NAMES, "en") != display("Инженер", NAMES, "ru")


def test_no_code_means_the_old_string_as_is() -> None:
    assert display("  Старший менеджер ", None, "uz") == "Старший менеджер"
    assert display("", None, "en") is None
    assert display(None, None, "en") is None


def test_find_and_offered_hide_disabled_values() -> None:
    items = [
        StaffPosition("b", "Бухгалтер", sort_order=20),
        StaffPosition("a", "Водитель", is_active=False, sort_order=10),
        StaffPosition("c", "Инженер", sort_order=5),
    ]
    assert [p.code for p in offered(items)] == ["c", "b"]
    assert find("a", items) is not None  # выключенная остаётся для тех, у кого выбрана
    assert find("", items) is None
    assert find("zzz", items) is None


def test_queue_groups_case_and_edge_spaces_and_counts() -> None:
    rows = unlisted(["Инженер", " инженер ", "ИНЖЕНЕР", "Бухгалтер", None, "", "   "])
    assert rows == [("Инженер", 3), ("Бухгалтер", 1)]


def test_norm_text_ignores_case_and_inner_spacing() -> None:
    assert norm_text("  Главный   инженер ") == norm_text("главный инженер")
