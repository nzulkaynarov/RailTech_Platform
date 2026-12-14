"""Шапка письма в единой службе распознавания (ЗАЯВКА-ПИСЬМО L1): сначала код читает всё, что читается кодом, модель
дополняет остальное с пометкой «предложено»; контрагента находит сопоставитель, идентификатор компании от модели не
принимается; «Строгая» политика скан в модель не пускает."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from ai.services.context import trace_scope
from ai.services.letter import (
    clean_fields,
    dates_in,
    due_in,
    names_in,
    phones_in,
    read_by_code,
    read_header,
    reference_in,
    signature_in,
    tax_ids_in,
)
from ai.services.recognition import TYPE_LETTER, TYPE_REQUEST, recognize
from parties.models import Company, Contact

TODAY = date(2026, 12, 2)
LETTER = (
    "ООО «Ромашка Трейд»\nИНН 300100200\nисх. № 15/2 от 01.12.2026\n\n"
    "Просим направить коммерческое предложение на подшипники 6205 до 20.12.2026.\n"
    "Контакт: Иван Петров, ivan@romashka.uz, тел. +998 90 123-45-67\n\n"
    "Генеральный директор\nИванов И.И."
)
MODEL_REPLY = {
    "sender_name": "Совсем Другая Организация",
    "sender_ref_number": "999",
    "sender_ref_date": "2026-11-11",
    "subject": "Запрос КП на подшипники 6205",
    "summary": "Просят направить коммерческое предложение на подшипники.",
    "kind": "request",
    "document_due": "2026-12-30",
    "contact_name": None,
    "contact_position": None,
    "contact_phone": None,
    "registration_number": None,
    "country": None,
}


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr("ai.services.letter.timezone.localdate", lambda: TODAY)


@pytest.fixture
def ready(fake_gateway, monkeypatch):
    monkeypatch.setattr("ai.services.recognition.is_enabled", lambda _name: True)
    return fake_gateway


@pytest.fixture
def romashka(db):
    firm = Company.objects.create(name="ООО Ромашка Трейд", inn="300100200")
    Contact.objects.create(company=firm, name="Иван", email="ivan@romashka.uz")
    return firm


def letter(text: str, *, policy: str = "business", name: str = "letter.txt"):
    return recognize(text.encode(), name, type_hint=TYPE_LETTER, policy=policy)


# ── код читает сам ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_code_reads_reference_number_and_date():
    assert reference_in("Исх. № 12/34 от 01.12.2026", TODAY) == ("12/34", "2026-12-01")
    assert reference_in("исх. 7-А от 1 декабря 2026 г.", TODAY) == ("7-А", "2026-12-01")
    assert reference_in("Ref: ABC-12 dated 01.12.2026", TODAY) == ("ABC-12", "2026-12-01")
    assert reference_in("№ 15/2 от 01.12.2026", TODAY) == ("15/2", "2026-12-01")
    assert reference_in("Исх. № 5", TODAY) == ("5", "")
    assert reference_in("Исх. Иванову", TODAY) is None
    assert reference_in("Исх. № 5 от 01.01.2030", TODAY) == ("5", ""), "дата из будущего — не дата письма"


def test_code_reads_dates_and_the_due_date():
    assert dates_in("от 01.12.2026, до 20.12.2026 и 5 января 2027") == ["2026-12-01", "2026-12-20", "2027-01-05"]
    assert due_in("Просим ответить не позднее 20.12.2026.", TODAY) == date(2026, 12, 20)
    assert due_in("Просим ответить в течение 5 дней.", TODAY) == TODAY + timedelta(days=5)
    assert due_in("Просим ответить в течение 3 рабочих дней.", date(2026, 12, 4)) == date(2026, 12, 9)
    assert due_in("Поставка с 20.12.2026.", TODAY) is None, "без просьбы ответить дата — не срок"


def test_code_reads_phones_but_not_tax_numbers_or_dates():
    text = "ИНН 300100200, исх. № 15 от 01.12.2026, тел. 71 233-45-67, моб: +998 90 123-45-67"
    assert phones_in(text) == ["71 233-45-67", "+998 90 123-45-67"]


def test_code_reads_organizations_with_the_legal_form():
    assert names_in("Письмо от ООО «Ромашка» и АО Пример Групп, а также Example Trade LLC.") == [
        "ООО «Ромашка»",
        "АО Пример Групп",
        "Example Trade LLC",
    ]


def test_code_reads_the_signature_block_on_one_line_and_on_two():
    assert signature_in("С уважением,\nГенеральный директор Иванов И.И.") == ("Генеральный директор", "Иванов И.И.")
    assert signature_in("С уважением,\nДиректор\nПётр Сидоров") == ("Директор", "Пётр Сидоров")
    assert signature_in("Manager — John Smith") == ("Manager", "John Smith")
    assert signature_in("Просим направить предложение") is None


def test_stir_and_tax_id_labels_are_read_and_pinfl_is_not():
    assert tax_ids_in("СТИР 300100200") == ["300100200"]
    assert tax_ids_in("Tax ID: 300100201, ПИНФЛ 31234567890123") == ["300100201"]
    assert tax_ids_in("ИНН: 300100200, STIR 300100200, TIN 300100202") == ["300100200", "300100202"]


def test_read_by_code_collects_every_field_from_the_letter():
    read = read_by_code(LETTER, TODAY)
    assert read == {
        "tax_id": "300100200",
        "sender_ref_number": "15/2",
        "sender_ref_date": "2026-12-01",
        "document_due": "2026-12-20",
        "sender_name": "ООО «Ромашка Трейд»",
        "contact_position": "Генеральный директор",
        "contact_name": "Иванов И.И.",
        "contact_phone": "+998 90 123-45-67",
    }


# ── код первый, модель — только остальное ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_model_fills_only_what_the_code_did_not_read_and_never_replaces_it(romashka, ready):
    ready.reply_json({**MODEL_REPLY, "company_id": 999999})
    result = letter(LETTER)

    assert result.type_code == "letter_in" and result.rows == [] and result.state == "awaiting_review"
    fields = result.header["fields"]
    assert fields["sender_ref_number"] == {"value": "15/2", "origin": "document"}, "номер прочитал код"
    assert fields["sender_ref_date"]["value"] == "2026-12-01" and fields["document_due"]["value"] == "2026-12-20"
    assert fields["sender_name"]["value"] == "ООО «Ромашка Трейд»" and fields["sender_name"]["origin"] == "document"
    assert fields["subject"] == {"value": "Запрос КП на подшипники 6205", "origin": "proposed"}
    assert fields["kind"]["origin"] == "proposed"
    assert "company_id" not in fields, "идентификатор от модели не принимается"
    assert "tax_id" in ready.user_text(0) or "sender_ref_number" in ready.user_text(
        0
    ), "модель знает, что уже прочитано"
    assert result.header["party"]["company_id"] == romashka.pk
    assert ready.last_body["metadata"]["passport"]["function"] == "letter_header"


@pytest.mark.django_db
def test_without_the_model_the_header_is_what_the_code_read_and_the_reason_is_named(romashka, settings):
    settings.AI_IMPORT_ENABLED = False
    result = letter("Исх. № 12/34 от 01.12.2026\nИНН 300100200\nПросим ответить до 20.12.2026.")
    assert result.reason == "ai_unavailable" and result.proposals_count == 0
    fields = result.header["fields"]
    assert fields["sender_ref_number"] == {"value": "12/34", "origin": "document"}
    assert fields["sender_ref_date"]["value"] == "2026-12-01"
    assert fields["document_due"]["value"] == "2026-12-20"
    assert {item["origin"] for item in fields.values()} == {"document"}
    assert result.header["party"]["company_id"] == romashka.pk, "контрагент находится и без модели"


@pytest.mark.django_db
def test_exhausted_budget_keeps_the_code_part(romashka, ready):
    ready.reply_budget_exceeded()
    result = letter(LETTER)
    assert result.reason == "ai_budget_exhausted"
    assert result.header["fields"]["sender_ref_number"]["value"] == "15/2"
    assert result.header["party"]["company_id"] == romashka.pk


@pytest.mark.django_db
def test_gmail_sender_with_the_company_in_the_signature_and_no_such_company_keeps_the_name_without_the_model(settings):
    """Отправитель с gmail, в подписи АО «Пример», такой компании в базе нет: кандидатов нет, название сохранено."""
    settings.AI_IMPORT_ENABLED = False
    result = letter("Добрый день! Просим цены.\n\nС уважением,\nАО «Пример»\nпочта: buyer@gmail.com")
    assert result.header["fields"]["sender_name"] == {"value": "АО «Пример»", "origin": "document"}
    party = result.header["party"]
    assert party["state"] == "none" and party["candidates"] == []
    assert party["facts"]["name"] == "АО «Пример»" and party["facts"]["emails"] == ["buyer@gmail.com"]
    assert result.header["domains"] == []


@pytest.mark.django_db
def test_stir_line_gives_the_tax_number_and_the_company(settings):
    settings.AI_IMPORT_ENABLED = False
    firm = Company.objects.create(name="Пример", inn="300100200")
    result = letter("АО «Другое»\nСТИР 300100200")
    assert result.header["party"]["company_id"] == firm.pk
    assert result.header["party"]["candidates"][0]["reason"] == "tax_id"


@pytest.mark.django_db
def test_two_different_tax_ids_in_the_text_are_not_guessed(romashka, settings):
    settings.AI_IMPORT_ENABLED = False
    Company.objects.create(name="Другая", inn="300100999")
    result = letter("ИНН 300100200 и ИНН 300100999")
    assert result.header["tax_ids"] == ["300100200", "300100999"]
    assert result.header["party"]["state"] == "none"


@pytest.mark.django_db
def test_strict_policy_sends_no_scan_of_a_letter(ready):
    result = recognize(b"\x89PNG fake", "scan.png", type_hint=TYPE_LETTER, policy="strict")
    assert ready.calls == 0 and result.reason == "ai_policy_strict_scan"
    assert result.header["party"]["state"] == "none"


@pytest.mark.django_db
def test_strict_policy_masks_the_letter_text_before_the_model(ready):
    ready.reply_json(MODEL_REPLY)
    with trace_scope("import-1", job_feature="import", pii_policy="strict", user_label="crm-user-1"):
        letter(f"{LETTER}\nпаспорт AA1234567, ivan@romashka.uz", policy="strict")
    sent = ready.user_text(0)
    assert "AA1234567" not in sent and "ivan@romashka.uz" not in sent and "подшипники" in sent


@pytest.mark.django_db
def test_a_request_gets_the_header_too(romashka, ready):
    ready.reply_json({"items": []})
    ready.reply_json(MODEL_REPLY)
    result = recognize(
        "ИНН 300100200\nисх. № 15/2 от 01.12.2026\nПодшипник 6205".encode(),
        "request.txt",
        type_hint=TYPE_REQUEST,
        policy="business",
    )
    assert result.type_code == "request"
    assert result.header["fields"]["sender_ref_number"]["value"] == "15/2"
    assert result.header["party"]["company_id"] == romashka.pk


@pytest.mark.django_db
def test_a_price_list_has_no_header(ready):
    ready.reply_json({"rows": []})
    result = recognize(b"x", "price.txt", type_hint="price_list", policy="business")
    assert result.header == {}


def test_clean_fields_drops_implausible_values():
    cleaned = clean_fields(
        {
            "sender_name": "  X " + "я" * 400,
            "kind": "Weird",
            "sender_ref_date": (TODAY + timedelta(days=30)).isoformat(),
            "document_due": "2019-01-01",
            "subject": "",
            "summary": None,
        },
        TODAY,
    )
    assert set(cleaned) == {"sender_name"} and len(cleaned["sender_name"]) == 255


def test_read_header_without_text_and_model_is_empty():
    header, reason = read_header(None, use_model=False, today=TODAY)
    assert header["fields"] == {} and reason is None
