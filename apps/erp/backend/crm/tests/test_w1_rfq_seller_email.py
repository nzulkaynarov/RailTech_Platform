"""W1 (spec-inbound-rfq-gap-analysis, утв. 27-07): email продавцу о новой заявке.

Паттерн instant-assign-notification (Odoo/Bitrix24/Salesforce): in-app колокольчик достигает
только залогиненных — email обязан долететь до оффлайн-адресата. Получатели — по общему правилу
(STAFF-SIGNAL-1: ответственный, иначе те, кто его назначает); один task НА ПОЛУЧАТЕЛЯ — адреса не
встречаются в одном письме; участники других компаний писем не получают.
"""

from unittest.mock import patch

import pytest

from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from accounts.testing import as_platform_employee
from crm.models import Deal, DealStage
from notifications.emails import _render_bodies
from notifications.models import NotificationType
from notifications.signals import notify_new_request


@pytest.fixture
def world(db):
    DealStage.objects.get_or_create(code="DRAFT", defaults={"name": "DRAFT", "sort_order": 10})
    DealStage.objects.get_or_create(code="RFQ_OPEN", defaults={"name": "RFQ", "sort_order": 20})
    NotificationType.objects.get_or_create(code="INFO", defaults={"name": "Info", "sort_order": 1})
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})
    CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client", "sort_order": 10})
    WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    own = Company.objects.create(name="Own Co", inn="3100000001")
    own.types.add(CompanyType.objects.get(code="SUPPLIER"))
    other = Company.objects.create(name="Other Client", inn="3100000002")
    other.types.add(CompanyType.objects.get(code="CLIENT"))

    def _member(company, email):
        user = CustomUser.objects.create_user(email=email, username=email, password="pw")
        CompanyMember.objects.create(
            user=user,
            company=company,
            role=WorkspaceRole.objects.get(code="OWNER"),
            is_active=True,
            can_sell=True,
        )
        return as_platform_employee(user)

    user_a = _member(own, "a@sella.test")
    user_b = _member(own, "b@sellb.test")
    _member(own, "c@sellc.test")  # sells, but appoints nobody and leads nothing
    head = CompanyRole.objects.create(company=own, name="Head", permissions=["deal.assign"])
    for user in (user_a, user_b):
        user.memberships.get(company=own).company_roles.add(head)
    _member(other, "x@other.test")  # can_sell in ANOTHER company — not the back office
    buyer = Company.objects.create(name="ООО «Покупатель»", inn="7700000042")
    deal = Deal.objects.create(title="Рельсы Р65", company=buyer, stage=DealStage.objects.get(code="DRAFT"))
    return {"deal": deal, "user_a": user_a, "user_b": user_b, "own": own}


@pytest.mark.django_db(transaction=False)
def test_a_new_request_emails_each_staff_member_separately(world, django_capture_on_commit_callbacks):
    deal = world["deal"]
    with patch("notifications.tasks.send_transactional_email.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            notify_new_request(deal)
    # One task PER addressee (STAFF-SIGNAL-1: those who appoint a lead) — never the whole team, never an outsider.
    assert delay.call_count == 2
    recipients = sorted(call.kwargs["to"][0] for call in delay.call_args_list)
    assert recipients == ["a@sella.test", "b@sellb.test"]
    for call in delay.call_args_list:
        assert call.args[0] == "new_rfq_seller"
        context = call.args[1]
        assert context["buyer_name"] == "ООО «Покупатель»"
        assert context["deal_url"].endswith(f"/erp/requests?request={deal.number}&panel=open&tab=task")
        assert len(call.kwargs["to"]) == 1


@pytest.mark.django_db(transaction=False)
def test_no_email_when_back_office_has_no_staff(world, django_capture_on_commit_callbacks):
    CompanyMember.objects.filter(company=world["own"]).update(is_active=False)
    buyer = Company.objects.create(name="Ещё покупатель", inn="7700000043")
    lone_deal = Deal.objects.create(title="X", company=buyer, stage=DealStage.objects.get(code="DRAFT"))
    with patch("notifications.tasks.send_transactional_email.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            notify_new_request(lone_deal)
    assert delay.call_count == 0  # сотрудников нет — писать некому


@pytest.mark.django_db
def test_new_rfq_seller_template_renders_link_and_buyer():
    subject, text, html = _render_bodies(
        "new_rfq_seller",
        {
            "buyer_name": "ООО «Покупатель»",
            "deal_title": "Рельсы Р65",
            "deal_url": "https://erp.example.com/#request-detail/42",
            "assigned": False,
        },
    )
    assert "Новая заявка" in subject and "ООО «Покупатель»" in subject
    for body in (text, html):
        assert "https://erp.example.com/#request-detail/42" in body
        assert "Рельсы Р65" in body
    # Без названия компании в контексте — ни «ERP», ни подписи-заглушки (owner 2026-11-24, D6).
    assert "ERP" not in html and "ERP" not in text
    assert "повышает шанс" not in html and "повышает шанс" not in text


@pytest.mark.django_db
def test_assigned_variant_says_personally_assigned():
    _s, text, html = _render_bodies(
        "new_rfq_seller",
        {"buyer_name": "B", "deal_title": "", "deal_url": "https://x/#request-detail/1", "assigned": True},
    )
    assert "назначена лично вам" in text and "назначена лично вам" in html
