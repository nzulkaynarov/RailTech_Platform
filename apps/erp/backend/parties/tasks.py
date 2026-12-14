"""Задачи Celery приложения `parties`."""

from celery import shared_task


@shared_task(name="parties.issue_person_snapshots", time_limit=1800, soft_time_limit=1700)
def issue_person_snapshots() -> dict:
    """Beat раз в 10 минут: снимки существующих людей выдаются один раз (PTY-16, срез 2), потом задача ничего не делает."""
    from parties.snapshot_issue import issue_once

    return issue_once()
