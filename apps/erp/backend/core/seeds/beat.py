"""Periodic beat tasks seed (django_celery_beat)."""


def seed_beat_tasks(apps=None, schema_editor=None):
    if apps is None:
        from django.apps import apps as django_apps

        apps = django_apps

    try:
        CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")
        PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    except LookupError:
        return

    # 1. CBU FX refresh: hourly 09:30–20:30; after the day's first successful load the runs do nothing
    #    (master_data/tasks.py). Existing databases are moved by the `beat_schedule` entry in core/celery.py (same name).
    fx_sched, _ = CrontabSchedule.objects.get_or_create(
        minute="30", hour="9-20", day_of_week="*", day_of_month="*", month_of_year="*"
    )
    PeriodicTask.objects.get_or_create(
        name="Refresh CBU exchange rates",
        defaults={
            "crontab": fx_sched,
            "task": "master_data.tasks.refresh_exchange_rates",
            "enabled": True,
            "description": "Курсы валют ЦБ РУз (cbu.uz): каждый час с 09:30 до 20:30, пока день не загружен.",
        },
    )

    # 2. TN VED classifier crawl: daily 03:00. Сайт notarif.customs.uz держит суточный лимит запросов (~500), полный
    #    обход — около 6 тыс.: каждый запуск делает свой кусок и сохраняет место (master_data/tnved_crawl.py).
    #    Существующие базы переводит на сутки запись `beat_schedule` в core/celery.py (то же имя задачи).
    tnved_sched, _ = CrontabSchedule.objects.get_or_create(
        minute="0", hour="3", day_of_week="*", day_of_month="*", month_of_year="*"
    )
    PeriodicTask.objects.get_or_create(
        name="Sync TN VED classifier",
        defaults={
            "crontab": tnved_sched,
            "task": "master_data.tasks.refresh_tnved_codes",
            "enabled": True,
            "description": "Ежедневный кусок обхода справочника ТН ВЭД на notarif.customs.uz (ГТК РУз): суточный лимит "
            "сайта, цикл ~2 недели, следующий — не раньше чем через 7 дней.",
        },
    )

    # 3. Quote expiry check: 05:00 UTC daily
    quote_expiry_sched, _ = CrontabSchedule.objects.get_or_create(
        minute="0",
        hour="5",
        day_of_week="*",
        day_of_month="*",
        month_of_year="*",
        defaults={"timezone": "UTC"},
    )
    PeriodicTask.objects.update_or_create(
        name="crm.expire_stale_quotes (daily)",
        defaults={
            "crontab": quote_expiry_sched,
            "task": "crm.expire_stale_quotes",
            "enabled": True,
            "description": "Move SENT quotes past valid_until to EXPIRED and notify managers",
        },
    )

    # 4. Overdue delivery check: 04:00 UTC daily
    delivery_sched, _ = CrontabSchedule.objects.get_or_create(
        minute="0",
        hour="4",
        day_of_week="*",
        day_of_month="*",
        month_of_year="*",
        defaults={"timezone": "UTC"},
    )
    PeriodicTask.objects.update_or_create(
        name="crm.check_overdue_deliveries (daily)",
        defaults={
            "crontab": delivery_sched,
            "task": "crm.check_overdue_deliveries",
            "enabled": True,
            "description": "Warn managers about fulfillments past expected_delivery_date",
        },
    )

    # 5. Напоминания клиентам о просроченных счетах: 10:00 по Ташкенту (NOTIFY-2, DECISIONS 2026-11-04). Сама отправка — под
    # настройкой компании-продавца «Напоминать клиентам о просроченных счетах» (по умолчанию выключено).
    seed_payment_reminders_task(apps)
    seed_bank_codes_task(apps)
    seed_contract_terms_task(apps)


#: Имя задачи Beat ежемесячной загрузки кодов банков (Х-12) — его же создаёт миграция `core/0012` в существующих базах.
BANK_CODES_TASK = "Refresh bank codes from CBU file (monthly)"


def seed_bank_codes_task(apps) -> None:
    try:
        CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")
        PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    except LookupError:
        return
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute="30", hour="3", day_of_week="*", day_of_month="1", month_of_year="*"
    )
    PeriodicTask.objects.get_or_create(
        name=BANK_CODES_TASK,
        defaults={
            "crontab": schedule,
            "task": "master_data.tasks.refresh_bank_codes",
            "enabled": True,
            "description": "Раз в месяц: новые коды банков (МФО) и названия из файла ЦБ РУз; ничего не удаляется.",
        },
    )


#: Имя задачи Beat напоминаний о просрочке — его же создаёт миграция `parties/0012` в существующих базах.
PAYMENT_REMINDERS_TASK = "crm.send_payment_reminders (daily 10:00 Tashkent)"


def seed_payment_reminders_task(apps) -> None:
    try:
        CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")
        PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    except LookupError:
        return
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute="0",
        hour="10",
        day_of_week="*",
        day_of_month="*",
        month_of_year="*",
        timezone="Asia/Tashkent",
    )
    PeriodicTask.objects.update_or_create(
        name=PAYMENT_REMINDERS_TASK,
        defaults={
            "crontab": schedule,
            "task": "crm.send_payment_reminders",
            "enabled": True,
            "description": "Одно напоминание по каждому просроченному счёту контактам клиента (если включено в настройках компании)",
        },
    )


#: Имя задачи Beat срока договоров (ДС-1) — его же создаёт миграция `parties/0037` в существующих базах.
CONTRACT_TERMS_TASK = "crm.run_contract_terms (daily 06:00 Tashkent)"


def seed_contract_terms_task(apps) -> None:
    try:
        CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")
        PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    except LookupError:
        return
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute="0",
        hour="6",
        day_of_week="*",
        day_of_month="*",
        month_of_year="*",
        timezone="Asia/Tashkent",
    )
    PeriodicTask.objects.update_or_create(
        name=CONTRACT_TERMS_TASK,
        defaults={
            "crontab": schedule,
            "task": "crm.run_contract_terms",
            "enabled": True,
            "description": "Срок договоров: продление, напоминания до последнего дня отказа, иностранные — за 45 дней",
        },
    )
