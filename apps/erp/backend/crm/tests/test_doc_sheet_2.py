"""DOC-SHEET-2: пункты листа документа, принятые владельцем 2026-12-15 (LIST 194–198), в общем генераторе.

Листы КП, счёта, акта и договора печатаются настоящими функциями генератора на образце (`documents.sample`); движок PDF
заменён записью вызова — проверяется, ЧТО отдано генератору: инфоблок, блоки и узлы подписи.
"""

from __future__ import annotations

import datetime
from types import SimpleNamespace

import pytest

from crm.services.documents import blank, rt_documents, sample
from crm.services.documents.contract_signers import NOBODY
from crm.tests.test_document_sample import engine, seller  # noqa: F401 — фикстуры

pytestmark = pytest.mark.django_db


def _texts(node) -> list[str]:
    if isinstance(node, dict):
        out = [node["text"]] if node.get("type") == "text" else []
        out += [t for v in node.values() for t in _texts(v)]
        return out
    if isinstance(node, list):
        return [t for item in node for t in _texts(item)]
    return []


def _print(kind: str, seller, engine):  # noqa: F811
    company, user = seller
    engine.clear()
    sample.render_sample(company, user, kind=kind)
    call = engine[-1]
    text = " ".join(
        _texts(call.body["doc"])
        + [t for block in (getattr(call, "blocks", None) or {}).values() for t in _texts(block)]
    )
    return call, text


KINDS = ("KP", "INV", "ACT", "CT")


# ── Строка 195: одно слово — «Исполнитель», во всех видах ─────────────────────────────────────────────────


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_names_the_executor_with_the_same_words(seller, engine, kind):  # noqa: F811
    call, _ = _print(kind, seller, engine)
    labels = [row.label for row in call.meta.info]
    assert "Исполнитель" in labels and "Телефон" in labels and "Почта" in labels, labels
    assert "Менеджер" not in labels


@pytest.mark.parametrize("kind", KINDS)
def test_the_total_has_one_word_in_every_kind(seller, engine, kind):  # noqa: F811
    _call, text = _print(kind, seller, engine)
    assert "Итого с НДС, сум" in text
    assert "Всего, сум" not in text and "Итого к оплате" not in text and "Итого, сум" not in text


def test_validity_is_printed_once_in_the_quote(seller, engine):  # noqa: F811
    call, text = _print("KP", seller, engine)
    labels = [row.label for row in call.meta.info]
    assert "Действует до" not in labels and "Срок действия" not in labels
    assert text.count("Срок действия") == 1


# ── Строка 196: инфоблок тремя группами ────────────────────────────────────────────────────────────────────


def test_quote_info_block_has_three_groups_and_no_internal_request_number(seller, engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rt_documents, "quote_client_request", lambda deal: ("ВХ-17", datetime.date(2026, 12, 1)))
    monkeypatch.setattr(rt_documents, "quote_request_number", lambda deal: "ЗВ-2026-099", raising=False)
    call, _ = _print("KP", seller, engine)
    rows = [(row.label, row.group) for row in call.meta.info]
    assert rows == [
        ("Номер", 0),
        ("Дата", 0),
        ("Ваш запрос", 1),
        ("Исполнитель", 2),
        ("Телефон", 2),
        ("Почта", 2),
    ]
    request = next(row for row in call.meta.info if row.label == "Ваш запрос")
    assert request.value.startswith("№ ВХ-17 от ") and "ЗВ-2026-099" not in " ".join(r.value for r in call.meta.info)


def test_without_the_client_request_number_only_the_date_is_printed(seller, engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rt_documents, "quote_client_request", lambda deal: ("", datetime.date(2026, 12, 1)))
    call, _ = _print("KP", seller, engine)
    request = next(row for row in call.meta.info if row.label == "Ваш запрос")
    assert request.value == "от 01.12.2026"


# ── Строка 194: «Что дальше» — текст вида, не повтор вида и номера ────────────────────────────────────────


def test_what_next_is_the_text_of_the_kind_in_the_quote(seller, engine):  # noqa: F811
    from crm.services.documents.defaults import DEFAULT_WHAT_NEXT

    _call, quote = _print("KP", seller, engine)
    assert DEFAULT_WHAT_NEXT["quote"]["ru"] in quote and "не обязывает" in quote


@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_what_next_exists_in_three_languages_without_old_alphabet(lang):
    from crm.services.documents.defaults import DEFAULT_WHAT_NEXT

    for kind in ("quote", "quote_no_executor"):
        text = DEFAULT_WHAT_NEXT[kind][lang]
        assert text and "oʻ" not in text and "gʻ" not in text


# ── Строка 197: базис — код, место, правила; печатается только записанное ────────────────────────────────


def test_basis_prints_code_place_and_rules_edition():
    assert blank.basis_text("DDP", "Ташкент") == "DDP Ташкент, Incoterms 2020"
    assert blank.basis_text("DAP", "") == "DAP, Incoterms 2020"
    assert blank.basis_text("", "Ташкент") == "Ташкент", "место без кода — как записано, без редакции правил"


def test_place_defaults_from_the_client_card_and_is_not_guessed():
    assert blank.city_of("г. Самарканд, ул. Образцовая, 1") == "Самарканд"
    assert blank.city_of("ул. Образцовая, 1, Город Бухара") == "Бухара"
    assert blank.city_of("ул. Образцовая, 1") == "", "нет пометки города — места нет"
    buyer = SimpleNamespace(legal_address="г. Навои, ул. Центральная, 5")
    quote = SimpleNamespace(deal=SimpleNamespace(company=buyer))
    assert blank.quote_place(quote, buyer) == "Навои"
    data = blank.quote_condition_pairs({"incoterm": "DDP", "place": blank.quote_place(quote, buyer)}, "ru")
    assert ("Базис поставки", "DDP Навои, Incoterms 2020") in data


def test_a_line_without_a_term_is_not_in_stock():
    quote = SimpleNamespace(effective_delivery_lead_time_days=None)
    table = rt_documents._quote_grid_table(
        [
            {
                "line_no": 1,
                "quantity": 1,
                "unit": "pcs",
                "final_price_excl_vat": 10,
                "line_total": 10,
                "lead_time_days": 5,
            },
            {"line_no": 2, "quantity": 1, "unit": "pcs", "final_price_excl_vat": 10, "line_total": 10},
        ],
        quote,
        lead=True,
        numbered=False,
        lang="ru",
        ccy="UZS",
    )
    assert "в наличии" not in " ".join(_texts(table)) and "—" in _texts(table)


def test_contract_place_is_the_sellers_city_or_absent():
    frame = SimpleNamespace(title="Договор поставки", supply=False)
    contract = SimpleNamespace(
        number="CT-1",
        created_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc),
        deal=SimpleNamespace(number="", manager=None, assigned_to=None),
    )
    kwargs = {"draft": False, "grid": True, "code": "", "cabinet": "", "frame": frame}
    with_place = rt_documents._contract_meta(contract, None, place="Самарканд", **kwargs)
    without = rt_documents._contract_meta(contract, None, place="", **kwargs)
    assert ("Место", "Самарканд") in [(r.label, r.value) for r in with_place.info]
    assert "Место" not in [r.label for r in without.info] and "г. Ташкент" not in str(without.info)


# ── Строка 198 (первая половина): реквизиты счёта в рамке, «К оплате» ────────────────────────────────────


def test_invoice_requisites_block_carries_the_amount_due(seller, engine):  # noqa: F811
    call, _ = _print("INV", seller, engine)
    block = " ".join(_texts(call.blocks["doc.payment_requisites"]))
    assert "Платёжные реквизиты" in block and "К оплате:" in block and "20\xa0608\xa0000" in block


# ── Строка 195: код проверки один раз; одна линия подписи ────────────────────────────────────────────────


def _signed_act():
    return SimpleNamespace(
        verification_code="ABCD234567",
        signatory_name="Подписант Один",
        signatory_position="Директор",
        signatory_basis_text="",
        issuer_signed_at=None,
        issuer_signer_id=None,
        issuer_signer=None,
        acceptor_signer_id=None,
        acceptor_signer=None,
        acceptor_signed_at=None,
        deal=SimpleNamespace(company=SimpleNamespace(name="Покупатель"), contact=None),
    )


def test_act_signature_block_does_not_repeat_the_verification_code():
    nodes = rt_documents._act_signatures(_signed_act(), SimpleNamespace(name="Продавец"), None)
    text = " ".join(_texts(nodes))
    assert "ABCD234567" not in text and "Код проверки" not in text
    assert nodes[0]["type"] == "signature" and nodes[0]["attrs"]["stamp"] is True
    assert "_" * 8 not in text, "линия подписи — узел signature, а не подчёркивания"


def test_contract_signature_block_is_the_same_style_without_the_code():
    contract = SimpleNamespace(
        verification_code="ABCD234567",
        signatory_name="Подписант",
        signatory_position="",
        signatory_basis_text="",
        signed_at=None,
        manager_signer_id=None,
        client_signer_id=None,
    )
    sheet = SimpleNamespace(
        company=SimpleNamespace(name="Покупатель"),
        seller=SimpleNamespace(name="Продавец"),
        profile=None,
        ours=NOBODY,
        theirs=NOBODY,
        signed_by="",
    )
    nodes = rt_documents._contract_tail(contract, sheet, "10")
    sign = [n for n in nodes if n["type"] == "signature"]
    assert len(sign) == 1 and sign[0]["attrs"]["stamp"] is True
    assert "ABCD234567" not in " ".join(_texts(nodes))


def test_invoice_prints_its_verification_code_like_the_act():
    invoice = SimpleNamespace(
        number="INV-1",
        contract_id=None,
        due_date=None,
        deal=SimpleNamespace(number="", company=None, contact=None, manager=None, assigned_to=None),
    )
    meta = rt_documents._invoice_grid_meta(
        invoice,
        datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc),
        verification_code="ABCD234567",
        verification_url="https://k.example/v/ABCD234567",
    )
    assert meta.verification_code == "ABCD234567"


# ── Раунд 2 ───────────────────────────────────────────────────────────────────────────────────────────────


def test_invoice_has_no_what_next_line_and_defaults_have_no_invoice_text(seller, engine):  # noqa: F811
    from crm.services.documents.defaults import DEFAULT_WHAT_NEXT

    assert "invoice" not in DEFAULT_WHAT_NEXT
    _call, text = _print("INV", seller, engine)
    assert "принятие условий предложения" not in text and "контакты выше" not in text


def test_quote_without_an_executor_does_not_point_to_contacts_above():
    from crm.services.documents.defaults import DEFAULT_WHAT_NEXT

    for lang in ("ru", "uz", "en"):
        assert DEFAULT_WHAT_NEXT["quote_no_executor"][lang]
    assert "выше" not in DEFAULT_WHAT_NEXT["quote_no_executor"]["ru"]
    assert "yuqorida" not in DEFAULT_WHAT_NEXT["quote_no_executor"]["uz"]
    assert "above" not in DEFAULT_WHAT_NEXT["quote_no_executor"]["en"]


def test_executor_rows_use_the_same_rule_as_the_letter_signature():
    inactive = SimpleNamespace(
        is_active=False, email="gone@demo.test", phone="", get_full_name=lambda: "Бывший Сотрудник"
    )
    assert rt_documents._executor_rows(inactive) == []
    assert rt_documents._executor_rows(None) == []


def test_executor_rows_print_only_what_is_recorded():
    person = SimpleNamespace(is_active=True, email="", phone="", get_full_name=lambda: "Алексей Менеджеров")
    labels = [row.label for row in rt_documents._executor_rows(person)]
    assert labels == ["Исполнитель"], "нет почты и телефона — нет пустых строк"
    with_mail = SimpleNamespace(is_active=True, email="a@demo.test", phone="", get_full_name=lambda: "Алексей")
    assert [row.label for row in rt_documents._executor_rows(with_mail)] == ["Исполнитель", "Почта"]
