"""Приём импорта из EDS и чтение файла (ADR-0034 §4 п. 2, §8; ИМП-1б).

Повтор события не создаёт второго черновика; задание читает файл, сохраняет строки с постоянными id и публикует
`erp.import.parsed` в одной транзакции; текст перед моделью маскируется по политике, без проекции — как «Строгая»; при
«Строгой» скан в модель не уходит; исчерпанный бюджет и недоступный ИИ — чтение кодом без поддельных предложений.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest
from ai.models import AIPolicyProjection, ImportDraft, ImportDraftRow
from ai.services import ai_policy, imports
from ai.services.recognition import Recognition, detect_type
from django.utils import timezone
from integration.bus import get_bus
from integration.services import eds_files
from integration.tests import bus_support
from rt_bus.django.models import Outbox

IMPORT_ID = uuid.UUID("3f6c9b2e-41a7-4d85-9e0b-7c2a5d8f1b64")
PARSED = "uz.railtech.erp.import.parsed.v1"
PASSPORT = "AA1234567"
PINFL = "31234567890123"
PHONE = "+998 90 123 45 67"
PERSONAL = f"Контакт: паспорт {PASSPORT}, ПИНФЛ {PINFL}, тел. {PHONE}"


def registered(
    import_id: uuid.UUID = IMPORT_ID, *, name: str = "request.txt", type_hint: str | None = "request"
) -> dict:
    return {
        "import_id": str(import_id),
        "number": "IMP-2026-0001",
        "type_hint": type_hint,
        "file": {
            "eds_file_id": str(uuid.uuid4()),
            "version": 1,
            "name": name,
            "content_type": "application/octet-stream",
            "size": 10,
            "sha256": "a" * 64,
        },
        "source": {"kind": "platform", "ref": None},
        "author": {"kind": "employee", "ref": 5},
    }


@pytest.fixture
def enqueued(monkeypatch):
    jobs: list[uuid.UUID] = []
    monkeypatch.setattr(imports, "enqueue_parse", jobs.append)
    return jobs


@pytest.fixture
def file_of(monkeypatch):
    """Подмена чтения файла у EDS: что вернуть для импорта."""

    def put(name: str, content: bytes | None) -> None:
        monkeypatch.setattr(
            eds_files, "fetch_import_file", lambda _import_id: None if content is None else (name, content)
        )

    return put


def xlsx(rows: list[dict]) -> bytes:
    buffer = BytesIO()
    pd.DataFrame(rows).to_excel(buffer, index=False)
    return buffer.getvalue()


def run(file_name: str, content: bytes | None, file_of, *, type_hint: str | None = "request") -> ImportDraft:
    file_of(file_name, content)
    imports.apply_registered(registered(name=file_name, type_hint=type_hint))
    assert imports.run_parse(IMPORT_ID) is True
    return ImportDraft.objects.get(import_id=IMPORT_ID)


HEADER_REPLY = {
    key: None
    for key in (
        "sender_name",
        "sender_ref_number",
        "sender_ref_date",
        "subject",
        "summary",
        "kind",
        "document_due",
        "contact_name",
        "contact_position",
        "contact_phone",
        "registration_number",
        "country",
    )
}


def set_policy(policy: str) -> None:
    assert ai_policy.apply_policy_changed({"pii_policy": policy, "changed_at": "2026-12-01T09:00:00Z"})


def parsed_events() -> list[dict]:
    return [e for e in bus_support.published() if e["type"] == PARSED]


# ── приём: повтор не создаёт второго черновика ────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_replay_of_registered_creates_one_draft_and_one_job(enqueued, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        first, created = imports.apply_registered(registered())
    with django_capture_on_commit_callbacks(execute=True):
        again, created_again = imports.apply_registered(registered())  # то же событие или новое с тем же import_id
        renumbered, _ = imports.apply_registered({**registered(), "number": "IMPORT-9"})
    assert (created, created_again) == (True, False)
    assert first.pk == again.pk == renumbered.pk
    assert ImportDraft.objects.filter(import_id=IMPORT_ID).count() == 1
    assert enqueued == [IMPORT_ID]
    assert ImportDraft.objects.get().number == "IMP-2026-0001", "номер для показа, ключ — import_id"


@pytest.mark.django_db
def test_registered_through_the_bus_receiver_is_deduplicated_by_event_id(
    enqueued, monkeypatch, django_capture_on_commit_callbacks
):
    from integration.tests.test_bus_wiring import signed_post
    from rt_bus.django.models import Inbox

    monkeypatch.setenv("RT_BUS_SECRET_EDS_ERP", "e" * 64)
    bus = get_bus()
    monkeypatch.setattr(bus, "enqueue", bus.process_inbox)
    envelope = json.loads(
        (Path(os.environ["RT_BUS_CONTRACTS_DIR"]) / "eds/examples/import.registered.v1.json").read_text(
            encoding="utf-8"
        )
    )
    envelope["id"] = str(uuid.uuid4())
    envelope["time"] = timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    with django_capture_on_commit_callbacks(execute=True):
        assert signed_post(envelope, secret="e" * 64, publisher="eds").json()["status"] == "received"
    assert signed_post(envelope, secret="e" * 64, publisher="eds").json()["status"] == "duplicate"
    assert Inbox.objects.get(event_id=envelope["id"]).status == "processed"
    assert ImportDraft.objects.count() == 1 and len(enqueued) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("ref", ["legacy:price", "legacy:request"])
def test_legacy_entry_import_gets_no_draft_no_read_and_no_state_of_its_own(
    ref, enqueued, file_of, fake_gateway, django_capture_on_commit_callbacks
):
    """ИМП-1г-2: импорт прежнего входа («Загрузить прайс», «Разобрать заявку») уже разбирает прежний путь — второго черновика
    и второго чтения файла нет. Состояние регистрация не публикует: «Ждёт проверки» или «Не прочитан» сообщает чтение
    файла прежним путём (`legacy_read`), до этого импорт честно «Разбирается»."""
    data = {**registered(), "source": {"kind": "platform", "ref": ref}}
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_registered(data) == (None, False)
        assert imports.apply_registered({**data, "number": "IMPORT-9"}) == (None, False)
    assert ImportDraft.objects.count() == 0
    assert ImportDraftRow.objects.count() == 0
    assert enqueued == [], "чтение файла не ставится"
    assert imports.run_parse(IMPORT_ID) is False
    assert fake_gateway.calls == 0, "модель не вызывалась"
    assert parsed_events() == [], "итога чтения регистрация не публикует"


@pytest.mark.django_db
def test_ordinary_platform_import_with_a_plain_source_still_gets_a_draft(enqueued, django_capture_on_commit_callbacks):
    data = {**registered(), "source": {"kind": "platform", "ref": "mail-17"}}
    with django_capture_on_commit_callbacks(execute=True):
        draft, created = imports.apply_registered(data)
    assert created and draft is not None and enqueued == [IMPORT_ID]


# ── чтение: строки, событие, одна транзакция ──────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_job_reads_a_price_table_by_code_and_publishes_parsed_once(enqueued, file_of, fake_gateway):
    table = xlsx([{"Наименование": "Болт М12", "Цена": "150.50"}, {"Наименование": "Гайка М12", "Цена": "20"}])
    draft = run("price.xlsx", table, file_of, type_hint=None)

    assert (draft.state, draft.proposed_type_code, draft.rows_count, draft.proposals_count) == (
        "awaiting_review",
        "price_list",
        2,
        0,
    )
    assert fake_gateway.calls == 0, "таблицу читает код, модель не зовётся"
    rows = list(ImportDraftRow.objects.filter(draft=draft))
    assert [r.data["origin"] for r in rows] == ["document", "document"]
    assert all(isinstance(r.pk, uuid.UUID) for r in rows), "у строки постоянный id, а не порядковый номер"
    event = parsed_events()
    assert len(event) == 1
    bus_support.assert_matches_contract(event[0])
    assert event[0]["data"] == {
        "import_id": str(IMPORT_ID),
        "part_id": None,
        "state": "awaiting_review",
        "proposed_type_code": "price_list",
        "rows_count": 2,
        "proposals_count": 0,
        "reason": None,
    }
    assert imports.run_parse(IMPORT_ID) is False, "повторный запуск не читает и не публикует второй раз"
    assert len(parsed_events()) == 1 and ImportDraftRow.objects.filter(draft=draft).count() == 2


@pytest.mark.django_db
def test_parsed_event_and_draft_update_are_one_transaction(file_of, monkeypatch):
    file_of("price.xlsx", xlsx([{"Наименование": "Болт", "Цена": "1"}]))
    imports.apply_registered(registered(name="price.xlsx", type_hint=None))

    def boom(*_args, **_kwargs):
        raise RuntimeError("bus down")

    monkeypatch.setattr(get_bus(), "publish", boom)
    with pytest.raises(RuntimeError, match="bus down"):
        imports.run_parse(IMPORT_ID)
    draft = ImportDraft.objects.get(import_id=IMPORT_ID)
    assert draft.state == "parsing", "черновик не обновился без события"
    assert not ImportDraftRow.objects.filter(draft=draft).exists(), "строки откатились вместе с событием"
    assert not Outbox.objects.filter(type=PARSED).exists()


@pytest.mark.django_db
def test_empty_unsupported_and_missing_files_are_unreadable_with_a_reason(enqueued, file_of):
    assert run("empty.txt", b"", file_of).reason == "file_empty"
    ImportDraft.objects.all().delete()
    assert run("pack.zip", b"PK\x03\x04", file_of).reason == "file_unsupported"
    ImportDraft.objects.all().delete()
    assert run("gone.txt", None, file_of).reason == "file_unavailable"
    assert {e["data"]["state"] for e in parsed_events()} == {"unreadable"}


@pytest.mark.django_db
def test_eds_outage_leaves_the_import_parsing_for_the_retry(enqueued, monkeypatch):
    imports.apply_registered(registered())

    def down(_import_id):
        raise eds_files.EdsFileUnavailable("HTTP 503")

    monkeypatch.setattr(eds_files, "fetch_import_file", down)
    with pytest.raises(eds_files.EdsFileUnavailable):
        imports.run_parse(IMPORT_ID)
    assert ImportDraft.objects.get().state == "parsing" and not parsed_events()
    assert imports.mark_unreadable(IMPORT_ID, "file_unavailable") is True
    assert parsed_events()[0]["data"]["reason"] == "file_unavailable"


# ── политика защиты данных ────────────────────────────────────────────────────────────────────────────────────────────


def _sent_text(fake_gateway) -> str:
    return "\n".join(fake_gateway.user_text(i) for i in range(fake_gateway.calls))


@pytest.mark.django_db
@pytest.mark.parametrize("policy", ["business", "strict"])
def test_personal_data_from_the_file_is_hidden_by_the_shared_client(enqueued, file_of, fake_gateway, policy):
    """Маска — клиента шлюза `rt-ai` (ADR-0035 §2), обратимая: до модели уходят токены. «Деловая» скрывает паспорт и ПИНФЛ,
    телефон остаётся; «Строгая» скрывает и телефон."""
    set_policy(policy)
    fake_gateway.reply_json({"items": []})
    fake_gateway.reply_json(HEADER_REPLY)  # шапка заявки — второй вызов, тот же путь маскирования
    run("request.txt", f"Болт М12 100 шт\n{PERSONAL}".encode(), file_of)

    sent = _sent_text(fake_gateway)
    assert fake_gateway.calls == 2 and "Болт М12" in sent
    assert PASSPORT not in sent and PINFL not in sent
    assert "[passport-1]" in sent and ("[pinfl-1]" in sent if policy == "business" else "[number-1]" in sent)
    assert (PHONE in sent) == (policy == "business")


def text_pdf(lines: list[str]) -> bytes:
    """Минимальный PDF с текстовым слоем (Helvetica, латиница)."""
    stream = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [5 0 R] /Count 1 >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 3 0 R /Resources << /Font << /F1 4 0 R >> >> >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


@pytest.mark.django_db
@pytest.mark.parametrize("hint", ["request", "price_list"])
def test_text_pdf_goes_to_the_gateway_as_text_not_as_the_file(enqueued, file_of, fake_gateway, hint):
    set_policy("business")
    fake_gateway.reply_json({"items": [], "rows": []})
    fake_gateway.reply_json(HEADER_REPLY)  # у заявки есть шапка (второй вызов), у прайса нет
    pdf = text_pdf(["Bolt M12 100 pcs", f"Passport {PASSPORT} PINFL {PINFL}"])
    run("request.pdf", pdf, file_of, type_hint=hint)

    assert fake_gateway.calls == (2 if hint == "request" else 1)
    body = json.dumps(fake_gateway.last_body["messages"])
    assert "Bolt M12" in _sent_text(fake_gateway), "модель получает текст файла"
    assert PASSPORT not in body and PINFL not in body, "«Деловая»: паспорт и ПИНФЛ скрывает клиент шлюза до отправки"
    assert "[passport-1]" in body and "[pinfl-1]" in body, "вместо них — токены, значения вернутся в ответе"
    assert base64.standard_b64encode(pdf).decode() not in body and '"file"' not in body, "сам PDF не уходит"
    assert fake_gateway.last_body["metadata"]["passport"]["function"] in ("letter_header", "price_list")


@pytest.mark.django_db
def test_pdf_without_a_text_layer_is_a_scan_and_goes_as_a_file_only_under_business(enqueued, file_of, fake_gateway):
    set_policy("business")
    fake_gateway.reply_json({"items": []})
    fake_gateway.reply_json(HEADER_REPLY)
    run("scan.pdf", text_pdf([]), file_of)
    assert fake_gateway.calls == 2 and '"file"' in json.dumps(fake_gateway.last_body["messages"])


@pytest.mark.django_db
def test_without_a_projection_the_service_behaves_as_strict(enqueued, file_of, fake_gateway):
    assert not AIPolicyProjection.objects.exists() and ai_policy.current_policy() == "strict"
    fake_gateway.reply_json({"items": []})
    run("request.txt", f"Болт М12\n{PERSONAL}".encode(), file_of)
    sent = _sent_text(fake_gateway)
    assert PASSPORT not in sent and PINFL not in sent and PHONE not in sent


@pytest.mark.django_db
def test_strict_policy_sends_no_scan_to_the_model_and_reads_by_code(enqueued, file_of, fake_gateway):
    set_policy("strict")
    draft = run("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, file_of)
    assert fake_gateway.calls == 0
    assert (draft.state, draft.rows_count, draft.proposals_count, draft.reason) == (
        "unreadable",  # строк нет: «Ждёт проверки» без действия — тупик, поэтому «Не прочитан» с причиной
        0,
        0,
        "ai_policy_strict_scan",
    )
    assert parsed_events()[0]["data"]["reason"] == "ai_policy_strict_scan"


@pytest.mark.django_db
def test_business_policy_may_send_a_scan_and_the_trace_has_no_file_content(enqueued, file_of, fake_gateway):
    set_policy("business")
    fake_gateway.reply_json(
        {
            "items": [
                {
                    "name": "Болт",
                    "name_canonical": "Болт",
                    "quantity": 2,
                    "unit": "шт",
                    "unit_code": "",
                    "mpn": "",
                    "gost_drawing": "",
                    "note": "",
                }
            ]
        }
    )
    fake_gateway.reply_json(HEADER_REPLY)
    draft = run("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, file_of)
    assert fake_gateway.calls == 2
    assert (draft.rows_count, draft.proposals_count) == (1, 1), "строки от модели помечены как предложенные"
    passport = fake_gateway.last_body["metadata"]["passport"]
    assert passport["session_id"] == str(IMPORT_ID), "сессия трейса — import_id"
    assert passport["author"] == {"kind": "employee", "id": "crm-user-5"}, "автор — идентификатор без имени"
    assert passport["record"] == {"kind": "import", "id": str(IMPORT_ID)}, "запись паспорта — сам импорт"
    assert "IMP-2026-0001" not in json.dumps(fake_gateway.last_body["messages"])


# ── ИИ недоступен ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_exhausted_budget_gives_a_code_only_result_without_fake_proposals(enqueued, file_of, fake_gateway):
    set_policy("business")
    fake_gateway.reply_budget_exceeded()
    draft = run("request.txt", b"Bolt M12 100 pcs", file_of)
    assert (draft.state, draft.rows_count, draft.proposals_count, draft.reason) == (
        "unreadable",
        0,
        0,
        "ai_budget_exhausted",
    )
    assert parsed_events()[0]["data"]["reason"] == "ai_budget_exhausted"


@pytest.mark.django_db
def test_ai_switched_off_reads_by_code_and_says_so(enqueued, file_of, settings):
    settings.AI_IMPORT_ENABLED = False
    set_policy("business")
    text = run("request.txt", b"Bolt M12 100 pcs", file_of)
    assert (text.rows_count, text.proposals_count, text.reason) == (0, 0, "ai_unavailable")
    ImportDraft.objects.all().delete()
    table = run("price.xlsx", xlsx([{"Наименование": "Болт", "Цена": "5"}]), file_of, type_hint=None)
    assert (table.rows_count, table.reason) == (1, ""), "таблицу код читает и без ИИ"


# ── определение типа кодом и проекция политики ───────────────────────────────────────────────────────────────────────


def test_type_is_detected_by_code_from_the_table_header():
    assert detect_type(xlsx([{"Наименование": "Болт", "Цена": "1"}]), "a.xlsx") == "price_list"
    assert detect_type(xlsx([{"Наименование": "Болт", "Количество": "3"}]), "a.xlsx") == "request"
    assert detect_type(xlsx([{"Код": "1"}]), "a.xlsx") is None
    assert detect_type(b"%PDF-1.4", "a.pdf") is None


@pytest.mark.django_db
def test_policy_projection_ignores_older_snapshots_and_bad_values():
    assert ai_policy.apply_policy_changed({"pii_policy": "business", "changed_at": "2026-12-01T09:00:00Z"})
    assert ai_policy.current_policy() == "business"
    assert not ai_policy.apply_policy_changed({"pii_policy": "strict", "changed_at": "2026-11-01T09:00:00Z"})
    assert ai_policy.current_policy() == "business", "опоздавшее событие не откатывает новое состояние"
    assert not ai_policy.apply_policy_changed({"pii_policy": "everything", "changed_at": "2026-12-02T09:00:00Z"})
    assert ai_policy.apply_policy_changed({"pii_policy": "strict", "changed_at": "2026-12-02T09:00:00Z"})
    assert ai_policy.current_policy() == "strict"


# ── без тупика: тип не определён, строк нет, «прочитать заново» ───────────────────────────────────────────────────────


def reread(type_code: str | None = None) -> dict:
    return {"import_id": str(IMPORT_ID), "type_code": type_code}


@pytest.mark.django_db
def test_unknown_type_is_unreadable_with_a_reason_instead_of_waiting_for_a_review_nobody_can_do(
    enqueued, file_of, fake_gateway
):
    note = run("note.txt", b"just some words", file_of, type_hint=None)
    assert (note.state, note.proposed_type_code, note.rows_count, note.reason) == (
        "unreadable",
        None,
        0,
        "type_unknown",
    )
    event = parsed_events()[0]
    bus_support.assert_matches_contract(event)
    assert (event["data"]["state"], event["data"]["reason"]) == ("unreadable", "type_unknown")
    assert fake_gateway.calls == 0


@pytest.mark.django_db
def test_known_type_without_rows_is_unreadable_not_an_empty_review(enqueued, file_of, settings):
    settings.AI_IMPORT_ENABLED = False
    stuck = run("scan.pdf", b"%PDF-1.4 no text", file_of, type_hint="price_list")
    assert (stuck.state, stuck.rows_count) == ("unreadable", 0)
    assert stuck.reason in {"ai_unavailable", "ai_policy_strict_scan", "no_rows"}
    assert stuck.proposed_type_code == "price_list"


@pytest.mark.django_db
def test_choosing_a_type_resets_the_result_and_reads_the_file_again_with_that_type(
    enqueued, file_of, django_capture_on_commit_callbacks
):
    table = xlsx([{"Наименование": "Болт М12", "Цена": "150.50"}])
    file_of("odd.xlsx", xlsx([{"alpha": "1", "beta": "2"}]))
    imports.apply_registered(registered(name="odd.xlsx", type_hint=None))
    assert imports.run_parse(IMPORT_ID) is True
    assert ImportDraft.objects.get().reason == "type_unknown"
    enqueued.clear()

    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread(reread("price_list")) is True
    draft = ImportDraft.objects.get()
    assert (draft.state, draft.type_hint, draft.reason, draft.rows_count) == ("parsing", "price_list", "", 0)
    assert enqueued == [IMPORT_ID]

    file_of("odd.xlsx", table)
    assert imports.run_parse(IMPORT_ID) is True
    draft.refresh_from_db()
    assert (draft.state, draft.proposed_type_code, draft.rows_count) == ("awaiting_review", "price_list", 1)
    assert [e["data"]["state"] for e in parsed_events()] == ["unreadable", "awaiting_review"]
    assert imports.run_parse(IMPORT_ID) is False


@pytest.mark.django_db
def test_reread_without_a_type_keeps_the_hint_and_drops_old_rows(enqueued, file_of, django_capture_on_commit_callbacks):
    run("price.xlsx", xlsx([{"Наименование": "Болт", "Цена": "1"}]), file_of, type_hint="price_list")
    assert ImportDraftRow.objects.count() == 1
    # прочитанное с тем же типом не перечитывается; «Прочитать заново» без типа — только после неудачного чтения
    assert imports.apply_reread(reread(None)) is False
    assert ImportDraft.objects.get().rows_count == 1
    ImportDraft.objects.update(state=ImportDraft.STATE_UNREADABLE, reason="read_failed")
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread(reread(None)) is True
    draft = ImportDraft.objects.get()
    assert (draft.state, draft.type_hint, draft.rows_count) == ("parsing", "price_list", 0)
    assert not ImportDraftRow.objects.exists(), "прежние строки сброшены: новое чтение не смешивается со старым"


@pytest.mark.django_db
def test_reread_for_an_import_without_a_draft_is_skipped(enqueued):
    assert imports.apply_reread(reread("request")) is False
    assert enqueued == []


@pytest.mark.django_db
def test_a_stale_result_of_the_old_hint_does_not_overwrite_the_newly_chosen_type(enqueued, file_of):
    """Мутация: убрать сравнение подсказки в `finish` — тест краснеет (старое чтение затирает выбор человека)."""
    file_of("odd.csv", b"alpha;beta\n1;2\n")
    imports.apply_registered(registered(name="odd.csv", type_hint=None))
    stale = Recognition("unreadable", reason="type_unknown")
    imports.apply_reread(reread("request"))  # человек выбрал тип, пока первое чтение ещё шло
    assert imports.finish(IMPORT_ID, stale, hint=None) is False
    draft = ImportDraft.objects.get()
    assert (draft.state, draft.type_hint) == ("parsing", "request")
    assert not parsed_events()


@pytest.mark.django_db
def test_reread_event_through_the_bus_receiver_reads_again(enqueued, monkeypatch, django_capture_on_commit_callbacks):
    from integration.tests.test_bus_wiring import signed_post

    monkeypatch.setenv("RT_BUS_SECRET_EDS_ERP", "e" * 64)
    bus = get_bus()
    monkeypatch.setattr(bus, "enqueue", bus.process_inbox)
    imports.apply_registered(registered(type_hint=None))
    enqueued.clear()
    envelope = json.loads(
        (Path(os.environ["RT_BUS_CONTRACTS_DIR"]) / "eds/examples/import.reread_requested.v1.json").read_text(
            encoding="utf-8"
        )
    )
    envelope["id"] = str(uuid.uuid4())
    envelope["time"] = timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    envelope["data"]["import_id"] = str(IMPORT_ID)
    with django_capture_on_commit_callbacks(execute=True):
        assert signed_post(envelope, secret="e" * 64, publisher="eds").json()["status"] == "received"
    assert enqueued == [IMPORT_ID]
    assert ImportDraft.objects.get().type_hint == "price_list"


@pytest.mark.django_db
def test_the_same_file_with_the_same_type_is_not_sent_to_the_model_twice(
    enqueued, file_of, fake_gateway, django_capture_on_commit_callbacks
):
    """Платные вызовы не повторяются для того же файла и типа: повторное чтение с тем же типом отклоняется, тот же файл
    другим импортом берёт строки прочитанного черновика (без новых таблиц).
    Мутация: убрать `cached_result` в `run_parse` — тест краснеет (другой импорт зовёт модель)."""
    text = b"Bolt M12 20 pcs"
    fake_gateway.reply_json({"items": [{"name": "Bolt M12", "quantity": 20, "unit": "pcs"}]})
    fake_gateway.reply_json(HEADER_REPLY)
    first = run("request.txt", text, file_of, type_hint="request")
    assert (first.state, first.rows_count) == ("awaiting_review", 1)
    assert fake_gateway.calls >= 1

    # то же чтение с тем же типом не запускается вовсе: файл уже прочитан
    assert imports.apply_reread(reread("request")) is False
    assert imports.apply_reread(reread(None)) is False
    # тот же файл другим импортом — строки прочитанного черновика, модель не зовётся
    calls_after_switch = fake_gateway.calls
    other = uuid.uuid4()
    imports.apply_registered(registered(other, name="request.txt", type_hint="request"))
    assert imports.run_parse(other) is True
    assert fake_gateway.calls == calls_after_switch
    assert ImportDraft.objects.get(import_id=other).rows_count == 1


# ── кэш чтения не переносит решения проверяющего в другой импорт ─────────────────────────────────────────────────────────

OTHER = uuid.UUID("7a1d3c5e-0b2f-4e68-9a47-1c8d5e3f2b90")
TABLE = [
    {"Наименование": "Болт М12", "Цена": "150.50"},
    {"Наименование": "Гайка М12", "Цена": "20"},
    {"Наименование": "Шайба М12", "Цена": "5"},
]


def _read_other(file_of, fake_gateway) -> ImportDraft:
    """Второй импорт того же файла и типа: читает кэш, а не модель."""
    calls = fake_gateway.calls
    imports.apply_registered(registered(OTHER, name="price.xlsx", type_hint="price_list"))
    assert imports.run_parse(OTHER) is True
    assert fake_gateway.calls == calls, "кэш сохранил платный вызов"
    return ImportDraft.objects.get(import_id=OTHER)


@pytest.mark.django_db
def test_review_decisions_on_the_donor_never_reach_another_import_but_an_untouched_donor_still_saves_the_call(
    enqueued, file_of, fake_gateway
):
    """Мутация: брать в `cached_result` строки донора (`donor.rows`) вместо снимка `recognized_rows` — тест краснеет:
    правка, принятие, добавленная и удалённая строки переезжают в другой импорт."""
    from ai.services import review

    donor = run("price.xlsx", xlsx(TABLE), file_of, type_hint="price_list")
    pristine = [r.data for r in donor.rows.order_by("position")]
    first, second, third = [r.pk for r in donor.rows.order_by("position")]

    review.edit_row(IMPORT_ID, first, {"price": "999"})
    review.add_row(IMPORT_ID, {"name": "Своя строка", "price": "1"})
    review.delete_row(IMPORT_ID, second)
    review.accept(IMPORT_ID, None)

    other = _read_other(file_of, fake_gateway)
    rows = [r.data for r in other.rows.order_by("position")]
    assert rows == pristine, "строки другого импорта — чтение файла как есть, три исходные, без чужих решений"
    assert other.rows_count == 3
    assert not any(r.get("edited") or r.get("accepted") or r.get("origin") == "manual" for r in rows)
    assert ImportDraftRow.objects.filter(draft=donor).count() == 3, "у донора его правки на месте (добавлена, удалена)"
    assert third in [r.pk for r in donor.rows.all()]


@pytest.mark.django_db
def test_a_cancelled_or_applied_donor_still_gives_only_the_pristine_read(enqueued, file_of, fake_gateway):
    from ai.services import review

    donor = run("price.xlsx", xlsx(TABLE), file_of, type_hint="price_list")
    review.delete_row(IMPORT_ID, donor.rows.order_by("position").first().pk)
    review.cancel(IMPORT_ID, may_cancel_applied=True)
    other = _read_other(file_of, fake_gateway)
    assert other.rows_count == 3 and not other.rows.filter(data__has_key="edited").exists()


@pytest.mark.django_db
def test_cache_copy_is_independent_of_the_donor_snapshot(enqueued, file_of, fake_gateway):
    from ai.services import review

    donor = run("price.xlsx", xlsx(TABLE), file_of, type_hint="price_list")
    snapshot = list(donor.recognized_rows)
    other = _read_other(file_of, fake_gateway)
    review.edit_row(OTHER, other.rows.order_by("position").first().pk, {"price": "1"})
    assert ImportDraft.objects.get(import_id=IMPORT_ID).recognized_rows == snapshot
    assert ImportDraft.objects.get(import_id=OTHER).recognized_rows == snapshot


# ── повторное чтение не пересекает границы импорта ───────────────────────────────────────────────────────────────────────


def _read_request(file_of, fake_gateway) -> ImportDraft:
    fake_gateway.reply_json({"items": [{"name": "Bolt M12", "quantity": 20, "unit": "pcs"}]})
    fake_gateway.reply_json(HEADER_REPLY)
    return run("request.txt", b"Bolt M12 20 pcs", file_of, type_hint="request")


@pytest.mark.django_db
@pytest.mark.parametrize("closing", ["cancelled", "applied"])
def test_reread_does_not_reopen_a_cancelled_or_applied_import(
    enqueued, file_of, fake_gateway, caplog, closing, django_capture_on_commit_callbacks
):
    """Мутация: убрать проверку закрытых состояний в `apply_reread` — отменённый импорт снова «Разбирается»."""
    from ai.services import review

    _read_request(file_of, fake_gateway)
    review.confirm_type(IMPORT_ID, "request")
    if closing == "cancelled":
        review.cancel(IMPORT_ID, may_cancel_applied=True)
    else:
        ImportDraft.objects.filter(import_id=IMPORT_ID).update(state=ImportDraft.STATE_APPLIED)
    before = ImportDraft.objects.values().get(import_id=IMPORT_ID)
    enqueued.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread(reread("price_list")) is False
        assert imports.apply_reread(reread(None)) is False
    assert ImportDraft.objects.values().get(import_id=IMPORT_ID) == before
    assert enqueued == []
    assert any("reread refused" in r.message for r in caplog.records)


@pytest.mark.django_db
def test_reread_of_another_type_is_refused_while_a_type_is_confirmed_in_the_review(
    enqueued, file_of, fake_gateway, caplog
):
    from ai.services import review

    _read_request(file_of, fake_gateway)
    review.confirm_type(IMPORT_ID, "request")
    assert imports.apply_reread(reread("price_list")) is False
    draft = ImportDraft.objects.get(import_id=IMPORT_ID)
    assert (draft.state, draft.type_code, draft.type_hint, draft.rows_count) == (
        "awaiting_review",
        "request",
        "request",
        1,
    )
    assert any("already confirmed" in r.message for r in caplog.records)


@pytest.mark.django_db
def test_reread_after_a_confirmed_type_that_found_no_rows_resets_the_type_and_both_headers(
    enqueued, file_of, django_capture_on_commit_callbacks
):
    """Тупик «тип подтверждён, строк нет» не должен закрываться: новый выбор сбрасывает `type_code`, шапки и строки."""
    draft = run("odd.csv", b"alpha;beta\n1;2\n", file_of, type_hint=None)
    ImportDraft.objects.filter(pk=draft.pk).update(
        type_code="request", header={"supplier_company_id": 1}, recognized_header={"x": 1}, recognized_rows=[{"a": 1}]
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread(reread("price_list")) is True
    draft = ImportDraft.objects.get(import_id=IMPORT_ID)
    assert (draft.state, draft.type_hint, draft.type_code) == ("parsing", "price_list", None)
    assert (draft.header, draft.recognized_rows, draft.rows_count) == ({}, [], 0)
    assert draft.recognized_header == {imports.TYPE_CHOSEN: True}, "выбор человека чтение не перепроверяет"


@pytest.mark.django_db
def test_reread_with_the_same_hint_while_the_read_is_running_does_not_queue_a_second_job(
    enqueued, file_of, django_capture_on_commit_callbacks
):
    imports.apply_registered(registered(type_hint="request"))
    enqueued.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread(reread("request")) is False
        assert imports.apply_reread(reread(None)) is False
    assert enqueued == []


@pytest.mark.django_db
def test_reread_of_a_stuck_parsing_draft_queues_the_job_again(enqueued, django_capture_on_commit_callbacks):
    """Задание потеряно (воркер убит, перезапуск), черновик «Разбирается» старше порога: перечитать можно — иначе тупик."""
    imports.apply_registered(registered(type_hint="request"))
    ImportDraft.objects.update(updated_at=timezone.now() - imports.STALE_PARSING - imports.dt.timedelta(seconds=1))
    enqueued.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert imports.apply_reread(reread(None)) is True
    assert len(enqueued) == 1
    assert ImportDraft.objects.get().state == ImportDraft.STATE_PARSING


@pytest.mark.django_db
def test_refused_reread_through_the_bus_is_acknowledged_without_a_retry(enqueued, monkeypatch):
    from ai.services import review
    from integration.tests.test_bus_wiring import signed_post

    monkeypatch.setenv("RT_BUS_SECRET_EDS_ERP", "e" * 64)
    bus = get_bus()
    monkeypatch.setattr(bus, "enqueue", bus.process_inbox)
    imports.apply_registered(registered(type_hint=None))
    ImportDraft.objects.update(state=ImportDraft.STATE_REVIEW, rows_count=1)
    ImportDraftRow.objects.create(
        draft=ImportDraft.objects.get(), position=1, data={"origin": "document", "values": {}}
    )
    review.cancel(IMPORT_ID, may_cancel_applied=True)
    envelope = json.loads(
        (Path(os.environ["RT_BUS_CONTRACTS_DIR"]) / "eds/examples/import.reread_requested.v1.json").read_text(
            encoding="utf-8"
        )
    )
    envelope["id"] = str(uuid.uuid4())
    envelope["time"] = timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    envelope["data"]["import_id"] = str(IMPORT_ID)
    assert signed_post(envelope, secret="e" * 64, publisher="eds").json()["status"] == "received"
    assert ImportDraft.objects.get().state == ImportDraft.STATE_CANCELLED


def test_table_limit_is_twenty_megabytes_while_a_scan_keeps_the_ai_limit():
    """Прайс-таблица читается кодом без модели — предел 20 МБ, как у прежнего входа; скан и документ идут в модель и
    ограничены `AI_IMPORT_MAX_BYTES` (10 МБ). Мутация: вернуть таблице общий предел — первая проверка краснеет."""
    from ai.services.recognition import recognize

    fifteen, twenty_one = b"0" * (15 * 1024 * 1024), b"0" * (21 * 1024 * 1024)
    table = recognize(fifteen, "price.xlsx", type_hint="price_list", policy="strict")
    assert table.reason != "file_too_large"  # дальше чтение упёрлось в содержимое, но не в размер
    assert recognize(twenty_one, "price.xlsx", type_hint="price_list", policy="strict").reason == "file_too_large"
    assert recognize(fifteen, "scan.pdf", type_hint="price_list", policy="strict").reason == "file_too_large"
