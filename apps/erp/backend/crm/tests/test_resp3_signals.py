"""RESP-3: a request entered for another manager's client — the client's manager is told, once, with a link they can
open; nobody is told about their own action. World — `test_staff_signal_2`: `lead` is the client's manager (CRM owner),
`bystander` enters requests, `assigner` appoints a lead."""

import re
from unittest.mock import patch

import pytest
from integration.mcp.context import AgentContext
from integration.mcp.tools import create_request_tool
from integration.tests.test_handoff import handoff, payload
from parties.models.company_settings import CompanySettings
from rest_framework.test import APIClient

from accounts.models import CompanyMember, CompanyRole
from crm.models import Deal, DealStage
from crm.tests.test_staff_signal_2 import (  # noqa: F401 — фикстуры
    LEAD_CRM_ID,
    SERVICE_TOKEN,
    _cabinet,
    _mapped,
    _seller_api,
    buyer,
    mail,
    team,
)
from notifications import done
from notifications.emails import send_templated_email
from notifications.models import Notification

pytestmark = pytest.mark.django_db

CLIENT = "deal.client_request"


def _rows(team, code):  # noqa: F811
    by_pk = {user.pk: name for name, user in team.items()}
    rows = Notification.objects.filter(event_code=code).values_list("user_id", flat=True)
    return sorted(by_pk[pk] for pk in rows)


def _letters(mail):  # noqa: F811
    return [(c.kwargs["to"][0], c.args[1]) for c in mail.delay.call_args_list if c.args[0] == "new_rfq_seller"]


def _grant(user, *permissions):
    member = CompanyMember.objects.get(user=user)
    member.company_roles.add(
        CompanyRole.objects.create(company=member.company, name=f"g{user.pk}", permissions=list(permissions))
    )


def _enter(team, buyer):  # noqa: F811
    api = _seller_api(team)
    response = api.post("/api/v1/crm/deals/", {"contact_id": buyer[1].pk, "title": "Bearings"}, format="json")
    assert response.status_code == 201, response.content
    return Deal.objects.get(pk=response.json()["id"])


def _assistant(buyer):  # noqa: F811
    context = AgentContext(
        crm_client_id=55, erp_company_id=buyer[0].pk, mode="customer", language="ru", iat=0, exp=0, jti="x"
    )
    create_request_tool(context, {"summary": "Bearings", "lines": [{"text": "6205"}]})
    return Deal.objects.get()


def test_a_request_entered_by_a_colleague_tells_the_clients_manager(
    team, buyer, mail, django_capture_on_commit_callbacks  # noqa: F811
):
    _mapped(buyer[0])
    _grant(team["lead"], "deal.manage", "quote.build")
    with django_capture_on_commit_callbacks(execute=True):
        deal = _enter(team, buyer)

    assert deal.assigned_to == team["bystander"]  # who leads is not changed
    assert _rows(team, CLIENT) == ["lead"] and _rows(team, "rfq.new") == []
    row = Notification.objects.get(event_code=CLIENT)
    assert row.title == "Новая заявка по вашему клиенту" and row.link == f"/crm/deals/{deal.pk}"
    entered_by = team["bystander"].get_full_name() or team["bystander"].email
    assert deal.number in row.message and entered_by in row.message
    [(to, context)] = _letters(mail)
    assert to == team["lead"].email and context["client_manager"] and context["entered_by"] == entered_by
    done.reconcile(team["lead"])
    row.refresh_from_db()
    assert not row.is_read  # one open row until read


def test_the_manager_who_entered_it_is_not_told(team, buyer, mail, django_capture_on_commit_callbacks):  # noqa: F811
    _mapped(buyer[0])
    _grant(team["lead"], "deal.manage", "quote.build")
    api = APIClient()
    api.force_authenticate(team["lead"])
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post("/api/v1/crm/deals/", {"contact_id": buyer[1].pk, "title": "B"}, format="json")
    assert response.status_code == 201, response.content
    assert not Notification.objects.exists() and not _letters(mail)


def test_a_request_of_the_assistant_tells_the_clients_manager(
    team, buyer, mail, django_capture_on_commit_callbacks  # noqa: F811
):
    _mapped(buyer[0])
    with django_capture_on_commit_callbacks(execute=True):
        _assistant(buyer)
    assert _rows(team, CLIENT) == ["lead"]
    assert _rows(team, "rfq.new") == ["assigner"]  # nobody leads it yet: as before
    assert "Внёс помощник" in Notification.objects.get(event_code=CLIENT).message


def test_a_manager_who_appoints_gets_one_signal(team, buyer, mail, django_capture_on_commit_callbacks):  # noqa: F811
    _mapped(buyer[0])
    _grant(team["lead"], "deal.assign")
    with django_capture_on_commit_callbacks(execute=True):
        _assistant(buyer)
    assert _rows(team, CLIENT) == ["lead"] and "lead" not in _rows(team, "rfq.new")
    assert len([to for to, _ in _letters(mail) if to == team["lead"].email]) == 1


@pytest.mark.parametrize("field", ["is_service", "is_active"])
def test_a_manager_who_cannot_act_leaves_the_client_free(
    team, buyer, mail, django_capture_on_commit_callbacks, field  # noqa: F811
):
    _mapped(buyer[0])
    setattr(team["lead"], field, field == "is_service")
    team["lead"].save(update_fields=[field])
    with django_capture_on_commit_callbacks(execute=True):
        _enter(team, buyer)
    assert not Notification.objects.exists()


def test_a_draft_given_a_client_by_patch_is_not_silent(
    team, buyer, mail, django_capture_on_commit_callbacks  # noqa: F811
):
    _mapped(buyer[0])
    api = _seller_api(team)
    with django_capture_on_commit_callbacks(execute=True):
        draft = api.post("/api/v1/crm/deals/", {"without_client": True, "title": "Draft"}, format="json").json()
    url = f"/api/v1/crm/deals/{draft['id']}/"
    with django_capture_on_commit_callbacks(execute=True):
        assert api.patch(url, {"company": buyer[0].pk}, format="json").status_code == 200
        assert api.patch(url, {"title": "Draft 2"}, format="json").status_code == 200
    assert _rows(team, CLIENT) == ["lead"] and len(_letters(mail)) == 1
    # another client and back while the row is unread: still one row
    with django_capture_on_commit_callbacks(execute=True):
        Deal.objects.filter(pk=draft["id"]).update(company=None)
        assert api.patch(url, {"company": buyer[0].pk}, format="json").status_code == 200
    assert _rows(team, CLIENT) == ["lead"]


def test_with_the_resolution_off_the_new_request_row_is_born_open(
    team, buyer, mail, django_capture_on_commit_callbacks, settings  # noqa: F811
):
    DealStage.objects.get_or_create(code="CALCULATING", defaults={"name": "Calculating", "sort_order": 40})
    CompanySettings.objects.update_or_create(
        company_id=settings.OWN_COMPANY_ID, defaults={"request_resolution": "never"}
    )
    _mapped(buyer[0])
    with django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    deal.refresh_from_db()
    assert deal.stage.code == "CALCULATING"
    done.reconcile(team["lead"])
    row = Notification.objects.get(event_code="rfq.new", user=team["lead"])
    assert not row.is_read

    with patch("crm.services.calculation.calc_quote", return_value=object()):  # the costing was started
        assert done._request_taken(row)


def test_an_appointer_without_costing_gets_a_link_he_can_open(
    team, buyer, mail, django_capture_on_commit_callbacks  # noqa: F811
):
    with django_capture_on_commit_callbacks(execute=True):
        _cabinet(buyer)
    assert Notification.objects.get(event_code="rfq.new").link == "/eds/inbox"
    [(_, context)] = _letters(mail)
    assert context["deal_url"] == "https://platform.example/eds/inbox"


def test_an_appointer_with_costing_keeps_the_request_link(
    team, buyer, mail, django_capture_on_commit_callbacks  # noqa: F811
):
    _grant(team["assigner"], "quote.build")
    with django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    assert Notification.objects.get(event_code="rfq.new").link == f"/crm/deals/{deal.pk}"
    [(_, context)] = _letters(mail)
    assert context["deal_url"].endswith(f"/erp/requests?request={deal.number}&panel=open&tab=task")


def test_a_clients_manager_without_costing_is_led_to_the_client_card(
    team, buyer, mail, django_capture_on_commit_callbacks  # noqa: F811
):
    _mapped(buyer[0])
    with django_capture_on_commit_callbacks(execute=True):
        _assistant(buyer)
    assert Notification.objects.get(event_code=CLIENT).link == "/crm/clients?client=55&panel=open&tab=card"


def test_a_handoff_does_not_tell_the_one_who_pressed_it(team, mail, django_capture_on_commit_callbacks):  # noqa: F811
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {SERVICE_TOKEN}")
    body = {**payload(), "actor_crm_user_id": LEAD_CRM_ID}
    body["owner"]["crm_user_id"] = LEAD_CRM_ID
    with django_capture_on_commit_callbacks(execute=True):
        assert handoff(api, body).status_code == 201
    assert not Notification.objects.filter(user=team["lead"]).exists()
    assert team["lead"].email not in [to for to, _ in _letters(mail)]


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"assigned": True},
        {"client_manager": True, "entered_by": "A. Entry"},
        {"client_manager": True, "by_assistant": True},
    ],
)
def test_the_uzbek_letter_has_no_russian(extra):
    context = {"buyer_name": "B", "request_number": "RQ-1", "deal_url": "https://x/y", "deal_title": "T", **extra}
    context["brand_name"] = context["platform_name"] = "Seller"
    log = send_templated_email("new_rfq_seller", context, to=["a@sig.test"], language="uz")
    text = f"{log.subject}\n{log.body_text}\n{re.sub(r'<[^>]+>', ' ', log.body_html)}"
    assert not re.findall(r"[А-Яа-яЁё]+", text)
