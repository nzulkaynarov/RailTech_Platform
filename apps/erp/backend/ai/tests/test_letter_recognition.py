"""Шапка письма в единой службе распознавания (ЗАЯВКА-ПИСЬМО L1): код читает номер и адреса, модель предлагает шапку,
контрагента находит сопоставитель, идентификатор компании от модели не принимается; «Строгая» скан в модель не пускает."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from ai.models import AIPolicyProjection, ImportDraft
from ai.services import ai_policy, imports
from ai.services.letter import clean_fields, tax_ids_in
from ai.tests.test_import_recognition import enqueued, file_of, parsed_events, registered, set_policy  # noqa: F401
from parties.models import Company, Contact

IMPORT_ID = uuid.UUID("3f6c9b2e-41a7-4d85-9e0b-7c2a5d8f1b64")
LETTER = (
    "ООО «Ромашка Трейд»\nИНН 300100200\nисх. № 15/2 от 01.12.2026\n\n"
    "Просим направить коммерческое предложение на подшипники 6205 до 20.12.2026.\n"
    "Контакт: Иван Петров, ivan@romashka.uz"
)
MODEL_REPLY = {
    "sender_name": "ООО «Ромашка Трейд»",
    "sender_ref_number": "15/2",
    "sender_ref_date": "2026-12-01",
    "subject": "Запрос КП на подшипники 6205",
    "summary": "Просят направить коммерческое предложение на подшипники.",
    "kind": "request",
    "document_due": "2026-12-20",
}


def read_letter(name: str, content: bytes, file_of, *, policy: str = "business") -> ImportDraft:  # noqa: F811
    set_policy(policy)
    file_of(name, content)
    imports.apply_registered(registered(name=name, type_hint="letter"))
    assert imports.run_parse(IMPORT_ID) is True
    return ImportDraft.objects.get(import_id=IMPORT_ID)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr("ai.services.letter.timezone.localdate", lambda: date(2026, 12, 2))


@pytest.fixture
def romashka(db):
    firm = Company.objects.create(name="ООО Ромашка Трейд", inn="300100200")
    Contact.objects.create(company=firm, name="Иван", email="ivan@romashka.uz")
    return firm


@pytest.mark.django_db
def test_letter_header_is_proposed_by_the_model_and_the_company_comes_from_the_database(
    romashka, enqueued, file_of, fake_gateway  # noqa: F811
):
    fake_gateway.reply_json({**MODEL_REPLY, "company_id": 999999})  # лишнее поле от модели
    draft = read_letter("letter.txt", LETTER.encode(), file_of)

    assert draft.state == "awaiting_review" and draft.proposed_type_code == "letter" and draft.rows_count == 0
    fields = draft.header["fields"]
    assert fields["tax_id"] == {"value": "300100200", "origin": "document"}, "номер читает код"
    assert fields["subject"] == {"value": "Запрос КП на подшипники 6205", "origin": "proposed"}
    assert fields["document_due"]["value"] == "2026-12-20" and fields["kind"]["value"] == "request"
    assert draft.header["party"]["state"] == "matched" and draft.header["party"]["company_id"] == romashka.pk
    assert draft.header["party"]["basis"] == "tax_id"
    assert "company_id" not in fields, "идентификатор от модели не принимается"
    assert draft.proposals_count == 7, "семь полей шапки предложила модель, номер прочитал код"
    assert fake_gateway.last_body["metadata"]["mask_input"] is True
    assert parsed_events()[-1]["data"]["proposed_type_code"] == "letter"


@pytest.mark.django_db
def test_two_companies_behind_the_signals_are_offered_not_chosen(enqueued, file_of, fake_gateway):  # noqa: F811
    """Два контрагента на одном домене: оба показаны кандидатами, ни один не выбран."""
    for number, name in (("300100201", "Ромашка А"), ("300100202", "Ромашка Б")):
        Contact.objects.create(
            company=Company.objects.create(name=name, inn=number), name="X", email=f"p{number}@romashka.uz"
        )
    fake_gateway.reply_json({**MODEL_REPLY, "sender_name": None})
    draft = read_letter("letter.txt", b"Zapros\nIvan, new@romashka.uz", file_of)
    party = draft.header["party"]
    assert (party["state"], party["basis"]) == ("ambiguous", "domain") and party["company_id"] is None
    assert {c["inn"] for c in party["candidates"]} == {"300100201", "300100202"}
    assert draft.header["domains"] == ["romashka.uz"]


@pytest.mark.django_db
def test_two_different_tax_ids_in_the_text_are_not_guessed(romashka, enqueued, file_of, fake_gateway):  # noqa: F811
    Company.objects.create(name="Другая", inn="300100999")
    fake_gateway.reply_json({**MODEL_REPLY, "sender_name": None})
    draft = read_letter("letter.txt", "ИНН 300100200 и ИНН 300100999".encode(), file_of)
    assert draft.header["tax_ids"] == ["300100200", "300100999"]
    assert draft.header["party"]["state"] == "none"


@pytest.mark.django_db
def test_without_the_model_the_header_is_what_the_code_read_and_the_reason_is_named(
    romashka, enqueued, file_of, settings  # noqa: F811
):
    settings.AI_IMPORT_ENABLED = False
    draft = read_letter("letter.txt", LETTER.encode(), file_of)
    assert draft.reason == "ai_unavailable" and draft.proposals_count == 0
    assert set(draft.header["fields"]) == {"tax_id"}
    assert draft.header["party"]["company_id"] == romashka.pk, "контрагент находится и без модели"


@pytest.mark.django_db
def test_exhausted_budget_keeps_the_code_part(romashka, enqueued, file_of, fake_gateway):  # noqa: F811
    fake_gateway.reply_budget_exceeded()
    draft = read_letter("letter.txt", LETTER.encode(), file_of)
    assert draft.reason == "ai_budget_exhausted" and draft.proposals_count == 0
    assert draft.header["party"]["company_id"] == romashka.pk


@pytest.mark.django_db
def test_strict_policy_sends_no_scan_of_a_letter(enqueued, file_of, fake_gateway):  # noqa: F811
    draft = read_letter("scan.png", b"\x89PNG fake", file_of, policy="strict")
    assert fake_gateway.calls == 0 and draft.reason == "ai_policy_strict_scan"
    assert draft.header["party"]["state"] == "none"


@pytest.mark.django_db
def test_strict_policy_masks_the_letter_text_before_the_model(enqueued, file_of, fake_gateway):  # noqa: F811
    fake_gateway.reply_json(MODEL_REPLY)
    read_letter("letter.txt", f"{LETTER}\nпаспорт AA1234567, ivan@romashka.uz".encode(), file_of, policy="strict")
    sent = fake_gateway.user_text(0)
    assert "AA1234567" not in sent and "ivan@romashka.uz" not in sent and "подшипники" in sent


@pytest.mark.django_db
def test_without_a_policy_projection_a_letter_behaves_as_strict(enqueued, file_of, fake_gateway):  # noqa: F811
    AIPolicyProjection.objects.all().delete()
    file_of("scan.png", b"\x89PNG fake")
    imports.apply_registered(registered(name="scan.png", type_hint="letter"))
    imports.run_parse(IMPORT_ID)
    assert fake_gateway.calls == 0
    assert ai_policy.current_policy() != "business"


def test_clean_fields_drops_implausible_values():
    today = date(2026, 12, 2)
    cleaned = clean_fields(
        {
            "sender_name": "  X " + "я" * 400,
            "kind": "Weird",
            "sender_ref_date": (today + timedelta(days=30)).isoformat(),
            "document_due": "2019-01-01",
            "subject": "",
            "summary": None,
        },
        today,
    )
    assert set(cleaned) == {"sender_name"} and len(cleaned["sender_name"]) == 255


def test_tax_ids_take_org_numbers_only_not_pinfl():
    assert tax_ids_in("ИНН: 300100200, ПИНФЛ 31234567890123, STIR 300100200, TIN 300100201") == [
        "300100200",
        "300100201",
    ]
