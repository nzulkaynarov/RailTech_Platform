"""WAY-2: кто в компании клиента может действовать — имя коллеги вместо немого отказа.

Отказ «нет права» (`CanAct`) и профиль сессии (`/me`) называют:
- `holders` — коллег с правом действовать, которые уже входили в кабинет и могут войти сейчас;
- `pending` — коллег с правом, которые войти могут, но ещё не входили (отдельный случай, не «никого»);
- `manager` — менеджера компании у нас (имя и телефон, если есть): право вернёт он. Заполнен, только если назвать некого.
Только имена: почта и телефон коллеги клиенту не отдаются. Вызывающий в списках не стоит. Гостю по ссылке на документ
имён не дают вовсе (`who_can` в ответе нет).
"""

from __future__ import annotations

from parties.models import Company, Contact, active_contact_q

#: Сколько имён отдаёт сервер: длиннее список не помещается в одну короткую фразу (кабинет показывает три).
MAX_NAMED = 5


def can_sign_in(contact: Contact) -> bool:
    """Контакту есть чем войти в кабинет: почта (код и ссылка) или привязанный Telegram; архивный не входит."""
    return contact.archived_at is None and bool(contact.email or contact.telegram_user_id)


def other_actor_can_sign_in(company: Company, *, excluding_pk: int) -> bool:
    """Есть ли в компании другой держатель права действовать, которому есть чем войти."""
    people = Contact.objects.filter(active_contact_q(), company=company, can_act=True).exclude(pk=excluding_pk)
    return any(can_sign_in(person) for person in people)


def _manager(company: Company) -> dict | None:
    from portal.services.requests import _client_manager

    user = _client_manager(company)
    if user is None or not user.is_active:
        return None
    name = (user.get_full_name() or user.email or "").strip()
    return {"name": name, "phone": (user.phone or "").strip() or None} if name else None


def who_can_act(company: Company, *, exclude_contact_id: int | None = None) -> dict:
    """`{"holders": [{name}], "pending": [{name}], "manager": {name, phone}|None}`."""
    people = Contact.objects.filter(active_contact_q(), company=company, can_act=True).order_by(
        "-is_primary", "name", "pk"
    )
    if exclude_contact_id is not None:
        people = people.exclude(pk=exclude_contact_id)
    holders: list[dict] = []
    pending: list[dict] = []
    for person in people:
        if not person.name or not can_sign_in(person):
            continue
        (holders if person.last_login_at else pending).append({"name": person.name})
    holders, pending = holders[:MAX_NAMED], pending[:MAX_NAMED]
    return {"holders": holders, "pending": pending, "manager": None if holders or pending else _manager(company)}
