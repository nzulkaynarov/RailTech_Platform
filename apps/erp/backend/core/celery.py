import os

from celery import Celery
from celery.schedules import crontab
from celery.signals import after_setup_logger, after_setup_task_logger

# Set the default Django settings module for the 'celery' program.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")

app = Celery("core")

# Using a string here means the worker doesn't have to serialize
# the configuration object to child processes.
# - namespace='CELERY' means all celery-related configuration keys
#   should have a `CELERY_` prefix.
app.config_from_object("django.conf:settings", namespace="CELERY")

# Load task modules from all registered Django apps.
app.autodiscover_tasks()

# ARCH-01: also register the off-thread AI job runner (sourcing/tasks_ai.py) —
# autodiscover_tasks() only imports `<app>.tasks` by default, so without this the
# worker would reject "sourcing.run_ai_job" as an unregistered task.
app.autodiscover_tasks(related_name="tasks_ai")


def _get_bus():
    from integration.bus import get_bus

    return get_bus()


# B3 (ADR-0014): задачи шины rt_bus и их расписание Beat — раскладка outbox и доставка (pump, 5 с), подбор зависших
# записей inbox (60 с), метрики в журнал (5 мин), уборка (раз в сутки). Задачи регистрируются при импорте приложения
# (core/__init__), поэтому `.delay()` работает и в веб-процессе; шину они берут лениво (`integration.bus.get_bus`).
# Повторы доставки идут по `next_attempt_at` в таблицах rt_bus, а не ретраями Celery.
from rt_bus.contrib.celery import install as _install_bus_tasks  # noqa: E402

bus_tasks = _install_bus_tasks(app, _get_bus)


# FIX-66b: воркер и Beat при старте заменяют обработчики корневого логгера своими (`worker_hijack_root_logger`), и
# фильтры из Django `LOGGING` на них не действуют. Маска секретов вешается на обработчики, которые создал Celery.
def _mask_celery_handlers(logger=None, **_kwargs):
    from core.log_mask import SecretMaskFilter

    if logger is None:
        return
    for handler in logger.handlers:
        if not any(isinstance(f, SecretMaskFilter) for f in handler.filters):
            handler.addFilter(SecretMaskFilter())


after_setup_logger.connect(_mask_celery_handlers, weak=False)
after_setup_task_logger.connect(_mask_celery_handlers, weak=False)


# NOTIFY-2 (ADR-0023 п. 2): письма уведомлений кабинета, чей срок наступил (отложенные и недошедшие), — раз в минуту.
app.conf.beat_schedule = {
    **(app.conf.beat_schedule or {}),
    "portal.send_due_notice_emails": {"task": "portal.send_due_notice_emails", "schedule": 60.0},
    # OUT-D: запросы боту, которые шина не доставила после всех повторов, — отправителю «не доставлено».
    "portal.report_undelivered_links": {"task": "portal.report_undelivered_links", "schedule": 300.0},
    # PTY-16 (срез 2): разовая выдача снимков людей; есть отметка «выдано» — задача ничего не делает (`parties/snapshot_issue.py`).
    "parties.issue_person_snapshots": {"task": "parties.issue_person_snapshots", "schedule": 600.0},
    # HS-SYNC-2: обход классификатора ТН ВЭД по частям раз в сутки в 03:00 (суточный лимит сайта ~500 запросов, полный
    # обход ~6 тыс.). Имя — то же, что у записи сида (core/seeds/beat.py): DatabaseScheduler при старте обновляет
    # существующую еженедельную запись на суточную, миграции не нужно.
    # FX-RETRY-1: the CBU load runs hourly during the day until it succeeds; the same entry name as the seed, so the
    # DatabaseScheduler moves the existing 09:30 row at startup.
    "Refresh CBU exchange rates": {
        "task": "master_data.tasks.refresh_exchange_rates",
        "schedule": crontab(minute=30, hour="9-20"),
    },
    "Sync TN VED classifier": {
        "task": "master_data.tasks.refresh_tnved_codes",
        "schedule": crontab(minute=0, hour=3),
    },
}
