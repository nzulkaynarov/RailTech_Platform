"""Единый сопоставитель контрагента для писем (ЗАЯВКА-ПИСЬМО L1): один результат только при однозначном совпадении."""

import pytest
from ai.services.party_matcher import AMBIGUOUS, MATCHED, NONE, PartyClues, emails_in, match_party, normalize_name
from django.utils import timezone
from parties.models import Company, Contact


def company(name: str, inn: str | None = None, **extra) -> Company:
    return Company.objects.create(name=name, inn=inn, **extra)


def contact(owner: Company, email: str, **extra) -> Contact:
    return Contact.objects.create(company=owner, name="Контакт", email=email, **extra)


@pytest.mark.django_db
def test_tax_id_gives_exactly_one_company_and_beats_the_address():
    target = company("ООО Ромашка", "300100200")
    other = company("ООО Лютик", "300100201")
    contact(other, "boss@lutik.uz")
    found = match_party(PartyClues(tax_id="300100200", emails=("boss@lutik.uz",)))
    assert (found.state, found.basis, found.company_id) == (MATCHED, "tax_id", target.pk)


@pytest.mark.django_db
def test_exact_contact_address_matches_and_two_companies_on_it_are_ambiguous_not_guessed():
    first, second = company("Альфа", "300100210"), company("Бета", "300100211")
    contact(first, "pm@alfa.uz")
    assert match_party(PartyClues(emails=("PM@alfa.uz",))).company_id == first.pk
    contact(second, "pm@alfa.uz")
    found = match_party(PartyClues(emails=("pm@alfa.uz",)))
    assert found.state == AMBIGUOUS and found.company_id is None
    assert {c.company_id for c in found.candidates} == {first.pk, second.pk}


@pytest.mark.django_db
def test_domain_of_contacts_matches_one_company_but_public_mail_never_does():
    target = company("Гамма", "300100220")
    contact(target, "a@gamma.uz")
    assert match_party(PartyClues(emails=("new.person@gamma.uz",))).basis == "domain"
    contact(target, "someone@gmail.com")
    assert match_party(PartyClues(emails=("other@gmail.com",))).state == NONE


@pytest.mark.django_db
def test_company_main_address_is_matched():
    target = company("Дельта", "300100230", email="office@delta.uz")
    found = match_party(PartyClues(emails=("office@delta.uz",)))
    assert (found.basis, found.company_id) == ("company_email", target.pk)


@pytest.mark.django_db
def test_name_matches_only_exactly_after_normalising_the_legal_form():
    target = company("ООО «Ромашка»", "300100240")
    assert match_party(PartyClues(name="Ромашка, ООО")).company_id == target.pk
    assert match_party(PartyClues(name="Ромашка Трейд")).state == NONE, "похожее не выбирается"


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
def test_no_clues_is_none():
    company("Эта", "300100270")
    assert match_party(PartyClues()).state == NONE


def test_text_helpers():
    assert emails_in("Пишите: A.B@Mail.Example.uz, и ещё a.b@mail.example.uz.") == ("a.b@mail.example.uz",)
    assert normalize_name('ООО "Ромашка-Трейд"') == "ромашка трейд"
