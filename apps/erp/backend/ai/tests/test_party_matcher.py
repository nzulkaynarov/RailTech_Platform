"""Единый сопоставитель контрагента (ЗАЯВКА-ПИСЬМО L1): у каждого кандидата своя причина и оценка, факты возвращаются
как получены, название сравнивается устойчиво к раскладке, «ё» и форме организации; неточное — только кандидат."""

import pytest
from ai.services.party_matcher import AMBIGUOUS, MATCHED, NONE, PartyClues, emails_in, match_party, normalize_name
from django.utils import timezone
from parties.models import Company, Contact

from core.models import Country


def company(name: str, inn: str | None = None, **extra) -> Company:
    return Company.objects.create(name=name, inn=inn, **extra)


def contact(owner: Company, email: str, **extra) -> Contact:
    return Contact.objects.create(company=owner, name="Контакт", email=email, **extra)


@pytest.mark.django_db
def test_tax_id_gives_exactly_one_company_beats_the_address_and_carries_reason_score_and_facts():
    target = company("ООО Ромашка", "300100200")
    other = company("ООО Лютик", "300100201")
    contact(other, "boss@lutik.uz")
    clues = PartyClues(tax_id="300100200", emails=("boss@lutik.uz",), name="Ромашка")
    found = match_party(clues)
    assert (found.state, found.company_id) == (MATCHED, target.pk)
    assert [(c.reason, c.score) for c in found.candidates] == [("tax_id", 100)]
    assert found.as_dict()["facts"] == {
        "tax_id": "300100200",
        "registration_number": "",
        "country": "",
        "emails": ["boss@lutik.uz"],
        "name": "Ромашка",
    }


@pytest.mark.django_db
def test_registration_number_needs_the_country_and_numbers_of_other_countries_do_not_collide():
    kz = Country.objects.update_or_create(code="KZ", defaults={"alpha2": "KZ", "alpha3": "KAZ", "name": "Казахстан"})[0]
    cn = Country.objects.update_or_create(code="CN", defaults={"alpha2": "CN", "alpha3": "CHN", "name": "Китай"})[0]
    first = company("Foreign One", None, registration_number="91310000X", country=kz)
    company("Foreign Two", None, registration_number="91310000X", country=cn)
    assert match_party(PartyClues(registration_number="91310000X")).state == NONE, "без страны номер не признак"
    found = match_party(PartyClues(registration_number="91310000x", country="kaz"))
    assert (found.state, found.company_id) == (MATCHED, first.pk)
    assert found.candidates[0].reason == "registration_number"
    assert match_party(PartyClues(registration_number="91310000X", country="Китай")).company_id != first.pk


@pytest.mark.django_db
def test_exact_contact_address_matches_and_two_companies_on_it_are_ambiguous_not_guessed():
    first, second = company("Альфа", "300100210"), company("Бета", "300100211")
    contact(first, "pm@alfa.uz")
    assert match_party(PartyClues(emails=("PM@alfa.uz",))).company_id == first.pk
    contact(second, "pm@alfa.uz")
    found = match_party(PartyClues(emails=("pm@alfa.uz",)))
    assert found.state == AMBIGUOUS and found.company_id is None
    assert {c.company_id for c in found.candidates} == {first.pk, second.pk}
    assert {c.reason for c in found.candidates} == {"contact_email"}


@pytest.mark.django_db
def test_domain_of_contacts_matches_one_company_but_public_mail_never_does():
    target = company("Гамма", "300100220")
    contact(target, "a@gamma.uz")
    found = match_party(PartyClues(emails=("new.person@gamma.uz",)))
    assert found.candidates[0].reason == "domain" and found.candidates[0].score < 90
    contact(target, "someone@gmail.com")
    assert match_party(PartyClues(emails=("other@gmail.com",))).state == NONE


@pytest.mark.django_db
def test_company_main_address_is_matched():
    target = company("Дельта", "300100230", email="office@delta.uz")
    found = match_party(PartyClues(emails=("office@delta.uz",)))
    assert (found.candidates[0].reason, found.company_id) == ("company_email", target.pk)


@pytest.mark.django_db
def test_name_matches_exactly_after_normalising_form_yo_and_lookalike_letters():
    target = company("ООО «Пример»", "300100240")
    assert match_party(PartyClues(name="Пример, ООО")).company_id == target.pk
    found = match_party(PartyClues(name="OOO «Пpимep»"))  # латинские p и e внутри русского слова
    assert (found.state, found.company_id) == (MATCHED, target.pk) and found.candidates[0].score == 100
    elka = company("Ёлка СП", "300100241")
    assert match_party(PartyClues(name="Елка")).company_id == elka.pk


@pytest.mark.django_db
def test_similar_name_is_only_a_candidate_with_its_score_and_a_distant_one_is_none():
    target = company("ООО «Ромашкино Трейд»", "300100245")
    found = match_party(PartyClues(name="Ромашкина Трейд"))  # опечатка в одной букве
    assert found.state == AMBIGUOUS and found.company_id is None, "похожее не выбирается само"
    assert found.candidates[0].company_id == target.pk and 85 <= found.candidates[0].score < 100
    assert found.candidates[0].reason == "name"
    assert match_party(PartyClues(name="Ромашка Логистика")).state == NONE


@pytest.mark.django_db
def test_long_name_with_one_letter_difference_is_not_matched_by_itself():
    target = company("ООО «Восток Логистика»", "300100270")
    found = match_party(PartyClues(name="ООО «Восток Логистик»"))
    assert found.state == AMBIGUOUS and found.company_id is None
    assert found.candidates[0].company_id == target.pk and found.candidates[0].score < 100
    assert match_party(PartyClues(name="ООО «Восток Логистика»")).state == MATCHED


@pytest.mark.django_db
def test_archived_company_and_archived_contact_are_not_matched():
    gone = company("Эпсилон", "300100250", is_active=False)
    assert match_party(PartyClues(tax_id="300100250")).state == NONE
    live = company("Дзета", "300100251")
    contact(live, "x@zeta.uz", archived_at=timezone.now())
    assert match_party(PartyClues(emails=("x@zeta.uz",))).state == NONE
    assert gone.pk != live.pk


@pytest.mark.django_db
def test_own_company_is_never_a_counterparty(settings):
    own = company("Мы", "300100260")
    contact(own, "boss@we.uz")
    settings.OWN_COMPANY_ID = own.pk
    assert match_party(PartyClues(tax_id="300100260", emails=("boss@we.uz",), name="Мы")).state == NONE


@pytest.mark.django_db
def test_no_clues_is_none_and_keeps_the_facts():
    company("Эта", "300100270")
    found = match_party(PartyClues(name="x"))
    assert found.state == NONE and found.as_dict()["facts"]["name"] == "x"


def test_text_helpers():
    assert emails_in("Пишите: A.B@Mail.Example.uz, и ещё a.b@mail.example.uz.") == ("a.b@mail.example.uz",)
    assert normalize_name('ООО "Ромашка-Трейд"') == "ромашка трейд"
    assert normalize_name("OOO «Пpимep»") == "пример"
    assert normalize_name("Ёлка") == "елка"
    assert normalize_name("Example Co.") == "example"
    assert normalize_name("СП Пример") == "пример"
