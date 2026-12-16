"""REQ-CONTACT: смена контакта заявки идёт под блокировкой строки заявки (`FOR NO KEY UPDATE`), как другие пути, что меняют
заявку и её КП (порядок «заявка, потом КП» — `test_quote_withdraw_race.py`). Мутационная проверка — в описании PR:
`_locked_deal_or_404` -> `_deal_or_404` в `set_request_contact` — тест краснеет."""

from __future__ import annotations

import pytest
from parties.models import Contact

from crm.models import Deal
from crm.services import calculation as calc
from crm.tests.test_calc import world  # noqa: F401 — фикстура world
from crm.tests.test_quote_withdraw_race import _deal_is_locked_by_another, lookups  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)


def test_set_request_contact_holds_the_deal_row_lock_until_commit(world, monkeypatch):  # noqa: F811
    person = Contact.objects.create(company=world["deal"].company, name="Locked", email="locked@example.test")
    seen = []
    original = calc.can_close_request

    def probe(deal, user):
        # Сразу после чтения заявки и до любой записи: сама запись (`UPDATE`) тоже берёт блокировку строки и маскировала бы её отсутствие.
        if not seen:  # первый вызов — проверка права в `set_request_contact`; следующие — сборка карточки после записи
            seen.append(_deal_is_locked_by_another(deal.pk))
        return original(deal, user)

    monkeypatch.setattr(calc, "can_close_request", probe)
    calc.set_request_contact(world["deal"].pk, world["supply"], person.pk)
    assert seen == [True], "строка заявки не заблокирована до записи: смена контакта гонится с другими путями"
    assert Deal.objects.get(pk=world["deal"].pk).contact_id == person.pk
    assert not _deal_is_locked_by_another(world["deal"].pk), "блокировка осталась после коммита"
