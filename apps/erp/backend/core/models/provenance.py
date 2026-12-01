"""Common provenance part of business records (ADR-0034 §5): where a record began and who began it.

`ProvenanceMixin` is the abstract part; the only way to create or edit a record that carries it is `core.provenance`.
`FieldOrigin` is the append-only per-field journal (also the change journal of cards and prices).
"""

import pgtrigger
from django.db import models
from django.utils.translation import gettext_lazy as _


class OriginKind(models.TextChoices):
    """Closed list of origin kinds (ADR-0034 §5); the kind defines the shape of `origin_ref`."""

    IMPORT = "import", _("Импорт")
    LETTER = "letter", _("Письмо")
    CHANNEL = "channel", _("Обращение")
    CABINET = "cabinet", _("Кабинет")
    RECORD = "record", _("Другая запись")
    MANUAL = "manual", _("Введено на экране")
    BUS_EVENT = "bus_event", _("Событие шины")
    BEFORE_PROVENANCE = "before_provenance", _("Заведено до учёта происхождения")


class AuthorKind(models.TextChoices):
    """One of four authors; empty only for `before_provenance` records without a stored «created by»."""

    EMPLOYEE = "employee", _("Сотрудник Платформы")
    CABINET_USER = "cabinet_user", _("Пользователь Кабинета")
    EXTERNAL_SENDER = "external_sender", _("Внешний отправитель")
    SYSTEM_RULE = "system_rule", _("Правило системы")


class FieldHow(models.TextChoices):
    DOCUMENT = "document", _("Из документа")
    SUGGESTED_ACCEPTED = "suggested_accepted", _("Предложено и принято")
    MANUAL = "manual", _("Введено вручную")
    CABINET_CHANGE = "cabinet_change", _("Изменено в Кабинете")


def origin_check(prefix: str = "", *, allow_before: bool = True) -> models.Q:
    kinds = [kind for kind in OriginKind.values if allow_before or kind != OriginKind.BEFORE_PROVENANCE]
    return models.Q(**{f"{prefix}origin_kind__in": kinds})


class ProvenanceMixin(models.Model):
    """Beginning of a business record. Created time is the model's own `created_at` (all covered models have it).

    No defaults on purpose: a raw insert or `Model()` without the beginning fails at the database (NOT NULL / CHECK).
    """

    origin_kind = models.CharField(max_length=24, choices=OriginKind.choices, verbose_name=_("Начало записи"))
    origin_ref = models.JSONField(default=dict, blank=True, verbose_name=_("Ссылка на начало"))
    author_kind = models.CharField(max_length=16, choices=AuthorKind.choices, blank=True, verbose_name=_("Вид автора"))
    author_ref = models.CharField(max_length=255, blank=True, verbose_name=_("Автор"))

    #: Fields that are not part of the per-field journal (derived or counters).
    provenance_untracked: tuple = ()

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=models.Q(origin_kind__in=OriginKind.values),
                name="%(app_label)s_%(class)s_origin_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(origin_kind="before_provenance") | ~models.Q(author_kind=""),
                name="%(app_label)s_%(class)s_author_set",
            ),
            models.CheckConstraint(
                condition=models.Q(author_kind__in=["", *AuthorKind.values]),
                name="%(app_label)s_%(class)s_author_kind_valid",
            ),
        ]

    def _require_provenance(self) -> None:
        """Guard for code paths that bypass `core.provenance` (the DB constraint is the last line)."""
        from core import provenance

        if self._state.adding and not self.origin_kind:
            provenance.apply_test_default(self)
        if self._state.adding and not self.origin_kind:
            raise provenance.ProvenanceRequired(f"{type(self).__name__} must be created via core.provenance.create")

    def save(self, *args, **kwargs):
        self._require_provenance()
        super().save(*args, **kwargs)


class FieldOrigin(models.Model):
    """Append-only journal: one row per changed field value of a record, with how and from where it was obtained."""

    record_type = models.CharField(max_length=64, verbose_name=_("Тип записи"))  # "<app_label>.<model_name>"
    record_id = models.CharField(max_length=40, verbose_name=_("Запись"))
    field = models.CharField(max_length=64, verbose_name=_("Поле"))
    value = models.JSONField(null=True, blank=True, verbose_name=_("Стало"))
    previous_value = models.JSONField(null=True, blank=True, verbose_name=_("Было"))
    how = models.CharField(max_length=24, choices=FieldHow.choices, verbose_name=_("Как получено"))
    origin_kind = models.CharField(max_length=24, choices=OriginKind.choices)
    origin_ref = models.JSONField(default=dict, blank=True)
    author_kind = models.CharField(max_length=16, choices=AuthorKind.choices)
    author_ref = models.CharField(max_length=255, blank=True)
    approved_by = models.CharField(max_length=255, blank=True, verbose_name=_("Кто утвердил"))
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Происхождение значения поля")
        verbose_name_plural = _("Происхождение значений полей")
        ordering = ["id"]
        triggers = [pgtrigger.Protect(name="fieldorigin_append_only", operation=pgtrigger.Update | pgtrigger.Delete)]
        indexes = [models.Index(fields=["record_type", "record_id", "field", "id"], name="core_fieldorigin_record")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(origin_kind__in=[k for k in OriginKind.values if k != "before_provenance"]),
                name="core_fieldorigin_kind_valid",
            ),
            models.CheckConstraint(condition=~models.Q(author_kind=""), name="core_fieldorigin_author_set"),
        ]

    def __str__(self):
        return f"{self.record_type}#{self.record_id}.{self.field}"
