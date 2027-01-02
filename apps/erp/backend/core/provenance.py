"""The only way to create or edit records that carry the provenance part (ADR-0034 §5, ERP slice IMP-1v).

    provenance.create(Product, origin=Origin.manual(), author=Author.employee(user), fields={...})
    provenance.update(product, origin=..., author=..., fields={"name": "New"})
    provenance.upsert(SupplierOffer, lookup={...}, defaults={...}, origin=..., author=...)

Without origin or author the call raises and saves nothing. Every changed field appends a `FieldOrigin` row; previous
values are never overwritten there (the table is append-only at the database level).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction
from django.utils import timezone

from core.models.provenance import AuthorKind, FieldHow, FieldOrigin, OriginKind, ProvenanceMixin

UNTRACKED = frozenset({"id", "created_at", "updated_at", "origin_kind", "origin_ref", "author_kind", "author_ref"})

#: Required keys of `origin_ref` per kind: the kind defines the reference form (ADR-0034 §5).
REF_KEYS: dict[str, tuple[str, ...]] = {
    OriginKind.IMPORT: ("import_id",),
    OriginKind.LETTER: ("letter_id",),
    OriginKind.CHANNEL: ("message_id",),
    OriginKind.CABINET: ("submission_id",),
    OriginKind.RECORD: ("type", "id"),
    OriginKind.MANUAL: (),
    OriginKind.BUS_EVENT: ("event_id",),
}


class ProvenanceError(Exception):
    """Origin or author is missing or malformed: nothing is saved."""


class ProvenanceRequired(ProvenanceError):
    """A business record was about to be created outside the service."""


@dataclass(frozen=True)
class Origin:
    kind: str
    ref: dict = field(default_factory=dict)

    @classmethod
    def manual(cls, **ref) -> "Origin":
        return cls(OriginKind.MANUAL, ref)

    @classmethod
    def imported(cls, import_id, **ref) -> "Origin":
        return cls(OriginKind.IMPORT, {"import_id": str(import_id), **ref})

    @classmethod
    def cabinet(cls, submission_id, **ref) -> "Origin":
        return cls(OriginKind.CABINET, {"submission_id": str(submission_id), **ref})

    @classmethod
    def bus_event(cls, event_id, **ref) -> "Origin":
        return cls(OriginKind.BUS_EVENT, {"event_id": str(event_id), **ref})

    @classmethod
    def record(cls, type_: str, id_) -> "Origin":
        return cls(OriginKind.RECORD, {"type": type_, "id": str(id_)})

    def validate(self) -> None:
        if self.kind not in REF_KEYS:  # before_provenance only comes from the data migration, never from code
            raise ProvenanceError(f"ORIGIN_KIND_INVALID:{self.kind}")
        missing = [key for key in REF_KEYS[self.kind] if self.ref.get(key) in (None, "")]
        if missing:
            raise ProvenanceError(f"ORIGIN_REF_INCOMPLETE:{self.kind}:{','.join(missing)}")


@dataclass(frozen=True)
class Author:
    kind: str
    ref: str

    @classmethod
    def employee(cls, user) -> "Author":
        pk = getattr(user, "pk", None)
        if pk is None:
            raise ProvenanceError("AUTHOR_INVALID:employee")
        return cls(AuthorKind.EMPLOYEE, str(pk))

    @classmethod
    def cabinet_user(cls, contact) -> "Author":
        pk = getattr(contact, "pk", contact)
        if pk is None:
            raise ProvenanceError("AUTHOR_INVALID:cabinet_user")
        return cls(AuthorKind.CABINET_USER, str(pk))

    @classmethod
    def external_sender(cls, sender: str) -> "Author":
        return cls(AuthorKind.EXTERNAL_SENDER, str(sender))

    @classmethod
    def system(cls, rule: str) -> "Author":
        return cls(AuthorKind.SYSTEM_RULE, rule)

    def validate(self) -> None:
        if self.kind not in AuthorKind.values or not self.ref:
            raise ProvenanceError(f"AUTHOR_INVALID:{self.kind}")


#: Test-only fallback so legacy fixtures that build cards directly keep working; set by the ERP conftest, never in prod.
_test_default: Optional[tuple[Origin, Author]] = None


def set_test_default(value: Optional[tuple[Origin, Author]]) -> None:
    global _test_default
    _test_default = value


def apply_test_default(instance: ProvenanceMixin) -> None:
    if _test_default is not None:
        _stamp(instance, *_test_default)


def _check(origin, author) -> None:
    if not isinstance(origin, Origin) or not isinstance(author, Author):
        raise ProvenanceError("ORIGIN_AND_AUTHOR_REQUIRED")
    origin.validate()
    author.validate()


def _stamp(instance: ProvenanceMixin, origin: Origin, author: Author) -> None:
    instance.origin_kind = str(origin.kind)
    instance.origin_ref = dict(origin.ref)
    instance.author_kind = str(author.kind)
    instance.author_ref = author.ref


def _plain(value: Any) -> Any:
    if isinstance(value, models.Model):
        return value.pk
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def _tracked(instance: ProvenanceMixin) -> dict[str, models.Field]:
    skip = UNTRACKED | set(instance.provenance_untracked)
    return {f.name: f for f in instance._meta.concrete_fields if f.name not in skip}


def _value(field: models.Field, raw: Any) -> Any:
    """Comparable JSON value: decimals are quantized like the column (`10` and `10.00` are the same price)."""
    if isinstance(field, models.DecimalField) and raw is not None:
        raw = Decimal(str(raw)).quantize(Decimal(1).scaleb(-field.decimal_places))
    return _plain(raw)


def _current(instance, fields: dict[str, models.Field]) -> dict[str, Any]:
    return {name: _value(f, getattr(instance, f.attname)) for name, f in fields.items()}


def _how(origin: Origin, how: Optional[str]) -> str:
    if how:
        return how
    if origin.kind == OriginKind.IMPORT:
        return FieldHow.DOCUMENT
    if origin.kind == OriginKind.CABINET:
        return FieldHow.CABINET_CHANGE
    return FieldHow.MANUAL


def _journal(instance, before: dict, after: dict, origin, author, how, approved_by, approved_at) -> None:
    rows = [
        FieldOrigin(
            record_type=instance._meta.label_lower,
            record_id=str(instance.pk),
            field=name,
            value=value,
            previous_value=before.get(name),
            how=_how(origin, how),
            origin_kind=str(origin.kind),
            origin_ref=dict(origin.ref),
            author_kind=str(author.kind),
            author_ref=author.ref,
            approved_by=str(approved_by or ""),
            approved_at=approved_at,
        )
        for name, value in after.items()
        if before.get(name) != value
    ]
    if rows:
        FieldOrigin.objects.bulk_create(rows)


def create_prepared(
    instance: ProvenanceMixin, *, origin: Origin, author: Author, how=None, approved_by=None, approved_at=None
):
    """Save a prepared (unsaved) instance as a new record: stamp the beginning, journal every tracked field."""
    _check(origin, author)
    if not isinstance(instance, ProvenanceMixin) or not instance._state.adding:
        raise ProvenanceError("NEW_PROVENANCE_RECORD_REQUIRED")
    _stamp(instance, origin, author)
    with transaction.atomic():
        instance.save()
        tracked = _tracked(instance)
        after = {name: value for name, value in _current(instance, tracked).items() if value not in (None, "", [], {})}
        _journal(instance, {}, after, origin, author, how, approved_by, approved_at)
    return instance


def create(model, *, origin: Origin, author: Author, fields: dict, how=None, approved_by=None, approved_at=None):
    _check(origin, author)
    return create_prepared(
        model(**fields), origin=origin, author=author, how=how, approved_by=approved_by, approved_at=approved_at
    )


def update(
    instance: ProvenanceMixin,
    *,
    origin: Origin,
    author: Author,
    fields: dict,
    partial: bool = False,
    how=None,
    approved_by=None,
    approved_at=None,
):
    """Edit a record: set the given fields, save, append one journal row per changed field (origin of the CHANGE).

    `partial=True` saves only the given fields (like `save(update_fields=...)`), otherwise the whole row.
    """
    _check(origin, author)
    if instance._state.adding:
        raise ProvenanceError("SAVED_RECORD_REQUIRED")
    known = {f.name for f in instance._meta.concrete_fields}
    unknown = [name for name in fields if name not in known]
    if unknown:
        raise ProvenanceError(f"UNKNOWN_FIELDS:{','.join(unknown)}")
    tracked = _tracked(instance)
    with transaction.atomic():
        before = _current(instance, tracked)
        for name, value in fields.items():
            setattr(instance, name, value)
        if partial:
            save_fields = [instance._meta.get_field(name).attname for name in fields]
            if "updated_at" in known:
                save_fields.append("updated_at")
            instance.save(update_fields=save_fields)
        else:
            instance.save()
        after = {name: value for name, value in _current(instance, tracked).items() if name in fields}
        _journal(instance, before, after, origin, author, how, approved_by, approved_at)
    return instance


def save_changes(
    instance: ProvenanceMixin,
    *,
    origin: Origin,
    author: Author,
    update_fields=None,
    how=None,
    approved_by=None,
    approved_at=None,
):
    """Save an instance whose attributes were already changed in place: diff against the stored row, journal the changes.

    For code that builds the change step by step (`product.name = ...; product.save()`): replace the `save()` by this.
    """
    _check(origin, author)
    if instance._state.adding:
        raise ProvenanceError("SAVED_RECORD_REQUIRED")
    tracked = _tracked(instance)
    if update_fields is not None:
        wanted = {instance._meta.get_field(name).name for name in update_fields}
        tracked = {name: f for name, f in tracked.items() if name in wanted}
    with transaction.atomic():
        stored = type(instance)._base_manager.select_for_update().get(pk=instance.pk)
        before = _current(stored, tracked)
        if update_fields is None:
            instance.save()
        else:
            instance.save(update_fields=update_fields)
        after = _current(instance, tracked)
        changed = {name: value for name, value in after.items() if before.get(name) != value}
        _journal(instance, before, changed, origin, author, how, approved_by, approved_at)
    return instance


def set_on_many(instances, *, name: str, value, origin_of, author: Author, how=None) -> None:
    """Set one field to one value on many records: one UPDATE and one bulk journal instead of a `save()` per record.

    The caller holds the row locks (`select_for_update`) in its transaction, so the loaded value is the previous one.
    `origin_of(instance)` gives the origin of each change. No model `save()` runs — no `full_clean`, no signals: the
    caller drops the caches itself.
    """
    if not instances:
        return
    model = type(instances[0])
    attname = model._meta.get_field(name).attname
    target = _tracked(instances[0])[name]
    after = _value(target, value.pk if isinstance(value, models.Model) else value)
    changed, rows = [], []
    for instance in instances:
        origin = origin_of(instance)
        _check(origin, author)
        before = _value(target, getattr(instance, attname))
        if before == after:
            continue
        changed.append(instance)
        rows.append(
            FieldOrigin(
                record_type=instance._meta.label_lower,
                record_id=str(instance.pk),
                field=name,
                value=after,
                previous_value=before,
                how=_how(origin, how),
                origin_kind=str(origin.kind),
                origin_ref=dict(origin.ref),
                author_kind=str(author.kind),
                author_ref=author.ref,
            )
        )
    values = {name: value}
    if any(f.name == "updated_at" for f in model._meta.concrete_fields):
        values["updated_at"] = timezone.now()
    with transaction.atomic():
        model._base_manager.filter(pk__in=[instance.pk for instance in changed]).update(**values)
        FieldOrigin.objects.bulk_create(rows, batch_size=1000)
    for instance in changed:
        for field_name, field_value in values.items():
            setattr(instance, field_name, field_value)


def upsert(model, *, lookup: dict, defaults: dict, origin: Origin, author: Author, how=None, partial: bool = True):
    """`update_or_create` through the service. Returns `(instance, created)`; the beginning is kept when it exists."""
    _check(origin, author)
    with transaction.atomic():
        instance = model.objects.select_for_update().filter(**lookup).first()
        if instance is None:
            return create(model, origin=origin, author=author, fields={**lookup, **defaults}, how=how), True
        return update(instance, origin=origin, author=author, fields=defaults, how=how, partial=partial), False


def new_submission_id() -> str:
    """Identifier of one submitted upload (Cabinet) for `Origin.cabinet`."""
    return str(uuid.uuid4())


class ProvenanceSerializerMixin:
    # Put before `ModelSerializer`: create and update go through the service (screen/API edit → manual, the user).
    # Not a docstring: drf-spectacular would copy it into the OpenAPI descriptions of every serializer using the mixin.

    def _provenance(self) -> tuple[Origin, Author]:
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            raise ProvenanceError("ORIGIN_AND_AUTHOR_REQUIRED")
        return Origin.manual(), Author.employee(user)

    def create(self, validated_data):
        origin, author = self._provenance()
        return create(self.Meta.model, origin=origin, author=author, fields=dict(validated_data))

    def update(self, instance, validated_data):
        origin, author = self._provenance()
        return update(instance, origin=origin, author=author, fields=dict(validated_data))


class ProvenanceAdminMixin:
    """Put before `ModelAdmin`: adding and changing a record (and provenance inline rows) go through the service."""

    def _provenance(self, request) -> tuple[Origin, Author]:
        return Origin.manual(via="admin"), Author.employee(request.user)

    def save_model(self, request, obj, form, change):
        origin, author = self._provenance(request)
        if not isinstance(obj, ProvenanceMixin):
            return super().save_model(request, obj, form, change)
        if change:
            save_changes(obj, origin=origin, author=author)
        else:
            create_prepared(obj, origin=origin, author=author)

    def save_formset(self, request, form, formset, change):
        if not issubclass(formset.model, ProvenanceMixin):
            return super().save_formset(request, form, formset, change)
        origin, author = self._provenance(request)
        for instance in formset.save(commit=False):
            if instance._state.adding:
                create_prepared(instance, origin=origin, author=author)
            else:
                save_changes(instance, origin=origin, author=author)
        for obj in formset.deleted_objects:
            obj.delete()
        formset.save_m2m()


class ProvenanceResourceMixin:
    """Put before `ModelResource` (admin import/export): rows are saved through the service."""

    _provenance_user = None

    def before_import(self, dataset, **kwargs):
        self._provenance_user = kwargs.get("user")
        return super().before_import(dataset, **kwargs)

    def do_instance_save(self, instance, is_create):
        user = self._provenance_user
        author = Author.employee(user) if getattr(user, "pk", None) else Author.system("admin_import")
        origin = Origin.manual(via="admin_import")
        if is_create:
            create_prepared(instance, origin=origin, author=author)
        else:
            save_changes(instance, origin=origin, author=author)
