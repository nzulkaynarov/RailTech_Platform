"""Лист КП по стандарту документов (QUOTE-FORM-STANDARD): (А) 1–10 и изменения стандарта Б1–Б3.

Проверка — по составу, который уходит генератору (`meta`, тело), по HTML листа и по тексту настоящего PDF (pypdf). Данные —
вымышленные, товары нейтральные. Язык документа — параметр `lang`, не язык сотрудника.
"""

# flake8: noqa: F811

import re
from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

import pytest
from django.utils import timezone, translation

from accounts.models import CompanyDocumentProfile, CompanyMember
from crm.models import QuoteItem
from crm.services.documents import defaults, rt_documents
from crm.services.documents.blank import quote_condition_pairs
from crm.tests.test_sign_draft_mark import world  # noqa: F401 — общий мир продавца, сделки и КП

NBSP = " "


@pytest.fixture(autouse=True)
def _cfg(settings):
    settings.RT_DOCS_DOCUMENTS = ("invoice", "act", "contract", "quote")
    settings.CABINET_URL = "https://cabinet.example.test"


def _dress(world, *, contact=True, requested_on=None):
    """Продавец и клиент с реквизитами; контакт клиента с должностью; КП выпущено (заморожено), две позиции."""
    from parties.models import Contact

    seller, buyer, deal, quote = (
        world["seller"],
        world["buyer"],
        world["deal"],
        world["quote"],
    )
    seller.name, seller.phone, seller.email = (
        'ООО "Демо-Поставка"',
        "+998711234567",
        "info@demo.example",
    )
    seller.legal_address = "г. Ташкент, ул. Образцовая, 46"
    seller.save()
    buyer.name, buyer.legal_address = (
        'АО "Пример-Клиент"',
        "г. Ташкент, ул. Т. Шевченко, 7",
    )
    buyer.save()
    if contact:
        person = Contact.objects.create(
            company=buyer,
            name="Рустамов Б. Н.",
            position="Директор департамента",
            is_primary=True,
        )
        deal.contact = person
    deal.requested_on = requested_on
    deal.manager = world["user"]
    deal.save()
    world["user"].first_name, world["user"].last_name, world["user"].phone = (
        "Алексей",
        "Менеджеров",
        "+998901234567",
    )
    world["user"].save()
    quote.frozen_at = timezone.now()
    quote.number = "RFQ-0127-01"
    quote.delivery_lead_time_days = 150
    quote.payment_terms = "100 % предоплата"
    quote.valid_until = date(2027, 1, 13)
    quote.save()
    return world


def _items(quote, count=2, *, long_name=False):
    QuoteItem.objects.filter(quote=quote).delete()
    for index in range(count):
        QuoteItem.objects.create(
            quote=quote,
            imported_raw_name="Насос центробежный консольный" if not long_name else "Стенд проверки параметров " * 6,
            mpn=f"AB-{100 + index}",
            gost_drawing="ГОСТ 12345-81" if index == 0 else "",
            quantity=Decimal(2 + index),
            unit="шт.",
            frozen_base_price=Decimal(296500),
            lead_time_days=30 if index == 0 else 0,
        )
    quote.recalculate_totals()


def _render(quote, *, lang="ru", draft=False, items=None):
    """Настоящий PDF и то, что ушло в генератор: kwargs, тело, HTML листа."""
    from rt_docs import pdf as rt_pdf
    from rt_docs.prepare import document_html, prepare

    from crm.services.documents import (
        client_optional_items,
        client_projection_items,
        document_brand_context,
        quote_document_extras,
    )

    seller = quote.seller_company
    seen: dict = {}
    real = rt_pdf.render_pdf

    def spy(body, **kwargs):
        seen["body"], seen["kwargs"] = body, kwargs
        return real(body, **kwargs)

    with patch.object(rt_pdf, "render_pdf", spy):
        seen["pdf"] = rt_documents.quote_pdf(
            quote,
            items=client_projection_items(quote) if items is None else items,
            optional_items=client_optional_items(quote),
            extras=quote_document_extras(quote, seller),
            brand=document_brand_context(seller),
            draft=draft,
            lang=lang,
        )
    kw = seen["kwargs"]
    prepared = prepare(
        seen["body"],
        letterhead=kw["letterhead"],
        layout=kw["layout"],
        meta=kw["meta"],
        draft=draft,
        highlight_missing=False,
    )
    seen["html"] = document_html(prepared, page_numbers=False).split("</style>", 1)[1]
    seen["meta"] = kw["meta"]
    return seen


def _sign_row(html: str) -> str:
    return html[html.index("rt-sign-wrap") : html.index("</main>")]


def _pages(pdf: bytes) -> list[str]:
    from pypdf import PdfReader

    return [page.extract_text() for page in PdfReader(BytesIO(pdf)).pages]


def _quote_template(seller, *, ru="", uz="", en="", **params):
    """Шаблон вида «КП» компании: тексты трёх языков и параметры (TEMPLATES-QUOTE-KIND)."""
    from crm.models import DocumentTemplate, DocumentTemplateKind

    return DocumentTemplate.objects.create(
        company=seller,
        name="КП",
        kind=DocumentTemplateKind.objects.get(code="QUOTE"),
        body_html=ru,
        body_html_uz=uz,
        body_html_en=en,
        params=params,
    )


def _sample_text(lang):
    from crm.services.documents import quote_kind

    return quote_kind.template_text(quote_kind.sample_template(), lang)


def _profile(seller, **fields):
    row, _ = CompanyDocumentProfile.objects.get_or_create(company=seller)
    for key, value in fields.items():
        setattr(row, key, value)
    row.save()
    return row


# ── (А) 1. адресат ────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a1_addressee_has_position_and_person_from_the_counterparty_record(world):
    _dress(world)
    _items(world["quote"])
    meta = _render(world["quote"])["meta"]
    assert meta.addressee[:3] == (
        'АО "Пример-Клиент"',
        "Директор департамента",
        "Рустамов Б. Н.",
    )
    assert meta.addressee_strong == 0
    assert meta.addressee[3].startswith("г. Ташкент")


@pytest.mark.django_db
def test_a1_subdivision_is_in_the_markup_but_has_no_source_yet(world):
    _dress(world)
    assert "Подразделение" not in " ".join(rt_documents.window_of(world["buyer"], world["deal"].contact)[0])
    lines, _strong = rt_documents.window_of(world["buyer"], world["deal"].contact, subdivision="Отдел закупок")
    assert lines[:4] == (
        'АО "Пример-Клиент"',
        "Отдел закупок",
        "Директор департамента",
        "Рустамов Б. Н.",
    )


@pytest.mark.django_db
def test_a1_a_contact_without_position_prints_only_the_name(world):
    _dress(world)
    contact = world["deal"].contact
    contact.position = ""
    contact.save()
    lines, _ = rt_documents.window_of(world["buyer"], contact)
    assert lines[1] == "Рустамов Б. Н." and "Директор департамента" not in lines


# ── (А) 2. «Ваш запрос» ───────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a2_your_request_row_is_the_deal_request_date_and_absent_without_it(world):
    _dress(world, requested_on=date(2026, 12, 5))
    _items(world["quote"])
    info = {row.label: row.value for row in _render(world["quote"])["meta"].info}
    assert info["Ваш запрос"] == "от 05.12.2026"
    world["deal"].requested_on = None
    world["deal"].save()
    labels = [row.label for row in _render(world["quote"])["meta"].info]
    assert "Ваш запрос" not in labels, "нет данных запроса — строки нет, а не пустая метка"


@pytest.mark.django_db
def test_a2_request_number_has_no_source_but_the_markup_takes_it(world):
    from rt_docs.labels import quote_label

    assert rt_documents.quote_client_request(world["deal"])[0] == ""
    assert quote_label("number_from_date", "ru").format(number="12", date="05.12.2026") == "№ 12 от 05.12.2026"


# ── (А) 3. вводный текст ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_a3_default_intro_text_in_the_document_language_when_the_company_has_no_template(world, lang):
    _dress(world, requested_on=date(2026, 12, 5))
    _items(world["quote"])
    html = _render(world["quote"], lang=lang)["html"]
    first = _sample_text(lang).split("\n")[0].replace("{{seller}}", "")
    assert first.strip().split()[0] in html
    main = html[html.index("<main") :]
    assert main.index("<p>") < main.index("<table")  # вводный текст — до таблицы
    if lang == "ru":
        assert "В ответ на Ваш запрос от" in html.replace(NBSP, " ")


@pytest.mark.django_db
def test_a3_uzbek_default_text_uses_the_new_alphabet(world):
    text = _sample_text("uz")
    assert not re.search(r"sh|ch|oʻ|gʻ|o'|g'", text.replace("{{", "").replace("}}", ""), re.IGNORECASE)


@pytest.mark.django_db
def test_a3_company_template_text_wins_and_the_parameter_off_means_no_intro(world):
    _dress(world)
    _items(world["quote"])
    template = _quote_template(world["seller"], ru="<p>Своё вступление для {{buyer}}.</p>")
    assert "Своё вступление для АО «Пример-Клиент»." in _render(world["quote"])["html"].replace(NBSP, " ")
    template.params = {"show_cover": False}
    template.save()
    html = _render(world["quote"])["html"]
    assert "Своё вступление" not in html and "благодарит Вас" not in html


# ── (А) 4. подвал и «Стр. N из M» ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a4_footer_columns_and_page_counter_on_every_page(world):
    _dress(world)
    _profile(
        world["seller"],
        signatory_name="Аскар Подписантов",
        signatory_position="Начальник отдела",
    )
    _items(world["quote"], 30)
    seen = _render(world["quote"])
    pages = _pages(seen["pdf"])
    assert len(pages) >= 2
    for number, text in enumerate(pages, start=1):
        assert f"Стр. {number} из {len(pages)}" in text.replace(NBSP, " ")
        assert "Проверка:" in text and "cabinet.example.test/v/" in text, "строка проверки — на каждой странице"
        assert "info@demo.example" in text and "ИНН" in text
    letterhead = seen["kwargs"]["letterhead"]
    assert len(letterhead.footer_columns) == 5 or len(letterhead.footer_columns) == 4
    assert "Начальник отдела" in letterhead.footer_columns[1].lines


# ── (А) 5. адрес и переносы ───────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a5_address_is_glued_inside_elements_and_nothing_is_hyphenated(world):
    _dress(world)
    _items(world["quote"])
    html = _render(world["quote"])["html"]
    assert f"ул.{NBSP}Т.{NBSP}Шевченко, 7" in html, "«ул. Т. Шевченко, 7» не рвётся посреди элемента"
    assert f"г.{NBSP}Ташкент" in html
    css = _render(world["quote"])["kwargs"]
    assert css  # рендер прошёл; правила переносов — в тестах rt_docs (hyphens: manual у заголовков и подвала)


# ── (А) 6. срок поставки ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a6_lead_time_is_one_wording_in_one_place(world):
    _dress(world)
    _items(world["quote"])  # у позиции свой срок → колонка есть
    html = _render(world["quote"])["html"].replace(NBSP, " ")
    # QUOTE-V2-CLIENT: срок КП, вписанный руками (150), побеждает срок строки из каталога (30) — одно правило
    # `quote_line_lead_time` для всех строк; в колонке одна формулировка
    assert "до 150 дн." in html and "до 30 дн." not in html, "в колонке одна формулировка"
    assert html.count("Срок поставки") == 0, "колонка есть — строки срока в условиях нет"
    world["quote"].delivery_lead_time_days = None
    world["quote"].save()
    html = _render(world["quote"])["html"].replace(NBSP, " ")
    assert "до 30 дн." in html, "срока КП руками нет — срок строки из каталога"
    QuoteItem.objects.filter(quote=world["quote"]).update(lead_time_days=0)
    world["quote"].delivery_lead_time_days = 150
    world["quote"].save()
    html = _render(world["quote"])["html"].replace(NBSP, " ")
    assert "до 150 дн." in html
    assert "Сроки поставки" not in html


# ── (А) 7. базис с местом ─────────────────────────────────────────────────────────────────────────────────────


def test_a7_basis_with_place_and_without_a_dangling_comma():
    pairs = dict(quote_condition_pairs({"incoterm": "DDP", "place": "г. Ташкент"}, lang="ru", lead_in_column=True))
    assert pairs["Базис поставки"] == "DDP г. Ташкент, Incoterms 2020"
    pairs = dict(quote_condition_pairs({"incoterm": "DDP", "place": ""}, lang="ru", lead_in_column=True))
    assert pairs["Базис поставки"] == "DDP, Incoterms 2020"
    pairs = dict(quote_condition_pairs({"incoterm": "", "place": "г. Ташкент"}, lang="ru", lead_in_column=True))
    assert pairs["Базис поставки"] == "г. Ташкент"


@pytest.mark.django_db
def test_a7_place_has_no_invented_source(world):
    from core.models import DeliveryBasis
    from crm.services.documents.blank import quote_delivery_place

    _dress(world)
    quote = world["quote"]
    quote.delivery_basis = DeliveryBasis.objects.get_or_create(code="DDP", defaults={"name": "Delivered Duty Paid"})[0]
    quote.delivery_note = "г. Самарканд"
    quote.save()
    assert quote_delivery_place(quote) == ""
    _items(quote)
    html = _render(quote)["html"]
    assert re.search(r"Базис поставки.*?DDP[^<]*Incoterms 2020<", html.replace(NBSP, " "), re.DOTALL)
    assert "DDP г. Самарканд" not in html and "DDP Самарканд" not in html


# ── (А) 8. примечания ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a8_numbered_notes_from_the_quote_and_none_when_empty(world):
    _dress(world)
    _items(world["quote"])
    quote = world["quote"]
    quote.notes = "В цену включена доставка до г. Ташкент.\n\nГарантия — 12 месяцев."
    quote.save()
    seen = _render(quote)
    assert re.search(
        r"<ol><li><p class=\"rt-note\">В цену включена доставка.*?</li><li><p class=\"rt-note\">Гарантия",
        seen["html"],
        re.DOTALL,
    )
    assert "Прочие условия" not in seen["html"]
    quote.notes = ""
    quote.save()
    assert "<ol>" not in _render(quote)["html"]


# ── (А) 9. телефоны ───────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a9_phone_has_one_form_everywhere_on_the_sheet(world):
    _dress(world)
    _items(world["quote"])
    seen = _render(world["quote"])
    info = {row.label: row.value for row in seen["meta"].info}
    assert info["Телефон"] == "+998 90 123 45 67"
    contacts = next(
        col for col in seen["kwargs"]["letterhead"].footer_columns if any("info@demo" in x for x in col.lines)
    )
    assert "Тел.: +998 71 123 45 67" in contacts.lines
    assert "+998711234567" not in seen["html"] and "+998901234567" not in seen["html"]


# ── (А) 10. типографика ───────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize(("lang", "guillemets"), [("ru", True), ("uz", True), ("en", False)])
def test_a10_guillemets_in_ru_and_uz_not_in_en(world, lang, guillemets):
    _dress(world)
    _items(world["quote"])
    html = _render(world["quote"], lang=lang)["html"]
    assert ("«Пример-Клиент»" in html) is guillemets
    assert ('"Пример-Клиент"' in html.replace("&quot;", '"')) is (not guillemets)


# ── Б1 ────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_b1_person_is_under_to_and_there_is_no_contact_pair_or_addressee_email(world):
    _dress(world)
    world["deal"].contact.email = "person@example.test"
    world["deal"].contact.save()
    _items(world["quote"])
    html = _render(world["quote"])["html"]
    assert html.index('class="rt-id-to">Кому') < html.index("Рустамов") < html.index("Шевченко")
    assert "Контактное лицо" not in html and "person@example.test" not in html


# ── Б2 ────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_b2_manufacturer_designation_first_and_own_article_not_printed(world):
    from catalog.models import Product

    _dress(world)
    _items(world["quote"], 1)
    item = QuoteItem.objects.get(quote=world["quote"])
    product = Product.objects.create(name="Насос центробежный консольный", sku="OWN-777")
    item.product = product
    item.save()
    html = _render(world["quote"])["html"]
    assert html.index("AB-100") < html.index(
        "Насос центробежный консольный"
    ), "обозначение изготовителя — первой строкой"
    assert "OWN-777" not in html, "внутренний артикул не печатается"


@pytest.mark.django_db
def test_b2_own_article_is_a_parameter_of_the_kind_and_prints_when_switched_on(world, monkeypatch):
    from catalog.models import Product

    _dress(world)
    _items(world["quote"], 1)
    item = QuoteItem.objects.get(quote=world["quote"])
    item.product = Product.objects.create(name="Насос центробежный консольный", sku="OWN-777")
    item.save()
    _quote_template(world["seller"], print_own_article=True)
    assert "OWN-777" in _render(world["quote"])["html"]


# ── Б3 ────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_b3_qr_in_the_footer_and_one_signature_row_in_the_body(world):
    _dress(world)
    _profile(
        world["seller"],
        signatory_name="Аскар Подписантов",
        signatory_position="Начальник отдела",
    )
    _items(world["quote"])
    html = _render(world["quote"])["html"]
    body = html[html.index("<main") : html.index("</main>")]
    assert "<svg" not in body and "rt-sign-qrbox" not in html and "rt-verify-block" not in html
    assert "<svg" in html[html.index('class="rt-foot-qr"') :]
    row = body[body.index("rt-sign-wrap") :]
    assert row.index("С уважением,") < row.index("Начальник отдела") < row.index("Аскар Подписантов")
    assert (
        "М. П." not in row and "rt-stamp-mark" not in row and "rt-sign-mark" not in row
    ), "места подписи по умолчанию нет"
    assert "<td" not in row, "и пустой колонки нет"
    assert "Демо-Поставка" not in row, "название компании в подписи не печатается"


@pytest.mark.django_db
def test_b3_quote_asks_for_no_sign_place_the_caller_decides(world):
    _dress(world)
    _items(world["quote"])
    seen = _render(world["quote"])
    node = next(n for n in seen["body"]["doc"]["content"] if n["type"] == "signature")
    assert node["attrs"]["sign_place"] is False and "stamp" not in node["attrs"]


@pytest.mark.django_db
def test_b3_signed_in_the_system_shows_the_frame_with_moment_and_the_signer_record(
    world,
):
    _dress(world)
    _items(world["quote"])
    quote = world["quote"]
    quote.signatory_name, quote.signatory_position, quote.signed_at = (
        "Игорь Записанный",
        "Главный инженер",
        timezone.now(),
    )
    quote.save()
    seen = _render(quote)
    row = seen["html"][seen["html"].index("rt-sign-wrap") :]
    assert (
        "Подписано электронно" in row and "М. П." not in row and "Игорь Записанный" in row and "Главный инженер" in row
    )
    assert seen["meta"].signed_text and "<img" not in row


@pytest.mark.django_db
def test_b3_no_signer_means_no_closing_and_no_invented_words(world):
    _dress(world)
    _items(world["quote"])
    world["deal"].manager = None
    world["deal"].save()
    html = _render(world["quote"])["html"]
    row = html[html.index("rt-sign-wrap") : html.index("</main>")]
    assert "<td" not in row and "rt-strong" not in row
    assert "Директор" not in row and "Подписант" not in row and "С уважением," not in row


@pytest.mark.django_db
def test_b3_profile_signer_without_a_position_prints_the_name_only(world):
    _dress(world)
    _items(world["quote"])
    _profile(world["seller"], signatory_name="Аскар Подписантов", signatory_position="")
    html = _render(world["quote"])["html"]
    row = html[html.index("rt-sign-wrap") : html.index("</main>")]
    assert "Аскар Подписантов" in row and "Директор" not in row and "<td" not in row
    footer = _render(world["quote"])["kwargs"]["letterhead"].footer_columns[1]
    assert footer.lines[0] == "Аскар Подписантов", "и в подвале нет подставленной должности"


@pytest.mark.django_db
def test_b3_head_role_is_a_set_of_rights_not_a_signer(world):
    """Роль — набор прав, а не подписант: «Исполнительный директор» как должность печатается, только если она записана у
    исполнителя заявки; сама по себе роль подписи не даёт."""
    from accounts.services.roles import ensure_default_company_roles

    _dress(world)
    _items(world["quote"])
    member = CompanyMember.objects.get(user=world["user"], company=world["seller"])
    member.company_roles.add(ensure_default_company_roles(world["seller"])["HEAD"])
    world["deal"].manager = None
    world["deal"].save()
    html = _render(world["quote"])["html"]
    row = _sign_row(html)
    assert "<td" not in row and "rt-strong" not in row
    assert "Менеджеров" not in row and "Исполнительный директор" not in row
    assert "С уважением," not in row, "нет подписанта — строки-обращения над пустотой нет"
    assert rt_documents.quote_signer(world["quote"], None, "ru") == ("", "")


@pytest.mark.django_db
def test_quote_v2_closing_shows_the_executor_name_and_position(world):
    """QUOTE-V2-CLIENT: подписи компании нет — под «С уважением,» исполнитель заявки: имя и должность из «Сотрудников»."""
    _dress(world)
    _items(world["quote"])
    world["user"].position = "Менеджер по продажам"
    world["user"].save()
    row = _sign_row(_render(world["quote"])["html"])
    assert row.index("С уважением,") < row.index("Менеджер по продажам") < row.index("Алексей Менеджеров")
    assert "<td" not in row and "Демо-Поставка" not in row


@pytest.mark.django_db
def test_quote_v2_closing_without_a_position_prints_the_name_only_and_invents_none(world):
    _dress(world)
    _items(world["quote"])
    world["user"].position = ""
    world["user"].save()
    row = _sign_row(_render(world["quote"])["html"])
    assert "Алексей Менеджеров" in row and "Менеджер" not in row.replace("Менеджеров", "")


@pytest.mark.django_db
def test_quote_v2_closing_without_a_signer_has_no_dangling_regards(world):
    _dress(world)
    _items(world["quote"])
    world["deal"].manager = None
    world["deal"].save()
    seen = _render(world["quote"])
    assert seen["meta"].closing is None
    assert "С уважением," not in _sign_row(seen["html"])
    assert "С уважением," not in " ".join(_pages(seen["pdf"]))


@pytest.mark.django_db
def test_b3_signed_with_a_power_of_attorney_prints_the_basis_but_charter_does_not(world):
    _dress(world)
    _items(world["quote"])
    quote = world["quote"]
    quote.signatory_name, quote.signatory_position, quote.signed_at = (
        "Игорь Записанный",
        "Главный инженер",
        timezone.now(),
    )
    quote.signatory_basis, quote.signatory_basis_text = "power_of_attorney", "доверенность № 7 от 01.12.2026"
    quote.save()
    assert "доверенность № 7 от 01.12.2026" in _sign_row(_render(quote)["html"]).replace(NBSP, " ")
    quote.signatory_basis, quote.signatory_basis_text = "charter", "на основании Устава"
    quote.save()
    row = _sign_row(_render(quote)["html"])
    assert "Устав" not in row and "Игорь Записанный" in row, "«на основании Устава» по умолчанию не возвращаем"


@pytest.mark.django_db
def test_a1_without_the_deal_contact_or_a_primary_flag_the_addressee_is_the_organization_only(world):
    from parties.models import Contact

    _dress(world, contact=False)
    Contact.objects.create(company=world["buyer"], name="Абдуллаев Алишер", position="Инженер")  # первый по алфавиту
    Contact.objects.create(company=world["buyer"], name="Яковлев Пётр", position="Директор")
    lines, strong = rt_documents.window_of(world["buyer"], None)
    assert lines[0] == 'АО "Пример-Клиент"' and strong == 0
    assert "Абдуллаев Алишер" not in lines and "Яковлев Пётр" not in lines
    primary = Contact.objects.get(name="Яковлев Пётр")
    primary.is_primary = True
    primary.save()
    lines, _strong = rt_documents.window_of(world["buyer"], None)
    assert lines[1:3] == ("Директор", "Яковлев Пётр")
    deal_person = Contact.objects.get(name="Абдуллаев Алишер")
    lines, _strong = rt_documents.window_of(world["buyer"], deal_person)
    assert lines[1:3] == ("Инженер", "Абдуллаев Алишер"), "получатель сделки важнее отметки «главный»"


def test_acts_and_contract_requisites_print_a_signer_without_a_position_as_the_bare_name():
    from types import SimpleNamespace

    profile = SimpleNamespace(
        signatory_name="Аскар Подписантов", signatory_position="", legal_name="", inn="", legal_address=""
    )
    seller = SimpleNamespace(name="ООО Демо", inn="", legal_address="", phone="+998711234567", registration_number="")
    act = SimpleNamespace(
        verification_code="",
        issuer_signer_id=None,
        acceptor_signer_id=None,
        deal=SimpleNamespace(company=None, contact=None),
    )
    nodes = rt_documents._act_signatures(act, seller, profile)
    text = str(nodes)
    assert "Аскар Подписантов" in text and "Подписант:" not in text and "Директор" not in text
    requisites = str(rt_documents._requisites("Поставщик", "ООО Демо", seller, profile))
    assert "Аскар Подписантов" in requisites and "Подписант:" not in requisites and "Директор" not in requisites
    assert "+998 71 123 45 67" in requisites, "телефон одним видом и в реквизитах договора"
    profile.signatory_position = "Начальник отдела"
    assert "Начальник отдела: Аскар Подписантов" in str(
        rt_documents._requisites("Поставщик", "ООО Демо", seller, profile)
    )


def test_uzbek_defaults_of_the_erp_side_use_the_new_latin_alphabet():
    old = re.compile(r"sh|ch|o[ʻ'’`]|g[ʻ'’`]|[\u0400-\u04ff]", re.IGNORECASE)
    assert not old.search(defaults.COVER_REQUEST_FORMAT["uz"])


@pytest.mark.django_db
def test_a3_cover_parameter_off_means_no_intro_even_with_an_empty_template_text(world):
    _dress(world)
    _items(world["quote"])
    template = _quote_template(world["seller"], show_cover=False)
    html = _render(world["quote"])["html"]
    assert "благодарит Вас" not in html
    template.params = {"show_cover": True}
    template.save()
    assert "благодарит Вас" in _render(world["quote"])["html"]


@pytest.mark.django_db
def test_online_page_and_pdf_show_the_same_terms_notes_and_intro(world):
    from crm.services.documents import quote_document_extras

    _dress(world, requested_on=date(2026, 12, 5))
    _items(world["quote"])
    quote = world["quote"]
    quote.notes = "В цену включена доставка.\nГарантия — 12 месяцев."
    quote.delivery_note = "партиями"
    quote.save()
    QuoteItem.objects.filter(quote=quote).update(lead_time_days=0)  # колонки срока нет → срок в условиях
    extras = quote_document_extras(quote, quote.seller_company)
    html = _render(quote)["html"].replace(NBSP, " ")
    assert "до 150 дн." in html, "срок КП, вписанный руками, печатается у строк (одно правило срока)"
    for row in extras["quote_terms"]:
        if row["label"] == "Срок поставки":
            continue  # у строк срок есть — колонка вместо строки условий
        assert row["label"] in html and row["value"] in html, row
    for note in extras["quote_notes"]:
        assert note in html
    assert all("Место отгрузки" not in str(row) and "Прочие условия" not in str(row) for row in extras["quote_terms"])
    assert "благодарит Вас за проявленный интерес к нашей продукции и услугам." in html
    assert "благодарит Вас за проявленный интерес" in extras["cover_text"]
    assert "Seller LLC" not in str(extras["quote_terms"]), "адрес продавца как место отгрузки больше не выдумывается"


@pytest.mark.django_db
def test_b3_verification_address_is_the_one_issued_before(world):
    from crm.services.quotes.verification import ensure_quote_verification, quote_verify_url

    _dress(world)
    _items(world["quote"])
    seen = _render(world["quote"])
    code = ensure_quote_verification(world["quote"])
    world["quote"].refresh_from_db()
    assert seen["meta"].verification_code == code
    assert seen["meta"].verification_url == quote_verify_url(world["quote"]) == f"https://cabinet.example.test/v/{code}"


@pytest.mark.django_db
def test_issued_pdf_is_served_as_stored_and_never_redrawn_by_the_new_sheet(world):
    from django.core.files.base import ContentFile

    from crm.services.documents import pdf_is_stale

    _dress(world)
    _items(world["quote"])
    quote = world["quote"]
    quote.pdf_file.save("kp_issued.pdf", ContentFile(b"%PDF-1.4 stored when it was sent"), save=True)
    stored = quote.pdf_file.read()
    quote.pdf_file.close()
    _render(quote)  # новая вёрстка строит байты, но ничего не пишет в хранилище отправленного КП
    quote.refresh_from_db()
    quote.pdf_file.open("rb")
    assert quote.pdf_file.read() == stored
    quote.pdf_file.close()
    assert pdf_is_stale("quote", quote.pk, quote.pdf_file, is_draft=False) is False, "выпущенный отдаётся как есть"


@pytest.mark.django_db
def test_draft_has_no_qr_check_line_or_number(world):
    _dress(world)
    _items(world["quote"])
    seen = _render(world["quote"], draft=True)
    assert 'class="rt-foot-qr"' not in seen["html"] and 'class="rt-foot-verify"' not in seen["html"]
    assert "без номера" in seen["html"]


@pytest.mark.django_db
@pytest.mark.parametrize("lang", ["ru", "uz", "en"])
def test_document_language_is_a_parameter_not_the_staff_interface_language(world, lang):
    _dress(world)
    _items(world["quote"])
    with translation.override("en" if lang != "en" else "ru"):  # язык сотрудника — другой
        seen = _render(world["quote"], lang=lang)
    from rt_docs.labels import QUOTE_LABELS

    assert seen["meta"].kind_label == QUOTE_LABELS["kind"][lang]
    assert seen["meta"].closing == QUOTE_LABELS["regards"][lang]


@pytest.mark.django_db
def test_unit_is_taken_from_the_units_dictionary_in_the_document_language(world):
    from core.models import UnitOfMeasure

    UnitOfMeasure.objects.create(code="PCE", name="шт.", name_uz="dona", name_en="pcs")
    _dress(world)
    _items(world["quote"])
    assert "2 dona" in _render(world["quote"], lang="uz")["html"]
    assert "2 pcs" in _render(world["quote"], lang="en")["html"]
    assert "2 шт." in _render(world["quote"], lang="ru")["html"]


@pytest.mark.django_db
def test_unit_without_a_translation_stays_as_recorded(world):
    _dress(world)
    _items(world["quote"])
    assert "2 шт." in _render(world["quote"], lang="uz")["html"]


@pytest.mark.django_db
def test_footer_warning_of_the_generator_reaches_the_log_with_kind_and_number_only(world, caplog):
    """Подвал не поместился — предупреждение `rt_docs` не пропадает: строка в логе, без названий и реквизитов."""
    import dataclasses

    from rt_docs import pdf as rt_pdf

    _dress(world)
    _items(world["quote"])
    real = rt_pdf.render_pdf

    def warned(body, **kwargs):
        return dataclasses.replace(real(body, **kwargs), warnings=("Подвал не помещается: ООО Секрет",))

    with patch.object(rt_pdf, "render_pdf", warned), caplog.at_level("WARNING", logger=rt_documents.logger.name):
        _render(world["quote"])
    records = [r for r in caplog.records if "render warnings" in r.getMessage()]
    assert len(records) == 1, caplog.text
    line = records[0].getMessage()
    assert "kind=quote" in line and f"number={world['quote'].number}" in line
    assert "Секрет" not in line and "ООО" not in line


@pytest.mark.django_db
def test_no_warning_no_log_line(world, caplog):
    _dress(world)
    _items(world["quote"])
    with caplog.at_level("WARNING", logger=rt_documents.logger.name):
        _render(world["quote"])
    assert not [r for r in caplog.records if "render warnings" in r.getMessage()]


# ── REQ-CONTACT: удалённый контакт не печатается адресатом ────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_window_prints_no_archived_contact_for_a_deal_without_a_company(world):
    _dress(world)
    contact = world["deal"].contact
    assert rt_documents.window_of(None, contact)[0] == ("Директор департамента", "Рустамов Б. Н.")
    contact.archived_at = timezone.now()
    assert rt_documents.window_of(None, contact) == ((), None)


@pytest.mark.django_db
def test_legacy_quote_addressee_prints_no_archived_contact(world, settings):
    from crm.models import Deal

    _dress(world)
    settings.RT_DOCS_GRID = False
    Deal.objects.filter(pk=world["deal"].pk).update(company=None)
    quote = type(world["quote"]).objects.get(pk=world["quote"].pk)
    seen = _render(quote)
    assert "Рустамов Б. Н." in str(seen["body"])
    contact = world["deal"].contact
    contact.archived_at = timezone.now()
    contact.save(update_fields=["archived_at"])
    quote = type(world["quote"]).objects.get(pk=world["quote"].pk)
    assert "Рустамов Б. Н." not in str(_render(quote)["body"])


@pytest.mark.django_db
def test_archived_deal_contact_is_not_printed_as_the_addressee(world):
    """Контакт сделки удалён: человек в адресате не печатается (как при «контакта нет»: главный компании, иначе только
    организация); имя удалённого — ни в окне, ни в готовом КП. Архивное имя сортируется раньше активного."""
    from django.utils import timezone
    from parties.models import Contact

    _dress(world, contact=False)
    gone = Contact.objects.create(
        company=world["buyer"], name="Абдуллаев Алишер", position="Инженер", is_primary=True, archived_at=timezone.now()
    )
    lines, strong = rt_documents.window_of(world["buyer"], gone)
    assert lines[0] == 'АО "Пример-Клиент"' and strong == 0
    assert "Абдуллаев Алишер" not in lines and "Инженер" not in lines
    active = Contact.objects.create(company=world["buyer"], name="Яковлев Пётр", position="Директор", is_primary=True)
    lines, _strong = rt_documents.window_of(world["buyer"], gone)
    assert lines[1:3] == ("Директор", "Яковлев Пётр") and "Абдуллаев Алишер" not in lines

    world["deal"].contact = gone
    world["deal"].save(update_fields=["contact"])
    _items(world["quote"])
    meta = _render(world["quote"])["meta"]
    assert "Абдуллаев Алишер" not in meta.addressee and active.name in meta.addressee


@pytest.mark.django_db
def test_probe_a_line_without_a_term_prints_the_quote_term_and_pending_prints_pending(world):
    """Находка ревью QUOTE-V2-CLIENT: срока КП руками нет, строки 30 и 0 дней — PDF печатает «до 30 дн.» у обеих (запасной
    путь только в проекции, у рендера своего нет); у «срок уточняется» — слово «уточняется» и в PDF, и в публичной странице.
    """
    from django.template.loader import render_to_string

    from crm.services.calculation import LEAD_PENDING_NOTE
    from crm.services.documents import public_quote_page_context

    _dress(world)
    _items(world["quote"])  # строки 30 и 0
    quote = world["quote"]
    quote.delivery_lead_time_days = None
    quote.save()
    html = _render(quote)["html"].replace(NBSP, " ")
    assert html.count("до 30 дн.") == 2, "обе строки — 30: у второй срока нет, берётся срок КП"
    public = render_to_string("crm/quote_public_page.html", public_quote_page_context(quote)).replace(NBSP, " ")
    assert public.count("до 30 дн.") >= 2, "строки публичной страницы — те же 30 (плюс срок КП в условиях)"

    QuoteItem.objects.filter(quote=quote).update(lead_time_days=0)
    quote.delivery_lead_time_days, quote.delivery_note = 0, LEAD_PENDING_NOTE
    quote.save()
    html = _render(quote)["html"].replace(NBSP, " ")
    public = render_to_string("crm/quote_public_page.html", public_quote_page_context(quote)).replace(NBSP, " ")
    assert html.count("уточняется") >= 2 and public.count("уточняется") >= 2


@pytest.mark.django_db
def test_mixed_pending_prints_a_term_on_one_line_and_pending_on_the_other(world):
    """«Расчёт готов»: строка А — срок поставщика 30, строка Б — срока нет, у КП пометка «уточняется»: PDF и публичная
    страница печатают «до 30 дн.» у А и «уточняется» у Б (срок А Б не достаётся)."""
    from django.template.loader import render_to_string

    from crm.services.calculation import LEAD_PENDING_NOTE
    from crm.services.documents import public_quote_page_context

    _dress(world)
    _items(world["quote"])  # строки 30 и 0
    quote = world["quote"]
    quote.delivery_lead_time_days, quote.delivery_note = 0, LEAD_PENDING_NOTE
    quote.save()
    html = _render(quote)["html"].replace(NBSP, " ")
    public = render_to_string("crm/quote_public_page.html", public_quote_page_context(quote)).replace(NBSP, " ")
    for page in (html, public):
        assert page.count("до 30 дн.") == 1, "срок поставщика только у строки А"
        assert "уточняется" in page
