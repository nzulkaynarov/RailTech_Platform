"""STAFF-SIGNAL-2: the staff signal «new request» is raised where a request is born — one bell row and one mail to the
people `deal_event_recipients` names, whichever way the request came in. A later stage change raises nothing.

The team: `lead` is the manager the CRM mapping points to, `assigner` appoints a lead, `bystander` sells and must stay
quiet. The import path lives in `ai/tests/test_import_request_apply.py`, next to its fixtures.
"""

import logging
from unittest.mock import patch

import pytest
from django.db import transaction
from integration.mcp.context import AgentContext
from integration.mcp.tools import create_request_tool
from integration.models import CrmClientMapping, CrmUserMapping
from integration.services import partner_client
from integration.services.client_requests import create_client_request as create_crm_request
from integration.tests.test_handoff import handoff, payload
from parties.models import CompanyRelationship, CompanyType, Contact, RelationshipRole
from portal.services.requests import create_client_request as create_cabinet_request
from rest_framework.test import APIClient

from accounts.models import Company, CompanyMember, CompanyRole, CustomUser, WorkspaceRole
from accounts.testing import as_platform_employee, make_own_company
from crm.models import Deal, DealStage
from crm.services import register_new_deal
from notifications import done
from notifications.emails import STAFF_MAIL_TEMPLATES, send_templated_email
from notifications.models import Notification

pytestmark = pytest.mark.django_db

SERVICE_TOKEN = "test-crm-to-erp-token"
LEAD_CRM_ID = 101


@pytest.fixture
def team(settings):
    settings.SERVICE_TOKEN_CRM_TO_ERP = [SERVICE_TOKEN]
    settings.CABINET_URL = "http://cabinet.localhost"
    settings.PLATFORM_PUBLIC_URL = "https://platform.example"
    for code, order in (("DRAFT", 10), ("RFQ_OPEN", 20)):
        DealStage.objects.get_or_create(code=code, defaults={"name": code, "sort_order": order})
    CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client"})
    role, _ = WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    own = make_own_company(Company.objects.create(name="Own Co", inn="3100000001"))
    settings.OWN_COMPANY_ID = own.pk

    def person(name, *permissions):
        user = CustomUser.objects.create_user(email=f"{name}@sig.test", username=name, password="pw")
        member = CompanyMember.objects.create(user=user, company=own, role=role, is_active=True, can_sell=True)
        if permissions:
            set_ = CompanyRole.objects.create(company=own, name=name, permissions=list(permissions))
            member.company_roles.add(set_)
        return user if name == "lead" else as_platform_employee(user)

    people = {"lead": person("lead"), "assigner": person("head", "deal.assign"), "bystander": person("other")}
    CrmUserMapping.objects.create(crm_user_id=LEAD_CRM_ID, user=people["lead"])
    return people


@pytest.fixture
def buyer(team):
    company = Company.objects.create(name="ООО «Покупатель»", inn="7700000042")
    company.types.add(CompanyType.objects.get(code="CLIENT"))  # in the own company's client book
    contact = Contact.objects.create(company=company, name="Ann", email="ann@buyer.test", is_primary=True)
    return company, contact


@pytest.fixture
def mail():
    with patch("notifications.tasks.send_transactional_email") as task:
        yield task


def _mapped(company, owner=LEAD_CRM_ID):
    return CrmClientMapping.objects.create(crm_client_id=55, company=company, owner_crm_user_id=owner)


def _seller_api(team):
    """The bystander, allowed to build requests, entering one through the ERP API."""
    member = CompanyMember.objects.get(user=team["bystander"])
    member.company_roles.add(
        CompanyRole.objects.create(company=member.company, name="builds", permissions=["deal.manage", "quote.build"])
    )
    api = APIClient()
    api.force_authenticate(team["bystander"])
    return api


def _bells(team):
    by_pk = {user.pk: name for name, user in team.items()}
    rows = Notification.objects.filter(event_code="rfq.new").values_list("user_id", flat=True)
    return sorted(by_pk[pk] for pk in rows)


def _letters(team, mail):
    by_email = {user.email: name for name, user in team.items()}
    return sorted(
        by_email[c.kwargs["to"][0]]
        for c in mail.delay.call_args_list
        if c.args[0] == "new_rfq_seller" and not c.args[1].get("client_manager")  # RESP-3: its own signal
    )


def _assert_signalled(team, mail, *names):
    assert _bells(team) == sorted(names)
    assert _letters(team, mail) == sorted(names)


def _cabinet(buyer):
    company, contact = buyer
    return create_cabinet_request(company, contact, summary="Bearings", lines=[{"text": "6205"}], attachments=[])


@pytest.mark.parametrize(("owner", "expected"), [(LEAD_CRM_ID, "lead"), (None, "assigner")])
def test_a_cabinet_request(team, buyer, mail, django_capture_on_commit_callbacks, owner, expected):
    _mapped(buyer[0], owner)
    with django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    _assert_signalled(team, mail, expected)
    context = mail.delay.call_args.args[1]
    assert context["request_number"] == deal.number and deal.number.startswith("RQ-")
    assert context["buyer_name"] == "ООО «Покупатель»"
    screen = f"/erp/requests?request={deal.number}&panel=open&tab=task"
    # RESP-3: nobody here has costing, so the link is one they can open: «Входящие» or the client card
    screen = "/eds/inbox" if expected == "assigner" else "/crm/clients?client=55&panel=open&tab=card"
    assert context["deal_url"] == f"https://platform.example{screen}"
    assert deal.number in Notification.objects.get(event_code="rfq.new").message


def test_a_later_move_to_rfq_open_raises_no_second_signal(team, buyer, mail, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    with django_capture_on_commit_callbacks(execute=True):
        deal.stage = DealStage.objects.get(code="RFQ_OPEN")
        deal.save()
    _assert_signalled(team, mail, "assigner")


def test_a_deferred_partner_request_is_signalled_once_at_birth(team, buyer, mail, django_capture_on_commit_callbacks):
    company, _ = buyer
    CompanyRelationship.objects.create(company=company, role=RelationshipRole.PARTNER)
    with django_capture_on_commit_callbacks(execute=True):
        _cabinet(buyer)
    _assert_signalled(team, mail, "assigner")
    CrmClientMapping.objects.create(crm_client_id=77, company=company)
    with django_capture_on_commit_callbacks(execute=True):
        assert partner_client.release_deferred_requests(company, 77) == 1
    _assert_signalled(team, mail, "assigner")


@pytest.mark.parametrize(("manager_mapped", "expected"), [(True, "lead"), (False, "assigner")])
def test_a_handoff_from_crm_is_signalled_exactly_once(
    team, mail, django_capture_on_commit_callbacks, manager_mapped, expected
):
    """The seam names the lead's manager, not who pressed the button — a colleague may have done it for them, so the
    manager is always told. Unknown to ERP — those who appoint."""
    body = payload()
    if not manager_mapped:
        body["owner"]["crm_user_id"] = 999
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {SERVICE_TOKEN}")
    with django_capture_on_commit_callbacks(execute=True):
        assert handoff(api, body).status_code == 201
        assert handoff(api, body).status_code == 200  # a retry gives birth to nothing
    _assert_signalled(team, mail, expected)


@pytest.mark.parametrize(("owner", "expected"), [(LEAD_CRM_ID, []), (999, ["assigner"])])
def test_a_request_created_in_crm_by_an_employee(
    team, buyer, mail, django_capture_on_commit_callbacks, owner, expected
):
    """CRM names the employee who pressed «Создать заявку» as the owner: they are not told about their own action."""
    _mapped(buyer[0])
    data = {
        "crm_request_id": 318,
        "contact": None,
        "need": {"summary": "Bearings"},
        "owner": {"crm_user_id": owner, "name": "M"},
        "urgency": "normal",
    }
    with django_capture_on_commit_callbacks(execute=True):
        create_crm_request(55, data)
        create_crm_request(55, data)
    _assert_signalled(team, mail, *expected)
    # RESP-3: somebody else entered it — the client's manager hears of it once, under its own title
    told = Notification.objects.filter(event_code="deal.client_request", user=team["lead"])
    assert told.count() == (1 if expected else 0)


def test_a_request_made_by_the_assistant(team, buyer, mail, django_capture_on_commit_callbacks):
    context = AgentContext(
        crm_client_id=55, erp_company_id=buyer[0].pk, mode="customer", language="ru", iat=0, exp=0, jti="x"
    )
    with django_capture_on_commit_callbacks(execute=True):
        create_request_tool(context, {"summary": "Bearings", "lines": [{"text": "6205"}]})
    _assert_signalled(team, mail, "assigner")


def test_a_request_entered_in_erp_tells_the_lead(team, buyer, mail, django_capture_on_commit_callbacks):
    company, _ = buyer
    deal = Deal.objects.create(
        title="Bearings", company=company, manager=team["lead"], stage=DealStage.objects.get(code="DRAFT")
    )
    with django_capture_on_commit_callbacks(execute=True):
        register_new_deal(deal, team["bystander"])
    _assert_signalled(team, mail, "lead")


def test_the_employee_who_entered_it_is_not_told(team, buyer, mail, django_capture_on_commit_callbacks):
    api = _seller_api(team)
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post("/api/v1/crm/deals/", {"contact_id": buyer[1].pk, "title": "Bearings"}, format="json")
    assert response.status_code == 201, response.content
    _assert_signalled(team, mail)  # the creator leads it: nobody else has anything to take up


def test_a_calculator_draft_without_a_client_is_no_request(team, mail, django_capture_on_commit_callbacks):
    api = _seller_api(team)
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post("/api/v1/crm/deals/", {"without_client": True, "title": "Draft"}, format="json")
    assert response.status_code == 201, response.content
    _assert_signalled(team, mail)


def test_the_bell_is_pushed_only_after_the_request_is_committed(team, buyer, mail, django_capture_on_commit_callbacks):
    with patch("notifications.signals.push_notification_ws") as push:
        with django_capture_on_commit_callbacks(execute=True):
            with pytest.raises(RuntimeError), transaction.atomic():
                _cabinet(buyer)
                raise RuntimeError("the creation failed")
        push.assert_not_called()
        with django_capture_on_commit_callbacks(execute=True):
            _cabinet(buyer)
            push.assert_not_called()
        push.assert_called_once()


def test_the_creator_being_the_only_recipient_is_no_warning(team, buyer, django_capture_on_commit_callbacks, caplog):
    api = _seller_api(team)
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        response = api.post("/api/v1/crm/deals/", {"contact_id": buyer[1].pk, "title": "Bearings"}, format="json")
    assert response.status_code == 201, response.content
    assert "has no staff recipient" not in caplog.text


def _unread(team):
    by_pk = {user.pk: name for name, user in team.items()}
    for user in team.values():
        done.reconcile(user)
    rows = Notification.objects.filter(event_code="rfq.new", is_read=False).values_list("user_id", flat=True)
    return sorted(by_pk[pk] for pk in rows)


def test_the_appointers_row_is_done_once_the_request_has_a_lead(team, buyer, mail, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    assert _unread(team) == ["assigner"]  # nobody leads it yet
    deal.assigned_to = team["lead"]
    deal.save(update_fields=["assigned_to"])
    assert _unread(team) == []


def test_the_leads_row_is_done_once_work_on_the_request_started(team, buyer, mail, django_capture_on_commit_callbacks):
    DealStage.objects.get_or_create(code="CALCULATING", defaults={"name": "Calculating", "sort_order": 40})
    _mapped(buyer[0])
    with django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    assert _unread(team) == ["lead"]  # leading it is not yet work on it
    deal.stage = DealStage.objects.get(code="CALCULATING")
    deal.save()
    assert _unread(team) == []


def test_nobody_to_tell_is_a_warning_not_a_crash(team, buyer, mail, django_capture_on_commit_callbacks, caplog):
    CompanyMember.objects.filter(user=team["assigner"]).update(is_active=False)
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        deal = _cabinet(buyer)
    assert deal.pk
    _assert_signalled(team, mail)
    assert f"deal event rfq.new of deal {deal.pk} has no staff recipient" in caplog.text


CLIENT_PHRASES = ("Ответить можно в кабинете или вашему менеджеру", "Отправлено из кабинета")


@pytest.mark.parametrize("template", sorted(STAFF_MAIL_TEMPLATES))
def test_a_staff_mail_has_no_client_footer(template):
    log = send_templated_email(template, {"brand_name": "Seller"}, to=["a@sig.test"])
    for phrase in CLIENT_PHRASES:
        assert phrase not in log.body_html and phrase not in log.body_text
    assert "Письмо отправлено автоматически." in log.body_html


def test_the_new_request_mail_names_the_request_and_the_client():
    context = {"buyer_name": "B", "request_number": "RQ-1", "deal_url": "https://x/y"}
    log = send_templated_email("new_rfq_seller", context, to=["a@sig.test"])
    assert "RQ-1" in log.subject and "B" in log.subject


def test_a_client_mail_keeps_its_footer():
    log = send_templated_email("quote_sent", {"brand_name": "Seller"}, to=["c@sig.test"])
    for phrase in CLIENT_PHRASES:
        assert phrase in log.body_html
