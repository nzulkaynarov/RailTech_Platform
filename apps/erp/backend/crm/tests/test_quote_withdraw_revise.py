"""«Отозвать и исправить» (QUOTE-WITHDRAW-REVISE): мы сами отзываем отправленное КП — версия «Отозвано нами» в истории,
ссылки клиента не открываются, резервы сняты, заявка в расчёте, черновик версии +1 с тем же номером."""

from __future__ import annotations

import pytest
from django.utils import timezone
from integration.tests import bus_support
from inventory.models import Reservation, ReservationStatus
from portal.models import DocumentLink
from portal.services import doc_links

from crm.models import ActivityLog, Deal, Quote
from crm.services import calculation as calc
from crm.services.quotes._shared import _set_quote_status
from crm.tests.test_calc import _api, _url, world  # noqa: F401 — фикстура world
from crm.tests.test_quote_lifecycle_d26g import _decide, _ready

pytestmark = pytest.mark.django_db

REASON = "Ошибка в цене второй позиции"


def _sent(world, *, link=True):  # noqa: F811
    goods_id, _service_id = _ready(world)
    quote = Quote.objects.get(deal=world["deal"])
    assert _decide(quote, "approve", quote.version) == "applied"
    _set_quote_status(quote, "SENT")
    Deal.objects.filter(pk=world["deal"].pk).update(stage=type(world["deal"].stage).objects.get(code="QUOTE_SENT"))
    raw = doc_links.mint_document_link("quote", quote, "client@example.test", "Клиент")[1] if link else None
    return quote, goods_id, raw


def _withdraw(world, user="supply", reason=REASON, **extra):  # noqa: F811
    if "quote_id" not in extra:  # карточка всегда несёт id КП, которое видел сотрудник
        extra["quote_id"] = (
            Quote.objects.filter(deal=world["deal"]).order_by("-version").values_list("pk", flat=True)[0]
        )
    return _api(world[user]).post(_url(world, "withdraw/"), {"reason": reason, **extra}, format="json")


def test_withdraw_with_live_link_opens_version_2_and_keeps_history(world):  # noqa: F811
    quote, goods_id, raw = _sent(world)
    reservation = Reservation.objects.create(
        product=world["rail"], deal=world["deal"], quote_item_id=goods_id, quantity=1
    )
    bus_support_before = len(bus_support.published("quote.rejected"))
    response = _withdraw(world)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["quote"]["version"] == 2 and body["quote"]["state"] == "in_progress"
    assert body["quote"]["number"] == quote.number and body["deal"]["stage_code"] == "CALCULATING"
    assert body["ready"]["blocker"] == "visas_missing", "визы собираются заново"

    quote.refresh_from_db()
    assert quote.status.code == "WITHDRAWN", "версия в истории «Отозвано нами», не «Отклонено»"
    assert quote.client_reject_reason == "", "это не отказ клиента"
    assert Quote.objects.get(deal=world["deal"], version=2).status.code == "DRAFT"
    link = DocumentLink.objects.get(quote=quote)
    assert link.revoked_at is not None and quote.public_token_revoked is True
    reservation.refresh_from_db()
    assert reservation.status == ReservationStatus.RELEASED
    entry = ActivityLog.objects.get(entity_type="quote", entity_id=quote.pk, event_code="quote.withdrawn")
    assert entry.user_id == world["supply"].pk
    assert entry.event_params["reason"] == REASON and entry.event_params["version"] == 1
    assert len(bus_support.published("quote.rejected")) == bus_support_before, "клиенту «вы отклонили» не уходит"
    assert raw  # ссылка была выпущена


def test_withdraw_when_the_link_is_already_revoked(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    from crm.services import QuoteLifecycleService

    QuoteLifecycleService.revoke_public_link(quote.pk, world["supply"])
    response = _withdraw(world)
    assert response.status_code == 200, response.json()
    quote.refresh_from_db()
    assert quote.status.code == "WITHDRAWN"
    assert response.json()["quote"]["version"] == 2


def test_withdrawal_is_shown_on_the_quote_card_with_reason_author_and_time(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    card = _api(world["supply"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert card["can_withdraw"] is True and card["withdrawn"] is None and card["status_code"] == "SENT"
    assert _withdraw(world).status_code == 200
    card = _api(world["supply"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert card["status_code"] == "WITHDRAWN" and card["can_withdraw"] is False
    assert (
        card["withdrawn"]["reason"] == REASON and card["withdrawn"]["by_name"] == "Supply" and card["withdrawn"]["at"]
    )


@pytest.mark.parametrize("status_code", ["APPROVED", "REJECTED", "CLOSED"])
def test_withdraw_is_refused_when_the_client_already_decided_or_the_quote_is_closed(world, status_code):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    _set_quote_status(quote, status_code)
    response = _withdraw(world)
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_NOT_AWAITING_CLIENT"
    quote.refresh_from_db()
    assert quote.status.code == status_code and Quote.objects.filter(deal=world["deal"]).count() == 1


def test_withdraw_is_refused_without_quote_build(world):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    response = _withdraw(world, user="accountant")
    assert response.status_code == 403
    quote.refresh_from_db()
    assert quote.status.code == "SENT"
    card = _api(world["accountant"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert card.get("can_withdraw") in (False, None)


def test_reason_is_required(world):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    assert _withdraw(world, reason="   ").status_code == 400
    assert _api(world["supply"]).post(_url(world, "withdraw/"), {}, format="json").status_code == 400
    quote.refresh_from_db()
    assert quote.status.code == "SENT"


def test_repeat_call_is_refused_in_words_and_makes_no_second_copy(world):  # noqa: F811
    _sent(world, link=False)
    assert _withdraw(world).status_code == 200
    again = _withdraw(world)
    assert again.status_code == 409 and again.json()["detail"] == "QUOTE_NOT_AWAITING_CLIENT"
    assert Quote.objects.filter(deal=world["deal"]).count() == 2


def test_a_stale_quote_id_is_refused(world):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    response = _withdraw(world, quote_id=quote.pk + 999)
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_NOT_AWAITING_CLIENT"


def test_failure_in_the_middle_rolls_everything_back(world, monkeypatch):  # noqa: F811
    quote, goods_id, _raw = _sent(world)
    reservation = Reservation.objects.create(
        product=world["rail"], deal=world["deal"], quote_item_id=goods_id, quantity=1
    )

    def boom(*args, **kwargs):
        raise RuntimeError("сбой при копировании")

    monkeypatch.setattr("crm.services.quotes.duplicate.duplicate_quote", boom)
    with pytest.raises(RuntimeError):
        calc.withdraw_and_revise(world["deal"].pk, world["supply"], REASON, quote.pk)
    quote.refresh_from_db()
    assert quote.status.code == "SENT" and quote.public_token_revoked is False
    assert DocumentLink.objects.get(quote=quote).revoked_at is None
    reservation.refresh_from_db()
    assert reservation.status != ReservationStatus.RELEASED
    assert Deal.objects.get(pk=world["deal"].pk).stage.code == "QUOTE_SENT"
    assert not ActivityLog.objects.filter(event_code="quote.withdrawn").exists()


def test_withdrawn_version_is_not_a_client_rejection_for_new_version(world):  # noqa: F811
    """«Новая версия КП» после отказа клиента работает как прежде; отозванная версия — не отказ клиента."""
    quote, _goods, _raw = _sent(world, link=False)
    assert _withdraw(world).status_code == 200
    again = _api(world["supply"]).post(_url(world, "new-version/"))
    assert again.status_code == 409 and again.json()["detail"] == "QUOTE_NOT_REJECTED_BY_CLIENT"


# ── где ещё перебираются статусы КП: «Отозвано нами» не падает в «прочее» ──────────────────────────────────────────


def test_withdrawn_quote_is_not_shown_to_the_client_and_is_not_a_rejection_for_the_crm(world):  # noqa: F811
    from integration.services.summary import _quote_status
    from portal import projections

    quote, _goods, _raw = _sent(world)
    quote.public_access_token = quote.public_access_token or "tok"
    quote.save(update_fields=["public_access_token"])
    assert projections.client_quotes_visible(Quote.objects.get(pk=quote.pk)) is True
    assert _withdraw(world).status_code == 200
    quote = Quote.objects.select_related("status").get(pk=quote.pk)
    assert projections.client_quotes_visible(quote) is False, "в списке Кабинета отозванной версии нет"
    # слова «отозвано» в контракте интеграции нет: версия клиенту уходила и не принята — как закрытое («rejected»)
    assert _quote_status(quote) == "rejected"
    assert projections.quote_status(quote) == "closed", "клиенту — не «отклонено»"


def test_expiry_task_does_not_touch_a_withdrawn_quote(world):  # noqa: F811
    from datetime import timedelta

    from crm.tasks import expire_stale_quotes

    quote, _goods, _raw = _sent(world, link=False)
    assert _withdraw(world).status_code == 200
    Quote.objects.filter(pk=quote.pk).update(valid_until=timezone.localdate() - timedelta(days=3))
    expire_stale_quotes()
    assert Quote.objects.get(pk=quote.pk).status.code == "WITHDRAWN"


def test_a_withdrawn_quote_still_counts_as_sent_to_the_client_for_closing(world):  # noqa: F811
    _sent(world, link=False)
    assert _withdraw(world).status_code == 200
    Deal.objects.filter(pk=world["deal"].pk).update(stage=type(world["deal"].stage).objects.get(code="CALCULATING"))
    assert calc.quote_sent_to_client(Deal.objects.get(pk=world["deal"].pk)) is True


# ── Что видит клиент с PDF версии 1 на руках (проверка по QR, личная ссылка) ──────────────────────────────────────


def _verify(quote):
    from rest_framework.test import APIClient

    from crm.services.quotes.verification import ensure_quote_verification

    code = ensure_quote_verification(quote)
    response = APIClient().get(f"/api/portal/v1/verify/{code}")
    assert response.status_code == 200
    return response.json()


def _issue_version_2(world):  # noqa: F811
    """Версия 2 выпущена клиенту: заморожена и отправлена."""
    v2 = Quote.objects.get(deal=world["deal"], version=2)
    Quote.objects.filter(pk=v2.pk).update(frozen_at=timezone.now())
    _set_quote_status(Quote.objects.get(pk=v2.pk), "SENT")
    return Quote.objects.get(pk=v2.pk)


def test_verify_of_the_withdrawn_version_is_withdrawn_until_the_new_one_is_issued(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    assert _verify(quote)["validity"] == "valid"
    assert _withdraw(world).status_code == 200
    data = _verify(quote)
    assert data["validity"] == "withdrawn" and data["status"] == "revoked"
    assert data["revocation_reason"] == "quote_withdrawn" and data["superseded_by_version"] is None


def test_verify_says_replaced_not_withdrawn_once_the_new_version_is_issued(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    assert _withdraw(world).status_code == 200
    _issue_version_2(world)
    data = _verify(quote)
    assert data["validity"] == "superseded", "«заменено» сильнее «отозвано»"
    assert data["superseded_by_version"] == 2 and data["superseded_at"] and data["status"] != "revoked"


def test_revoking_only_the_link_does_not_touch_the_public_verification(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    from crm.services import QuoteLifecycleService

    QuoteLifecycleService.revoke_public_link(quote.pk, world["supply"])
    assert _verify(quote)["validity"] == "valid"


def test_old_personal_link_says_replaced_after_withdraw_and_new_version(world):  # noqa: F811
    quote, _goods, raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    assert _withdraw(world).status_code == 200
    link = DocumentLink.objects.get(quote=quote)
    assert doc_links.link_gone_reason(link) == "revoked", "пока новой нет — «отозвано»"
    _issue_version_2(world)
    link = DocumentLink.objects.get(pk=link.pk)
    assert doc_links.link_gone_reason(link) == "superseded", "новая выпущена — «заменено новой версией»"


def test_withdraw_does_not_rerender_or_replace_the_stored_pdf_of_the_old_version(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(pdf_file="quotes/v1-keep.pdf")
    assert _withdraw(world).status_code == 200
    quote.refresh_from_db()
    assert quote.pdf_file.name == "quotes/v1-keep.pdf"
    assert Quote.objects.get(deal=world["deal"], version=2).pdf_file.name in ("", None)


def test_withdrawn_quote_still_counts_as_sent_in_statistics(world):  # noqa: F811
    from portal.desk.company_roles import client_role_plan

    from crm.services.dashboard_analytics import DashboardScope, _request_completion

    _sent(world)
    company = world["deal"].company
    scope = DashboardScope(True, None, None)
    plan_before = client_role_plan(company)
    completion_before = _request_completion(scope)
    assert _withdraw(world).status_code == 200
    # отозванное КП было у клиента: «отправлено» не уменьшается (теперь есть ещё черновик версии 2 — он в знаменателе)
    plan_after = client_role_plan(company)
    assert plan_after["history"]["quotes_sent"] == plan_before["history"]["quotes_sent"] == 1
    assert completion_before == 100.0 and _request_completion(scope) == 50.0, "1 отправленное из 2 версий"


def test_email_task_queued_before_the_withdrawal_sends_nothing_and_mints_no_link(world):  # noqa: F811
    from crm import tasks

    quote, _goods, _raw = _sent(world, link=False)
    assert _withdraw(world).status_code == 200
    outcome = tasks.send_quote_email.run(quote.pk)
    assert outcome["status"] == "withdrawn"
    assert not DocumentLink.objects.filter(quote=quote).exists()


def test_a_withdrawn_quote_link_is_never_visible_even_if_one_exists(world):  # noqa: F811
    quote, _goods, raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    assert _withdraw(world).status_code == 200
    link = DocumentLink.objects.get(quote=quote)
    DocumentLink.objects.filter(pk=link.pk).update(revoked_at=None)  # ссылка «воскресла» (например, свежая)
    assert doc_links.link_gone_reason(DocumentLink.objects.get(pk=link.pk)) == "revoked"


def test_replaced_wording_is_the_same_on_verification_and_personal_link_when_version_2_is_withdrawn_too(
    world,  # noqa: F811
):
    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    assert _withdraw(world).status_code == 200
    v2 = _issue_version_2(world)
    link = DocumentLink.objects.get(quote=quote)
    assert _verify(quote)["validity"] == "superseded" and doc_links.link_gone_reason(link) == "superseded"
    # версия 2 тоже отозвана: исправленного клиенту нет — обе страницы снова говорят «отозвано», а не «заменено»
    _set_quote_status(Quote.objects.get(pk=v2.pk), "WITHDRAWN")
    assert _verify(quote)["validity"] == "withdrawn"
    assert doc_links.link_gone_reason(DocumentLink.objects.get(pk=link.pk)) == "revoked"


# ── раунд 3 ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_quote_id_is_required(world):  # noqa: F811
    quote, _goods, _raw = _sent(world, link=False)
    response = _api(world["supply"]).post(_url(world, "withdraw/"), {"reason": REASON}, format="json")
    assert response.status_code == 400
    quote.refresh_from_db()
    assert quote.status.code == "SENT"


def test_ready_to_send_quote_is_refused_at_once_without_waiting_for_locks(world, monkeypatch):  # noqa: F811
    """«Готово к отправке» (отправка идёт) и чужая версия — 409 по незаблокированному чтению, блокировок не берём."""
    quote, _goods, _raw = _sent(world, link=False)
    _set_quote_status(quote, "READY_TO_SEND")

    def no_lock(*args, **kwargs):
        raise AssertionError("блокировка взята до проверки статуса")

    monkeypatch.setattr(calc, "_locked_deal_or_404", no_lock)
    response = _withdraw(world)
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_NOT_AWAITING_CLIENT"


def test_a_version_rejected_by_the_director_does_not_replace_the_withdrawn_one(world):  # noqa: F811
    quote, _goods, _raw = _sent(world)
    Quote.objects.filter(pk=quote.pk).update(frozen_at=timezone.now())
    quote.refresh_from_db()
    assert _withdraw(world).status_code == 200
    v2 = Quote.objects.get(deal=world["deal"], version=2)
    Quote.objects.filter(pk=v2.pk).update(frozen_at=timezone.now(), director_decision="reject")
    _set_quote_status(Quote.objects.get(pk=v2.pk), "REJECTED")
    link = DocumentLink.objects.get(quote=quote)
    assert _verify(quote)["validity"] == "withdrawn", "отказ директора клиенту ничего не заменил"
    assert doc_links.link_gone_reason(DocumentLink.objects.get(pk=link.pk)) == "revoked"


def test_email_task_that_lost_the_race_during_pdf_render_sends_nothing_and_leaves_no_live_link(
    world,  # noqa: F811
    monkeypatch,
):
    from crm import tasks

    quote, _goods, _raw = _sent(world, link=False)
    for target in ("crm.services.quotes._shared", "crm.services.quotes"):  # задача берёт имя из пакета
        monkeypatch.setattr(f"{target}.resolve_quote_recipient", lambda q: ("c@example.test", "Клиент"))
    mails = []
    monkeypatch.setattr("notifications.emails.send_templated_email", lambda *a, **k: mails.append((a, k)))

    def withdraw_while_rendering(kind, pk):
        assert _withdraw(world).status_code == 200

    monkeypatch.setattr(tasks, "_render_pdf_for", withdraw_while_rendering)
    Quote.objects.filter(pk=quote.pk).update(pdf_file="")
    outcome = tasks.send_quote_email.run(quote.pk)
    assert outcome["status"] == "withdrawn" and not mails
    assert DocumentLink.objects.filter(quote=quote).exists(), "задача успела выпустить ссылку, пока шёл отзыв"
    assert not DocumentLink.objects.filter(quote=quote, revoked_at__isnull=True).exists(), "после отзыва ссылок нет"


@pytest.mark.parametrize("closed_status", ["WITHDRAWN", "CLOSED"])
def test_force_approve_refuses_a_withdrawn_or_closed_quote(world, closed_status):  # noqa: F811
    from rest_framework.test import APIClient

    from crm.services import QuoteLifecycleService
    from crm.tests.test_force_endpoints_admin_only import _user

    quote, _goods, _raw = _sent(world, link=False)
    if closed_status == "WITHDRAWN":
        assert _withdraw(world).status_code == 200
    else:
        _set_quote_status(quote, "CLOSED")
    admin = _user("force.admin2@example.test", is_staff=True, is_superuser=True)
    approved, error = QuoteLifecycleService.force_approve_quote(quote.pk, admin, "Клиент согласен письмом")
    assert approved is None and error == "QUOTE_FINALIZED"
    assert Quote.objects.get(pk=quote.pk).status.code == closed_status
    client = APIClient()
    client.force_authenticate(admin)
    response = client.post(f"/api/v1/crm/quotes/{quote.pk}/force-approve/", {"reason": "Ещё раз"}, format="json")
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_FINALIZED"


def test_send_to_client_takes_the_deal_before_the_quote(world, monkeypatch):  # noqa: F811
    """«Отправить клиенту» идёт тем же порядком «заявка → КП», что и отзыв."""
    from crm.services.quotes import lifecycle

    quote, _goods, _raw = _sent(world, link=False)
    _set_quote_status(quote, "READY_TO_SEND")
    seen = []
    original = lifecycle.lock_deal_then_quote
    monkeypatch.setattr(lifecycle, "lock_deal_then_quote", lambda *a, **k: seen.append(a[0]) or original(*a, **k))
    try:
        lifecycle.QuoteLifecycleService.send_to_client(quote.pk, world["supply"])
    except ValueError:
        pass  # гейты отправки здесь не важны: блокировка берётся первой
    assert seen == [quote.pk]


def test_expiry_does_not_overwrite_a_quote_withdrawn_meanwhile(world):  # noqa: F811
    from crm import tasks
    from crm.models import QuoteStatus

    quote, _goods, _raw = _sent(world, link=False)
    stale = Quote.objects.select_related("status").get(pk=quote.pk)  # прочитано как SENT
    assert _withdraw(world).status_code == 200
    expired = QuoteStatus.objects.get(code="EXPIRED")
    assert tasks._expire_if_still_sent(stale, expired) is False
    assert Quote.objects.get(pk=quote.pk).status.code == "WITHDRAWN"
