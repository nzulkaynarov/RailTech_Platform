import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class ImportTask(models.Model):
    """
    Persistent tracking of Celery import tasks.
    Replaces volatile cache-based ownership for IDOR protection.
    """

    TASK_TYPE_CHOICES = [
        ("DEAL_IMPORT", _("Импорт Excel в сделку")),
        ("CATALOG_IMPORT", _("Импорт каталога")),
    ]

    celery_task_id = models.CharField(
        max_length=255,
        unique=True,
        db_index=True,
        verbose_name=_("ID задачи Celery"),
        help_text=_("Уникальный идентификатор асинхронной задачи"),
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="import_tasks",
        null=True,
        blank=True,
        verbose_name=_("Инициатор"),
        help_text=_("Пользователь, запустивший импорт; у загрузки из кабинета партнёра пуст — там контакт"),
    )
    # PART-2: загрузку прайса из кабинета запускает контакт компании-партнёра, а не пользователь ERP. Ровно одно из двух.
    contact = models.ForeignKey(
        "parties.Contact",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="import_tasks",
        verbose_name=_("Контакт кабинета"),
        help_text=_("Контакт компании-партнёра, загрузивший прайс из кабинета"),
    )
    deal = models.ForeignKey(
        "sales.Deal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="import_tasks",
        verbose_name=_("Сделка"),
        help_text=_("Сделка, в которую импортируются данные"),
    )
    task_type = models.CharField(
        max_length=20,
        choices=TASK_TYPE_CHOICES,
        verbose_name=_("Тип задачи"),
        help_text=_("Вид импорта: Excel в сделку или каталог"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата создания"),
    )

    class Meta:
        verbose_name = _("Задача импорта")
        verbose_name_plural = _("Задачи импорта")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(owner__isnull=False) & models.Q(contact__isnull=True))
                | (models.Q(owner__isnull=True) & models.Q(contact__isnull=False)),
                name="importtask_exactly_one_author",
            )
        ]

    def __str__(self):
        return f"{self.task_type}: {self.celery_task_id}"


class AIJob(models.Model):
    """Ownership record for off-thread AI jobs (ARCH-01).

    The interactive AI endpoints enqueue their LLM call to Celery and return a task_id;
    this row mirrors ImportTask — a persistent IDOR guard so the status endpoint can
    verify the polling user actually owns the task (never a volatile cache).
    """

    celery_task_id = models.CharField(
        max_length=255,
        unique=True,
        db_index=True,
        verbose_name=_("ID задачи Celery"),
        help_text=_("Уникальный идентификатор асинхронной AI-задачи"),
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ai_jobs",
        verbose_name=_("Инициатор"),
        help_text=_("Пользователь, запустивший AI-задачу"),
    )
    feature = models.CharField(
        max_length=32,
        verbose_name=_("AI-функция"),
        help_text=_("Код AI-функции (match, preflight, extract, compose, enrich, quote_diff, draft_quote)"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата создания"),
    )
    applied_rows = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Записано строк"),
        help_text=_(
            "FIX-67b: сколько строк КП записал этот job. Не NULL — результат уже применён, повторный запуск "
            "той же задачи (ретрай, повторная доставка) строки не дублирует."
        ),
    )

    class Meta:
        verbose_name = _("AI-задача")
        verbose_name_plural = _("AI-задачи")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.feature}: {self.celery_task_id}"


class AICall(models.Model):
    """Журнал вызовов шлюза LiteLLM — одна строка на вызов модели (M1-ERP-06).

    Источник дневного бюджета ERP (`AI_DAILY_BUDGET_USD`: сумма `cost_usd` за календарный день
    `TIME_ZONE`), версии промпта у ответа и статуса ИИ для консоли администратора (§3.13).
    Стоимость — из заголовка шлюза `x-litellm-response-cost`. Текст промптов и ответов здесь
    НЕ хранится (он — в трейсе Langfuse), только метаданные вызова.
    """

    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name=_("Время вызова"))
    session_id = models.CharField(
        max_length=64,
        db_index=True,
        verbose_name=_("Задача"),
        help_text=_("ID ИИ-задачи (Celery) или импорта; совпадает с session_id трейса Langfuse"),
    )
    user_id = models.BigIntegerField(null=True, blank=True, verbose_name=_("Сотрудник"))
    feature = models.CharField(max_length=32, verbose_name=_("Функция"), help_text=_("Тег feature= вызова"))
    model_alias = models.CharField(max_length=32, verbose_name=_("Алиас модели"))
    prompt_name = models.CharField(max_length=64, verbose_name=_("Промпт"))
    prompt_version = models.CharField(max_length=16, verbose_name=_("Версия промпта (хэш)"))
    status = models.CharField(
        max_length=16,
        verbose_name=_("Исход"),
        help_text=_("ok / refusal / truncated / invalid_json / error / budget"),
    )
    error_code = models.CharField(max_length=40, blank=True, default="", verbose_name=_("Код ошибки"))
    input_tokens = models.PositiveIntegerField(default=0, verbose_name=_("Токены на входе"))
    output_tokens = models.PositiveIntegerField(default=0, verbose_name=_("Токены на выходе"))
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0, verbose_name=_("Стоимость, USD"))
    latency_ms = models.PositiveIntegerField(default=0, verbose_name=_("Длительность, мс"))

    class Meta:
        verbose_name = _("Вызов модели")
        verbose_name_plural = _("Вызовы моделей")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.feature}/{self.model_alias}: {self.status}"


class ImportDraft(models.Model):
    """Черновик разбора импорта из реестра EDS (ADR-0034 §1, §4 п. 2; ИМП-1б).

    Заводится приёмником `eds.import.registered` один раз на `import_id` (уникален: повтор события второго черновика не
    даёт). `number` — только для показа и трассировки, ключ связи — `import_id` (перенумерация его не меняет). Строки и
    предложения принадлежат ERP (`ImportDraftRow`); EDS получает лишь итог — `erp.import.parsed`.
    """

    STATE_PARSING = "parsing"
    STATE_REVIEW = "awaiting_review"
    STATE_UNREADABLE = "unreadable"
    STATE_APPLIED = "applied"
    STATE_CANCELLED = "cancelled"
    STATE_CHOICES = [
        (STATE_PARSING, _("Разбирается")),
        (STATE_REVIEW, _("Ждёт проверки")),
        (STATE_UNREADABLE, _("Не прочитан")),
        (STATE_APPLIED, _("Завершён")),
        (STATE_CANCELLED, _("Отменён")),
    ]

    import_id = models.UUIDField(unique=True, verbose_name=_("Идентификатор импорта"))
    number = models.CharField(max_length=64, verbose_name=_("Номер импорта (для показа)"))
    state = models.CharField(max_length=16, choices=STATE_CHOICES, default=STATE_PARSING, db_index=True)
    type_hint = models.CharField(max_length=64, null=True, blank=True, verbose_name=_("Подсказка типа"))
    proposed_type_code = models.CharField(max_length=64, null=True, blank=True, verbose_name=_("Предложенный тип"))
    file_name = models.CharField(max_length=255, verbose_name=_("Имя файла"))
    file_sha256 = models.CharField(max_length=64, verbose_name=_("sha256 файла"))
    source_kind = models.CharField(max_length=16, verbose_name=_("Источник"))
    author_kind = models.CharField(max_length=16, verbose_name=_("Вид автора"))
    author_ref = models.BigIntegerField(verbose_name=_("Автор (идентификатор, без имени)"))
    rows_count = models.PositiveIntegerField(default=0)
    proposals_count = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=64, blank=True, default="", verbose_name=_("Причина"))
    type_code = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        verbose_name=_("Подтверждённый тип"),
        help_text=_("Тип, который выбрал человек; до выбора — предложенный или подсказка точки входа"),
    )
    header = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Шапка документа"),
        help_text=_("Поставщик и срок цен, которые человек указал в окне проверки"),
    )
    recognized_header = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Прочитанная шапка"),
        help_text=_(
            "Шапка письма или заявки, как её прочитал разбор: кандидаты контрагента с причиной, лицо, номера, даты"
        ),
    )
    recognized_rows = models.JSONField(
        default=list,
        blank=True,
        verbose_name=_("Прочитанные строки"),
        help_text=_(
            "Итог чтения файла как есть, до правок окна проверки: из него другой импорт того же файла и типа берёт строки "
            "без второго платного вызова; правки, принятия, добавленные и удалённые строки сюда не попадают"
        ),
    )
    result = models.JSONField(default=dict, blank=True, verbose_name=_("Итог применения"))
    applied_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Применён"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Черновик разбора импорта")
        verbose_name_plural = _("Черновики разбора импортов")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.number} ({self.state})"


class ImportDraftRow(models.Model):
    """Строка черновика: постоянный `id` — ключ повтора применения (ИМП-1в), порядок `position` — только для показа
    (строки в окне проверки добавляют и удаляют). `data` — значения как прочитал код или предложила модель."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(ImportDraft, on_delete=models.CASCADE, related_name="rows")
    position = models.PositiveIntegerField()
    data = models.JSONField(default=dict)

    class Meta:
        ordering = ["draft_id", "position"]
        constraints = [models.UniqueConstraint(fields=["draft", "position"], name="importdraftrow_unique_position")]


class AIPolicyProjection(models.Model):
    """Проекция политики защиты данных для ИИ (ADR-0034 §8): владелец — CRM (`ai.pii_policy`), сюда приходит событием
    `crm.ai_policy.changed`; одна строка (`id=1`). Нет строки — «Строгая». Снимок со старым `changed_at` не применяется.
    """

    SINGLETON_ID = 1

    id = models.PositiveSmallIntegerField(primary_key=True, default=SINGLETON_ID)
    pii_policy = models.CharField(max_length=16)
    changed_at = models.DateTimeField()
