"""Журнал проекта: шаги одобрения КП видят читатели КП, автор КП и тот, кто одобряет; остальные читатели проекта — без них."""

from __future__ import annotations

from crm.models import ActivityLog
from crm.tests.projects_world import api, pw  # noqa: F401

STEPS = ("quote.sent_to_director", "quote.director_approved", "quote.director_returned", "quote.approval_step_approved")


def _journal(user, pw) -> list[str]:  # noqa: F811
    card = api(user).get(f"/api/v1/crm/projects/{pw.deal.pk}/").json()
    return [row["code"] for row in card["journal"]]


def _write_steps(pw):  # noqa: F811
    for code in (*STEPS, "quote.accepted"):
        ActivityLog.objects.create(
            action=code,
            user=pw.manager,
            level="INFO",
            entity_type="quote",
            entity_id=pw.quote.pk,
            deal_id=pw.deal.pk,
            event_code=code,
            event_params={"number": "К-1"},
        )


def test_reader_without_quote_right_sees_no_approval_steps(pw, grant):  # noqa: F811
    _write_steps(pw)
    codes = _journal(pw.accountant, pw)
    assert not set(STEPS) & set(codes)
    assert "quote.accepted" in codes  # остальной журнал проекта на месте


def test_quote_readers_and_approver_see_approval_steps(pw, grant):  # noqa: F811
    grant(pw.director, "quote.review", "contract.manage")
    _write_steps(pw)
    for user in (pw.manager, pw.director, pw.admin):
        assert set(STEPS) <= set(_journal(user, pw))


def test_quote_author_sees_approval_steps_of_own_quote(pw, grant):  # noqa: F811
    author = pw.accountant
    pw.quote.prepared_by = author
    pw.quote.save(update_fields=["prepared_by"])
    _write_steps(pw)
    assert set(STEPS) <= set(_journal(author, pw))
