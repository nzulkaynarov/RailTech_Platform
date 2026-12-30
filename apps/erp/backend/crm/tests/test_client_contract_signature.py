"""CONTRACT-SIGN-1: a contract that waits for the client's move is named on the Cabinet home page and in the bell.

Both sides of the path are covered: what the client is asked to do in every contract state, which notices appear, and
that nothing is left once the contract is finished. No e-mail or messenger notice is ever queued for these kinds.
"""

from unittest.mock import patch

import pytest
from django.utils import timezone
from integration.models import CrmClientMapping, CrmUserMapping
from parties.models import Contact
from portal import projections
from portal.models import NoticeChannel, PortalNotice
from portal.serializers import ContractSerializer
from portal.services import notices
from portal.services.home import build_home
from portal.tests.conftest import join_own_company
from sales.models import ContractRemark

from crm.constants import ContractStatusCode as S
from crm.models import ActivityLog
from crm.services import contract_flow
from crm.services.contracts import sign_contract_by_client
from crm.tests.projects_world import api, contract_in, pw, scan  # noqa: F401
from crm.tests.test_permission_guards import _make_user

pytestmark = pytest.mark.django_db

MODULES = ["contracts", "catalog_requests"]
KINDS = ("contract_sent", "contract_your_signature", "contract_signed")


@pytest.fixture
def contact(pw):  # noqa: F811
    return Contact.objects.create(
        company=pw.client, name="Client Person", can_act=True, email="c@client.test", invited_at=timezone.now()
    )


def home(pw, contact):  # noqa: F811
    return build_home(pw.client, contact, MODULES)


def actions(pw, contact):  # noqa: F811
    return [(a["kind"], a["id"]) for a in home(pw, contact)["actions"]]


def bell(contact):
    return sorted(PortalNotice.objects.filter(contact=contact, kind__in=KINDS).values_list("kind", flat=True))


def _client_agreed(pw, contract):  # noqa: F811
    _, error = contract_flow.apply_transition(
        contract.pk, "client_agreed", pw.accountant, channel="phone", counterparty_person="Client Person"
    )
    assert error is None, error


def test_bell_kinds_never_leave_the_cabinet():
    for code in KINDS:
        kind = notices.KINDS[code]
        assert (kind.important, kind.bot_sends, kind.module) == (False, False, "contracts")


def test_edition_to_agree_is_an_action(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    assert ("contract_accept", contract.pk) in actions(pw, contact)


def test_contract_signed_by_us_waits_for_the_client_signature(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    assert actions(pw, contact) == [("contract_sign", contract.pk)]


def test_agreed_contract_without_our_signature_asks_nothing(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    assert actions(pw, contact) == []
    assert contract.manager_signed_at is None


@pytest.mark.parametrize("code", [S.SIGNED, S.CANCELLED, S.REJECTED, S.DRAFT])
def test_finished_or_hidden_contract_is_not_an_action(pw, contact, code):  # noqa: F811
    contract_in(pw, code, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    assert actions(pw, contact) == []


def test_contact_without_right_to_act_gets_no_signature_action(pw, contact):  # noqa: F811
    contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    contact.can_act = False
    contact.save(update_fields=["can_act"])
    assert actions(pw, contact) == []


def test_agreement_after_our_signature_rings_the_bell(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT, manager_signed_at=timezone.now())
    _client_agreed(pw, contract)
    assert bell(contact) == ["contract_your_signature"]
    row = PortalNotice.objects.get(contact=contact, kind="contract_your_signature")
    assert row.link == f"/contracts?focus={contract.pk}" and row.channel == NoticeChannel.CABINET


def test_agreement_without_our_signature_does_not_ask_the_client_to_sign(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    _, error = sign_contract_by_client(contract.pk, portal_contact=contact)
    assert error is None, error
    assert bell(contact) == []


def test_our_signature_from_eds_rings_the_bell_once(pw, contact):  # noqa: F811
    from crm.tests.test_contract_visas import _director_signs, collect_visas

    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    collect_visas(contract)
    with patch("crm.services.contracts._render_contract_pdf"):
        assert _director_signs(contract).applied
        _director_signs(contract)
    assert bell(contact) == ["contract_your_signature"]


def test_sending_to_the_client_rings_the_bell(pw, contact):  # noqa: F811
    from crm.tests.test_contract_visas import _send, collect_visas

    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    assert _send(pw.accountant, contract).status_code == 200
    assert bell(contact) == ["contract_sent"]


def test_signed_by_both_rings_the_bell_and_ends_the_actions(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    _, error = contract_flow.apply_transition(contract.pk, "attach_scan", pw.accountant, scan=scan())
    assert error is None, error
    assert bell(contact) == ["contract_signed"]
    assert ("contract_sign", contract.pk) not in actions(pw, contact)


def _owns_the_client(pw, user):  # noqa: F811
    CrmUserMapping.objects.update_or_create(user=user, defaults={"crm_user_id": user.pk + 9000})
    CrmClientMapping.objects.update_or_create(
        company=pw.client, defaults={"crm_client_id": 77, "owner_crm_user_id": user.pk + 9000}
    )


def test_contract_card_names_the_wait_and_the_person_to_hand_it_to(pw, contact):  # noqa: F811
    from portal.serializers import ContractSerializer

    pw.manager.first_name, pw.manager.last_name = "Lead", "Manager"
    pw.manager.save(update_fields=["first_name", "last_name"])
    _owns_the_client(pw, pw.manager)
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    data = ContractSerializer(contract).data
    assert (data["awaits_client_signature"], data["handover_contact"]) == (False, None)

    contract.manager_signed_at = timezone.now()
    data = ContractSerializer(contract).data
    assert data["awaits_client_signature"] is True and data["handover_contact"]["name"] == "Lead Manager"


@pytest.mark.parametrize("path", ["contracts", "quotes"])
def test_signing_card_names_the_client(pw, path):  # noqa: F811
    from crm.tests.projects_world import api

    document = contract_in(pw, S.DRAFT) if path == "contracts" else pw.quote
    response = api(pw.director).get(f"/api/v1/crm/{path}/{document.pk}/signing-card/")
    assert response.status_code == 200, response.content
    assert response.json()["client_name"] == pw.client.name
    assert api(pw.stranger).get(f"/api/v1/crm/{path}/{document.pk}/signing-card/").status_code == 404


def test_contract_with_open_remarks_waits_for_us_in_the_row_and_on_the_home_page(pw, contact):  # noqa: F811
    """SIGN-NEXT-1: one fact for the row, the section counter and «Что от вас нужно»."""
    contract = contract_in(pw, S.PENDING_CLIENT)
    assert projections.contract_awaits_client_acceptance(contract) is True
    ContractRemark.objects.create(contract=contract, comment="Change the term")
    assert projections.contract_awaits_client_acceptance(contract) is False
    assert ContractSerializer(contract, context={"can_act": True}).data["awaits_client_acceptance"] is False
    assert ("contract_accept", contract.pk) not in actions(pw, contact)
    assert [(w["kind"], w["step"]) for w in home(pw, contact)["in_progress"] if w["kind"] == "contract"] == [
        ("contract", "contract_remark")
    ]


def test_your_manager_is_one_person_on_the_home_page_and_in_the_contract_row(pw, contact):  # noqa: F811
    """SIGN-NEXT-1: the client's responsible in CRM, not whoever leads the project."""
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    owner = _make_user("owner@seller.test")
    owner.first_name, owner.last_name = "Olim", "Owner"
    owner.save(update_fields=["first_name", "last_name"])
    join_own_company(owner, pw.own)
    _owns_the_client(pw, owner)
    row = ContractSerializer(contract, context={"can_act": True}).data
    assert home(pw, contact)["contact"]["name"] == row["handover_contact"]["name"] == "Olim Owner"


# ── OUT-A2: «Клиенту уйдёт» до действия, после которого в Кабинете появится отметка, и запись в журнале ──────────────


def _receives(pw, user=None):  # noqa: F811
    response = api(user or pw.accountant).get(f"/api/v1/crm/projects/{pw.deal.id}/")
    assert response.status_code == 200, response.content
    return response.json()["client_receives"]


def _told(receives_key):
    return sorted(row["name"] for row in receives_key["recipients"])


def _rung(kind):
    return sorted(n.contact.name for n in PortalNotice.objects.filter(kind=kind))


def _journal_titles():
    return [row.action for row in ActivityLog.objects.filter(event_code="project.client_message_sent").order_by("id")]


def test_client_agreement_after_our_signature_is_announced_before_and_journaled_after(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT, manager_signed_at=timezone.now())
    shown = _receives(pw)["client_agreed"]
    assert shown["code"] == "contract_your_signature" and contact.name in _told(shown)
    assert all(row["channels"] == ["cabinet"] for row in shown["recipients"]) and not _journal_titles()
    _client_agreed(pw, contract)
    assert set(_told(shown)) <= set(_rung("contract_your_signature"))  # колокольчик шире: неприглашённый его не увидит
    [line] = _journal_titles()
    assert line.startswith(f"Клиенту в Кабинет ушло «{shown['title']}» — ") and contact.name in line


def test_no_client_agreement_line_without_our_signature(pw, contact):  # noqa: F811
    contract_in(pw, S.PENDING_CLIENT)
    assert _receives(pw)["client_agreed"] is None


def test_sending_to_signature_warns_that_the_client_will_be_asked_to_sign(pw, contact):  # noqa: F811
    contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    shown = _receives(pw, pw.director)["request_signing"]
    assert shown is not None and shown["code"] == "contract_your_signature" and contact.name in _told(shown)


def test_recording_the_signed_original_is_announced_before_and_journaled_after(pw, contact):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    shown = _receives(pw)["record_original"]
    assert shown["code"] == "contract_signed" and contact.name in _told(shown)
    assert not PortalNotice.objects.filter(kind="contract_signed").exists()
    _, error = contract_flow.apply_transition(contract.pk, "attach_scan", pw.accountant, scan=scan())
    assert error is None, error
    assert set(_told(shown)) <= set(_rung("contract_signed"))  # колокольчик шире: неприглашённый его не увидит
    [line] = _journal_titles()
    assert line.startswith(f"Клиенту в Кабинет ушло «{shown['title']}» — ") and contact.name in line


# ── журнал не ломает действие ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def crowd(pw, contact):  # noqa: F811
    """Двенадцать приглашённых с длинными именами: строка журнала заведомо длиннее поля."""
    return [
        Contact.objects.create(
            company=pw.client,
            name=f"Contact Person Number {n:02d} With A Very Long Family Name",
            email=f"p{n}@client.test",
            invited_at=timezone.now(),
        )
        for n in range(12)
    ]


def _full_journal(kind, crowd):
    entry = ActivityLog.objects.get(event_code="project.client_message_sent", event_params__kind=kind)
    assert len(entry.action) == ActivityLog._meta.get_field("action").max_length
    assert {c.name for c in crowd} <= set(entry.event_params["names"])


def test_a_long_recipient_list_does_not_lose_the_client_agreement(pw, crowd):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT, manager_signed_at=timezone.now())
    response = api(pw.accountant).post(
        f"/api/v1/crm/contracts/{contract.id}/client-agreed/",
        {"channel": "phone", "counterparty_person": "Client Person"},
        format="json",
    )
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.status.code == S.PENDING_MANAGER and contract.client_signed_at
    _full_journal("contract_your_signature", crowd)


def test_a_long_recipient_list_does_not_break_recording_the_original(pw, crowd):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now(), manager_signed_at=timezone.now())
    _, error = contract_flow.apply_transition(contract.pk, "attach_scan", pw.accountant, scan=scan())
    assert error is None, error
    contract.refresh_from_db()
    assert contract.status.code == S.SIGNED and contract.signed_file
    _full_journal("contract_signed", crowd)


def test_a_long_recipient_list_does_not_lose_our_signature(pw, crowd):  # noqa: F811
    from crm.tests.test_contract_visas import _director_signs, collect_visas

    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    collect_visas(contract)
    with patch("crm.services.contracts._render_contract_pdf"):
        assert _director_signs(contract).applied
    contract.refresh_from_db()
    assert contract.manager_signed_at
    _full_journal("contract_your_signature", crowd)


# ── обычный путь: «На подпись» на черновике, подписант жмёт последним ──────────────────────────────────────────────────


def _window(pw, contract):  # noqa: F811
    response = api(pw.director).get(f"/api/v1/crm/contracts/{contract.id}/signing-card/")
    assert response.status_code == 200, response.content
    return response.json()["client_receives"]


def test_the_usual_route_names_the_mark_to_the_person_whose_click_sends_it(pw, contact):  # noqa: F811
    from crm.tests.test_contract_visas import _director_signs, _send, collect_visas

    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)  # «На подпись» нажали на черновике: круг открыт
    assert _receives(pw)["request_signing"]["code"] == "contract_your_signature"
    assert _window(pw, contract) is None  # клиент ещё не видел договор: подпись сейчас ему ничего не пошлёт

    assert _send(pw.accountant, contract).status_code == 200
    assert _receives(pw)["request_signing"] is not None and _window(pw, contract) is None

    _client_agreed(pw, contract)
    assert bell(contact) == ["contract_sent"]
    shown = _window(pw, contract)
    assert shown["code"] == "contract_your_signature" and contact.name in _told(shown)
    assert _receives(pw)["request_signing"] is not None

    with patch("crm.services.contracts._render_contract_pdf"):
        assert _director_signs(contract).applied
    assert bell(contact) == ["contract_sent", "contract_your_signature"]
    assert set(_told(shown)) <= set(_rung("contract_your_signature"))  # колокольчик шире: неприглашённый его не увидит
    assert any(line.startswith(f"Клиенту в Кабинет ушло «{shown['title']}»") for line in _journal_titles())
    assert _window(pw, contract) is None and _receives(pw)["request_signing"] is None


def test_the_mark_is_not_promised_to_a_contact_never_invited(pw, contact):  # noqa: F811
    stranger = Contact.objects.create(company=pw.client, name="Never Invited", email="n@client.test")
    contract = contract_in(pw, S.PENDING_CLIENT, manager_signed_at=timezone.now())
    shown = _receives(pw)["client_agreed"]
    assert contact.name in _told(shown) and stranger.name not in _told(shown)
    _client_agreed(pw, contract)
    [line] = _journal_titles()
    assert contact.name in line and stranger.name not in line


def test_nobody_invited_means_nobody_is_named(pw):  # noqa: F811
    pw.client.contacts.update(invited_at=None, last_login_at=None)
    Contact.objects.create(company=pw.client, name="Never Invited", email="n@client.test")
    contract = contract_in(pw, S.PENDING_CLIENT, manager_signed_at=timezone.now())
    shown = _receives(pw)["client_agreed"]
    assert shown["recipients"] == [] and shown["reaches_nobody"] is True
    _client_agreed(pw, contract)
    assert not _journal_titles()
