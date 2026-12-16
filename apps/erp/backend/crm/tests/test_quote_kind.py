"""TEMPLATES-QUOTE-KIND: вид «КП» в службе шаблонов — текст по языкам, правка в самом КП, закрепление при отправке."""

import pytest

from crm.models import DocumentTemplate, DocumentTemplateKind
from crm.services import calculation as calc
from crm.services.documents import quote_kind
from crm.services.documents.blank import freeze_quote_cover, quote_cover_view, quote_document_extras
from crm.tests.test_sign_draft_mark import world  # noqa: F401 — общий мир продавца, сделки и КП

pytestmark = pytest.mark.django_db


def _template(seller, **fields):
    return DocumentTemplate.objects.create(
        company=seller, name="КП", kind=DocumentTemplateKind.objects.get(code="QUOTE"), **fields
    )


def test_kind_and_platform_sample_exist_in_three_languages():
    sample = quote_kind.sample_template()
    assert sample is not None and sample.is_sample and sample.company_id is None
    for lang in ("ru", "uz", "en"):
        assert "{{seller}}" in quote_kind.template_text(sample, lang)


def test_cover_follows_the_language_of_the_template(world):  # noqa: F811
    _template(world["seller"], body_html="<p>Привет</p>", body_html_uz="<p>Salom</p>", body_html_en="<p>Hello</p>")
    texts = quote_cover_view(world["quote"])["texts"]
    assert (texts["ru"], texts["uz"], texts["en"]) == ("Привет", "Salom", "Hello")


def test_language_without_company_text_falls_back_to_the_sample(world):  # noqa: F811
    _template(world["seller"], body_html="<p>Привет</p>")
    texts = quote_cover_view(world["quote"])["texts"]
    assert texts["ru"] == "Привет" and "minnatdorçilik" in texts["uz"]


def test_edit_of_this_quote_wins_and_does_not_touch_the_template(world):  # noqa: F811
    template = _template(world["seller"], body_html="<p>Общий текст</p>")
    quote = world["quote"]
    quote.cover_text = {"ru": "Текст только этого КП"}
    quote.save()
    assert quote_cover_view(quote)["texts"]["ru"] == "Текст только этого КП"
    assert quote_cover_view(quote)["edited"] == ["ru"]
    template.refresh_from_db()
    assert quote_kind.template_text(template, "ru") == "Общий текст"
    assert quote_document_extras(quote, world["seller"])["cover_text"] == "Текст только этого КП"


def test_sent_quote_keeps_its_text_after_the_template_changes(world):  # noqa: F811
    template = _template(world["seller"], body_html="<p>Было</p>", body_html_en="<p>Was</p>")
    quote = world["quote"]
    assert set(freeze_quote_cover(quote)) == {"ru", "uz", "en"}
    template.body_html = "<p>Стало</p>"
    template.save()
    quote.refresh_from_db()
    assert quote_cover_view(quote)["texts"]["ru"] == "Было"
    assert quote_document_extras(quote, world["seller"])["cover_text"] == "Было"


def test_freeze_keeps_an_edit_made_before_sending(world):  # noqa: F811
    _template(world["seller"], body_html="<p>Шаблон</p>")
    quote = world["quote"]
    quote.cover_text = {"ru": "Правка"}
    quote.save()
    freeze_quote_cover(quote)
    quote.refresh_from_db()
    assert quote.cover_text["ru"] == "Правка" and quote.cover_text["en"]


def test_freeze_keeps_the_text_off_state_when_the_template_is_turned_on_later(world):  # noqa: F811
    template = _template(world["seller"], body_html="<p>Шаблон</p>", params={"show_cover": False})
    quote = world["quote"]
    assert set(freeze_quote_cover(quote)) == {"ru", "uz", "en"}
    template.params = {"show_cover": True}
    template.save()
    quote.refresh_from_db()
    assert quote_document_extras(quote, world["seller"])["cover_text"] == ""
    assert quote_cover_view(quote)["texts"] == {"ru": "", "uz": "", "en": ""}


def test_params_are_validated_and_shown():
    with pytest.raises(Exception, match="TEMPLATE_PARAMS_INVALID"):
        quote_kind.clean_params({"print_own_article": "yes"})
    with pytest.raises(Exception, match="TEMPLATE_PARAMS_INVALID"):
        quote_kind.clean_params({"unknown": True})
    assert quote_kind.params_of(None) == quote_kind.PARAM_DEFAULTS


def test_calc_terms_edit_is_per_language_and_empty_returns_to_the_template(world):  # noqa: F811
    quote = world["quote"]
    assert calc._merged_cover_text(quote, {"ru": " Свой "}) == {"ru": "Свой"}
    quote.cover_text = {"ru": "Свой", "en": "Own"}
    assert calc._merged_cover_text(quote, {"ru": ""}) == {"en": "Own"}
    for bad in ({"de": "x"}, {"ru": 5}, "x", {"ru": "я" * 2001}):
        with pytest.raises(calc.CalcError):
            calc._merged_cover_text(quote, bad)
