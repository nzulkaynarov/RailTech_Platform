"""What the seller side hears about a deal: the outcome of a КП; a stage change raises no «Новая заявка».

The «new request» signal itself is raised where a request is created — `crm/tests/test_staff_signal_2.py`.
"""

import pytest

from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from crm.models import Deal, DealStage
from notifications.models import Notification, NotificationType


@pytest.fixture
def lookups(db):
    WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})
    CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client", "sort_order": 10})
    DealStage.objects.get_or_create(code="DRAFT", defaults={"name": "Draft", "sort_order": 10})
    DealStage.objects.get_or_create(code="RFQ_OPEN", defaults={"name": "RFQ", "sort_order": 20})
    NotificationType.objects.get_or_create(code="INFO", defaults={"name": "Info"})


def _member(company, email, *, can_sell=False):
    user = CustomUser.objects.create_user(email=email, username=email, password="x")
    CompanyMember.objects.create(
        user=user,
        company=company,
        role=WorkspaceRole.objects.get(code="OWNER"),
        is_active=True,
        is_primary=True,
        can_sell=can_sell,
    )
    return user


@pytest.fixture
def parties(lookups):
    seller_co = Company.objects.create(name="Seller Co", inn="S1")
    seller_co.types.add(CompanyType.objects.get(code="SUPPLIER"))
    seller = _member(seller_co, "seller@t.test", can_sell=True)

    buyer_co = Company.objects.create(name="Buyer Co", inn="B1")
    buyer_co.types.add(CompanyType.objects.get(code="CLIENT"))
    buyer = _member(buyer_co, "buyer@t.test")

    deal = Deal.objects.create(title="z", company=buyer_co, client=buyer, stage=DealStage.objects.get(code="DRAFT"))
    # STAFF-SIGNAL-1: nobody leads a new заявка yet — the one who appoints a lead hears about it.
    head = CompanyRole.objects.create(company=seller_co, name="Head", permissions=["deal.assign"])
    seller.memberships.get(company=seller_co).company_roles.add(head)
    return {"seller": seller, "buyer": buyer, "deal": deal}


@pytest.mark.django_db
def test_a_stage_change_is_not_the_birth_of_a_request(parties):
    seller, buyer, deal = parties["seller"], parties["buyer"], parties["deal"]

    deal.stage = DealStage.objects.get(code="RFQ_OPEN")
    deal.save()

    # STAFF-SIGNAL-2: staff hear of a request where it is created, not when its stage moves.
    assert not Notification.objects.filter(user=seller).exists()
    # The buyer still gets their own stage-change notification.
    assert Notification.objects.filter(user=buyer, title="Статус сделки изменён").exists()


@pytest.mark.django_db
def test_quote_outcome_notifies_the_kp_author_when_no_manager(parties):
    """approve/reject used to notify deal.manager only — unset in the single-seller
    model, so the КП author learned nothing. Now prepared_by is notified."""
    from crm.models import Quote, QuoteStatus
    from crm.services.quotes import _notify_quote_outcome

    NotificationType.objects.get_or_create(code="SUCCESS", defaults={"name": "Success"})
    QuoteStatus.objects.get_or_create(code="SENT", defaults={"name": "Sent", "sort_order": 30})
    seller, deal = parties["seller"], parties["deal"]
    assert deal.manager_id is None  # the gap's precondition
    quote = Quote.objects.create(deal=deal, version=1, prepared_by=seller, status=QuoteStatus.objects.get(code="SENT"))

    _notify_quote_outcome(quote, type_code="SUCCESS", title="КП одобрено клиентом", message="ok")

    notifs = Notification.objects.filter(user=seller)
    assert notifs.count() == 1
    assert notifs.first().title == "КП одобрено клиентом"
