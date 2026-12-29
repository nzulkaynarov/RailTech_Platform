import logging

from celery import shared_task
from django.utils import timezone

from .cbu_banks import BankFileError

logger = logging.getLogger(__name__)


@shared_task(
    time_limit=600,
    soft_time_limit=540,
    max_retries=3,
    autoretry_for=(Exception,),
    retry_backoff=True,
)
def refresh_exchange_rates(force: bool = False):
    """Celery-beat job, hourly during the day: pull CBU FX rates into ExchangeRate until today's load succeeds.

    `force` — the «Обновить» button: ask the site even if today has already loaded.
    """
    from finance.services.fx import fetch_cbu_rates

    from core.external_status import ExternalSwitchedOff, external_call, last_marks

    last_ok = last_marks("cbu_rates")[0]
    if not force and last_ok is not None and timezone.localdate(last_ok) == timezone.localdate():
        return 0
    try:
        # M3-ERP-06: исход — в состояние сервиса «курсы ЦБ» (`/health` integration); выключатель из CRM пропускает прогон.
        with external_call("cbu_rates"):
            count = fetch_cbu_rates()
    except ExternalSwitchedOff:
        logger.info("FX: refresh skipped — service switched off from CRM")
        return 0
    logger.info("FX: upserted %s exchange rates from CBU", count)
    return count


# Сайт notarif.customs.uz держит суточный лимит запросов: задача раз в сутки обходит классификатор по
# частям (`tnved_crawl`, бюджет запросов за запуск, место хранится между запусками). Один запуск —
# несколько минут (запросы с паузой); повторов Celery нет — они жгли бы тот же суточный бюджет, завтра обход
# продолжится сам. Очередь `imports` — рядом с bulk-импортами.
@shared_task(
    time_limit=1800,
    soft_time_limit=1700,
)
def refresh_tnved_codes():
    """Daily Celery-beat job: очередной кусок обхода классификатора ТН ВЭД на notarif.customs.uz."""
    from core.external_status import ExternalSwitchedOff, external_call

    from .tnved_crawl import run_crawl

    try:
        # M3-ERP-06: исход — в состояние сервиса «ТН ВЭД / тариф»; выключатель из CRM пропускает прогон.
        with external_call("customs_tariff"):
            summary = run_crawl()
    except ExternalSwitchedOff:
        logger.info("ТН ВЭД: синхронизация пропущена — сервис выключен из CRM")
        return {"skipped": "switched_off"}
    logger.info("ТН ВЭД: %s", summary)
    return summary


@shared_task(
    time_limit=600,
    soft_time_limit=540,
    max_retries=3,
    autoretry_for=(Exception,),
    dont_autoretry_for=(BankFileError,),
    retry_backoff=True,
)
def refresh_bank_codes():
    """Monthly Celery-beat job (Х-12): новые коды банков и названия из файла ЦБ; ничего не удаляется."""
    from core.external_status import ExternalSwitchedOff, external_call

    from .cbu_banks import refresh_banks

    try:
        # Исход — в состояние сервиса «справочник банков ЦБ» (`/health` integration); выключатель из CRM пропускает прогон.
        with external_call("cbu_banks"):
            summary = refresh_banks()
    except ExternalSwitchedOff:
        logger.info("CBU banks: refresh skipped — service switched off from CRM")
        return {"skipped": "switched_off"}
    return {"added": summary.added, "updated": summary.updated, "missing": summary.missing, "total": summary.total}
