"""«Человек» отдельной записью (PTY-16, решение владельца 2026-12-13): срез 1 «расширить».

`Contact` остаётся тем, что видят экраны и API людей контрагента, — связью «человек — организация» (PTY-06): организация,
должность, главный. Здесь к каждой такой связи подбирается `Person` по ключу — e-mail в нижнем регистре, затем телефон E.164
(`person_keys`); совпавшие ключи — один человек и несколько связей, без ключа — отдельный человек без слияния. Сигнал
`post_save` вызывает `sync_contact` после каждого сохранения связи; изменение человека или его связей уходит событием
`uz.railtech.erp.person.upserted.v1` в outbox той же транзакции (`publish_person`). Схема — `packages/contracts/events/erp/`.

Что пишется куда: имя, e-mail, телефон, язык человека берутся из связи, если она у него единственная; у человека с
несколькими связями непустое значение не затирается (связи не сливаются, DECISIONS 2026-11-24). Telegram — копия колонок
связи для сведения: привязка принадлежит CRM (ADR-0023 п. 2).
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Optional

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_save
from django.utils import timezone
from parties.person_keys import normalize_email, normalize_phone, person_key
from rt_bus.errors import EventValidationError

from core import provenance

logger = logging.getLogger(__name__)

PERSON_UPSERTED = "uz.railtech.erp.person.upserted.v1"

_quiet: ContextVar[bool] = ContextVar("rt_person_events_quiet", default=False)


@contextmanager
def quiet():
    """Люди заводятся и связываются как обычно, но событий нет: загрузка прошлых записей не запускает процессы."""
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


#: Колонки связи, из которых строится человек и снимок события
_LINK_TRACKED = (
    "person_id",
    "company_id",
    "name",
    "email",
    "phone",
    "position",
    "language",
    "archived_at",
    "telegram_user_id",
    "telegram_username",
    "telegram_name",
)
#: Поля человека, которые берутся из связи
_PERSON_FIELDS = ("name", "email", "phone", "phone_e164", "language")
_TELEGRAM_FIELDS = ("telegram_user_id", "telegram_username", "telegram_name")


def _text(value: Any, limit: int) -> Optional[str]:
    text = str(value or "").strip()
    return text[:limit] or None


#: Поля связи, значения которых CRM держит копией (PTY-16, срез 3)
_LINK_VALUES = ("name", "email", "phone", "position")
#: Правило системы, за которым стоит явная правка сотрудника (из CRM, синхронным запросом)
STAFF_EDIT_RULE = "crm_staff_edit"


def _by_a_person() -> bool:
    """Правит человек, а не автоматика: только такие правки CRM переносит поверх своих непустых значений."""
    author = _editor.get()
    if author is None:
        return False
    return author.kind != provenance.AuthorKind.SYSTEM_RULE or author.ref == STAFF_EDIT_RULE


def person_data(person, user=None, edited: Optional[Dict[int, list]] = None) -> Dict[str, Any]:
    """`data` события: человек и все его связи целиком; `edited` — поля связи, которые сейчас правил человек."""
    from integration.models import CrmContactMapping
    from integration.services.event_builders import build_actor

    links = list(person.links.order_by("pk"))
    mapped = dict(
        CrmContactMapping.objects.filter(contact_id__in=[link.pk for link in links]).values_list(
            "contact_id", "crm_contact_id"
        )
    )
    return {
        "erp_person_id": int(person.pk),
        "actor": build_actor(user),
        "person": {
            "name": _text(person.name, 255) or str(person.pk),
            "email": _text(person.email, 254),
            "phone": _text(person.phone, 50),
            "phone_e164": person.phone_e164 or None,
            "language": person.language,
            "updated_at": person.updated_at.isoformat(),
        },
        "links": [
            {
                "erp_contact_id": int(link.pk),
                "erp_company_id": int(link.company_id),
                "crm_contact_id": mapped.get(link.pk),
                # Значения этой связи: у человека с несколькими связями они различаются (PTY-16, срез 3)
                "name": _text(link.name, 255),
                "email": _text(link.email, 254),
                "phone": _text(link.phone, 50),
                "position": _text(link.position, 255),
                "archived": link.archived_at is not None,
                **({"edited": edited[link.pk]} if edited and edited.get(link.pk) else {}),
            }
            for link in links
        ],
    }


def publish_person(person, user=None, edited: Optional[Dict[int, list]] = None):
    """Снимок человека в outbox текущей транзакции."""
    from integration.bus import get_bus

    if _quiet.get():
        return None
    try:
        # Точка сохранения: частично записанное событие не остаётся в outbox. Схема проверяется шиной до записи в outbox.
        with transaction.atomic():
            return get_bus().publish(
                PERSON_UPSERTED, person_data(person, user, edited), subject=f"person/{int(person.pk)}"
            )
    except EventValidationError:
        # Связь и человек уже записаны: сохранение контакта из-за снимка не падает. Ошибка схемы — в лог (`person_event_invalid`),
        # повтор — `manage.py publish_person_snapshots --person <id>` после исправления данных.
        logger.exception("person_event_invalid", extra={"erp_person_id": int(person.pk)})
        return None


_editor: ContextVar[Optional[provenance.Author]] = ContextVar("rt_person_editor", default=None)


@contextmanager
def edited_by(actor):
    """Кто правит связь в этом блоке: сотрудник (пользователь) или правило системы (`provenance.Author`).

    Автор правки в происхождении человека — тот, кто правил (ADR-0034 §5); `created_by` связи — кто её завёл, а не кто правит.
    Неаутентифицированный или пустой `actor` блок не меняет.
    """
    if isinstance(actor, provenance.Author):
        author = actor
    elif actor is not None and getattr(actor, "is_authenticated", False) and getattr(actor, "pk", None):
        author = provenance.Author.employee(actor)
    else:
        yield
        return
    token = _editor.set(author)
    try:
        yield
    finally:
        _editor.reset(token)


def _author(contact):
    """Автор правки человека: тот, кто правит сейчас (`edited_by`), иначе правило `person_sync` — не `created_by`."""
    return _editor.get() or provenance.Author.system("person_sync")


def _from_contact(contact) -> Dict[str, Any]:
    email = normalize_email(contact.email)
    return {
        "name": (contact.name or "").strip()[:255] or "—",
        "email": email,
        "phone": (contact.phone or "").strip()[:50],
        "phone_e164": normalize_phone(contact.phone),
        "language": contact.language or "ru",
    }


def _find(kind: str, key: str):
    from parties.models import Person

    if kind == "email":
        return Person.objects.select_for_update().filter(email=key).first()
    if kind == "phone":
        return Person.objects.select_for_update().filter(email="", phone_e164=key).first()
    return None


def _create(contact, values: Dict[str, Any], kind: str, key: str):
    from parties.models import Person

    origin = provenance.Origin.record("parties.contact", contact.pk)
    fields = {**values, **{name: getattr(contact, name) for name in _TELEGRAM_FIELDS}}
    try:
        with transaction.atomic():
            return provenance.create(Person, origin=origin, author=_author(contact), fields=fields), True
    except IntegrityError:
        # Параллельная связь с тем же ключом успела раньше: берём её человека
        found = _find(kind, key)
        if found is None:
            raise
        return found, False


def _fits(person, kind: str, key: str) -> bool:
    if kind == "email":
        return person.email == key
    if kind == "phone":
        return person.email == "" and person.phone_e164 == key
    return True  # у связи нет ключа (оба поля пусты): остаётся у своего человека


def _key_free(kind: str, key: str, person) -> bool:
    from parties.models import Person

    q = Q(email=key) if kind == "email" else Q(email="", phone_e164=key)
    return not Person.objects.filter(q).exclude(pk=person.pk).exists()


def _links_count(person) -> int:
    return person.links.count()


#: Поля, которые пустое значение единственной связи очищает у человека (имя обязательно и не очищается)
_CLEARABLE = ("email", "phone", "phone_e164", "telegram_user_id", "telegram_username", "telegram_name")


def _link_value(link, name: str) -> Any:
    """Значение поля человека, каким оно выходит из связи."""
    if name in ("email", "phone_e164"):
        return _from_contact(link)[name]
    return getattr(link, name)


def _in_other_links(person, contact, name: str) -> bool:
    """Есть ли у человека в другой действующей (не архивной) связи то же значение, что сейчас у него."""
    current = getattr(person, name)
    return any(
        _link_value(link, name) == current
        for link in person.links.exclude(pk=contact.pk).filter(archived_at__isnull=True)
    )


def _refresh(person, contact, values: Dict[str, Any]) -> bool:
    """Подтянуть поля человека из связи; `True` — что-то изменилось.

    Непустое значение единственной связи заменяет поле человека; пустое — очищает его (стёртый у контакта телефон не остаётся
    у человека). У человека с несколькими связями непустое не затирается, а пустое очищает поле, только если того же значения нет и в
    других действующих связях.
    """
    sole = _links_count(person) <= 1
    changes: Dict[str, Any] = {}
    for name, value in (*values.items(), *((n, getattr(contact, n)) for n in _TELEGRAM_FIELDS)):
        current = getattr(person, name)
        if current == value:
            continue
        if value in (None, ""):
            if (
                name in _CLEARABLE
                and current not in (None, "")
                and (sole or not _in_other_links(person, contact, name))
            ):
                changes[name] = "" if isinstance(current, str) else None
            continue
        if sole or current in (None, ""):
            changes[name] = value
    # ключ человека держит база: e-mail и телефон-ключ не отнимаем у чужого
    taken = changes.get("phone_e164") and not person.email and not _key_free("phone", changes["phone_e164"], person)
    if taken:
        changes.pop("phone_e164")
        changes.pop("phone", None)
    if not changes:
        return False
    provenance.update(
        person,
        origin=provenance.Origin.record("parties.contact", contact.pk),
        author=_author(contact),
        fields=changes,
        partial=True,
    )
    return True


def _touch(person) -> None:
    from parties.models import Person

    Person.objects.filter(pk=person.pk).update(updated_at=timezone.now())
    person.refresh_from_db(fields=["updated_at"])


def republish(person, edited: Optional[Dict[int, list]] = None) -> None:
    """Повторный снимок того же человека (появилось сопоставление): с новым моментом, иначе получатель примет его за
    повтор первого и не внесёт пометки `edited`."""
    _touch(person)
    publish_person(person, edited=edited)


def sync_contact(contact, *, link_changed: bool = True, edited: Optional[list] = None) -> None:
    """Привести человека связи в порядок: подобрать по ключу или завести, обновить поля, при изменении — событие.

    `link_changed` — менялось ли то, что уходит в снимок связи (организация, должность, архив, человек); без изменений и без
    правок человека событие не публикуется.
    """
    from parties.models import Contact, Person

    values = _from_contact(contact)
    kind, key = person_key(contact.email, contact.phone)
    with transaction.atomic():
        person = Person.objects.select_for_update().filter(pk=contact.person_id).first() if contact.person_id else None
        left = None  # человек, от которого связь ушла
        joined_existing = False
        changed = False
        if person is not None and not _fits(person, kind, key):
            # Ключ связи изменился. Единственная связь (или человек без e-mail, которому пришёл e-mail) — тот же человек
            # с новым ключом, если ключ свободен; иначе связь уходит к человеку с таким ключом.
            adopt = _key_free(kind, key, person) and (
                _links_count(person) <= 1 or (kind == "email" and person.email == "")
            )
            if adopt:
                fields = {"email": values["email"]} if kind == "email" else {"email": "", "phone_e164": key}
                provenance.update(
                    person,
                    origin=provenance.Origin.record("parties.contact", contact.pk),
                    author=_author(contact),
                    fields=fields,
                    partial=True,
                )
                changed = True
            else:
                left, person = person, None
        if person is None:
            person = _find(kind, key) if key else None
            created = False
            if person is None:
                person, created = _create(contact, values, kind, key)
            Contact.objects.filter(pk=contact.pk).update(person=person)
            contact.person = person
            changed = changed or created
            link_changed = True
            joined_existing = not created and left is not None
        # Связь перешла к другому существующему человеку: его поля не дописываются из чужой связи (связи не сливаются)
        if not joined_existing:
            changed = _refresh(person, contact, values) or changed
        if changed or link_changed:
            if not changed:
                _touch(person)  # связи изменились, поля нет: порядок снимков — по `updated_at`
            publish_person(person, edited={contact.pk: edited} if edited else None)
        if left is not None:
            _touch(left)
            publish_person(left)


def _remember(sender, instance, **kwargs) -> None:
    if instance.pk is None:
        instance._rt_person_before = None
        return
    row = sender.objects.filter(pk=instance.pk).values(*_LINK_TRACKED).first()
    instance._rt_person_before = row


def _sync_after_save(sender, instance, created, raw=False, **kwargs) -> None:
    if raw:  # загрузка фикстур
        return
    before = getattr(instance, "_rt_person_before", None)
    current = {name: getattr(instance, name) for name in _LINK_TRACKED}
    if created or before is None:
        link_changed = True
    else:
        link_changed = any(
            before[name] != current[name]
            for name in ("company_id", "name", "email", "phone", "position", "archived_at", "person_id")
        )
    if not created and before is not None and before == current:
        return
    edited = None
    if not created and before is not None and _by_a_person():
        edited = [name for name in _LINK_VALUES if before[name] != current[name]]
    sync_contact(instance, link_changed=link_changed, edited=edited)


def _after_delete(sender, instance, **kwargs) -> None:
    """Связь снята (контакт удалён): снимок человека без неё; сам человек остаётся записью."""
    from parties.models import Person

    person = Person.objects.filter(pk=instance.person_id).first() if instance.person_id else None
    if person is None:
        return
    with transaction.atomic():
        _touch(person)
        publish_person(person)


def connect() -> None:
    from parties.models import Contact

    pre_save.connect(_remember, sender=Contact, dispatch_uid="rt_person_before")
    post_save.connect(_sync_after_save, sender=Contact, dispatch_uid="rt_person_after")
    post_delete.connect(_after_delete, sender=Contact, dispatch_uid="rt_person_deleted")


def publish_all_snapshots(*, batch: int = 200, after: int = 0, person: Optional[int] = None, progress=None):
    """Снимки людей в outbox пачками (одна транзакция на пачку), по номеру; `(опубликовано, не опубликовано)`.

    Общий путь команды `publish_person_snapshots` и разовой задачи `parties.issue_person_snapshots`. `progress(опубликовано,
    последний номер)` вызывается после пачки,
    """
    from parties.models import Person

    people = Person.objects.order_by("pk")
    if person:
        people = people.filter(pk=person)
    last, published, failed = after, 0, 0
    while True:
        chunk = list(people.filter(pk__gt=last)[:batch])
        if not chunk:
            return published, failed
        with transaction.atomic():
            for item in chunk:
                if publish_person(item) is None:
                    failed += 1
                else:
                    published += 1
        last = chunk[-1].pk
        if progress:
            progress(published, last)
