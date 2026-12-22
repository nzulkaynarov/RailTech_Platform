"""WAY-2: кто в компании клиента может действовать — имя коллеги вместо немого отказа.

Отказ «нет права» (`CanAct`) и профиль сессии (`/me`) называют держателей права действовать (принять КП, подписать
договор, приложить платёжку, принять акт и поставку) и, если держателей нет, администраторов компании, которые могут
выдать право. Только имена: почта и телефон коллеги клиенту не отдаются. Вызывающего в списках нет.
"""

from __future__ import annotations

from parties.models import Company, Contact, active_contact_q

#: Сколько имён называет отказ: длиннее список не помещается в одну короткую фразу.
MAX_NAMED = 5


def _names(company: Company, exclude_pk: int | None, **flags) -> list[dict]:
    people = Contact.objects.filter(active_contact_q(), company=company, **flags).order_by("-is_primary", "name", "pk")
    if exclude_pk is not None:
        people = people.exclude(pk=exclude_pk)
    return [{"name": name} for name in people.values_list("name", flat=True)[:MAX_NAMED] if name]


def who_can_act(company: Company, *, exclude_contact_id: int | None = None) -> dict:
    """`{"holders": [{name}], "grantors": [{name}]}`: держатели права действовать; администраторы — только если держателей нет."""
    holders = _names(company, exclude_contact_id, can_act=True)
    grantors = [] if holders else _names(company, exclude_contact_id, is_admin=True)
    return {"holders": holders, "grantors": grantors}
