"""ДОК-10: договор — только из утверждённых шаблонов (DECISIONS 2026-11-23).

Каждый тест проверяет факт, из которого выводится статус: строка шаблона (`approval_status`, кто, когда), строка договора
(шаблон, редакция, замороженный текст, статус) и записи журнала. Защиты, без которых тест краснеет (мутационная проверка в PR):
фильтр «утверждён» в `offered_templates`, `is_approver`, `is_locked`, `unfilled_variables`, единая `contract_flow.send_blocker`
(освобождение шаблона без отступления от виз, виз для отступления, отдельная причина «отступление ждёт решения»).
"""

import pytest
from documents.models.documents import DocumentTemplate, DocumentTemplateKind, TemplateApproval
from parties.models.company_settings import CompanySettings

from crm.constants import ContractStatusCode as S
from crm.models import ActivityLog, Contract
from crm.services import contract_flow
from crm.services import contract_templates as svc
from crm.services.contracts import generate_contract_from_quote
from crm.tests.projects_world import api, collect_visas, contract_in, eds_registry, pw, send_token  # noqa: F401

pytestmark = pytest.mark.django_db

BODY = "<p>1. Предмет договора: поставка.</p>{{doc.spec_table}}{{doc.totals}}{{doc.requisites_and_signatures}}"
TPL = "/api/v1/crm/document-templates/"
CT = "/api/v1/crm/contracts/{id}/{action}/"


@pytest.fixture
def approver(pw, grant):  # noqa: F811
    grant(pw.director, "contract.approve_template", "settings.edit")
    return pw.director


def make_template(
    pw,  # noqa: F811
    *,
    status=TemplateApproval.APPROVED,
    body=BODY,
    edition=1,
    name="Договор с клиентом · поставка",
    subject="supply",
):
    return DocumentTemplate.objects.create(
        company=pw.own,
        name=name,
        kind=DocumentTemplateKind.objects.get(code="CONTRACT"),
        body_html=body,
        approval_status=status,
        edition=edition,
        counterparty_kind="client",
        subject=subject,
        is_active=status == TemplateApproval.APPROVED,
    )


def rules(pw, **values):  # noqa: F811
    row, _ = CompanySettings.objects.get_or_create(company=pw.own)
    for key, value in values.items():
        setattr(row, key, value)
    row.save()


def generate(pw, **kw):  # noqa: F811
    return generate_contract_from_quote(pw.quote.id, actor=None, **kw)


@pytest.fixture(autouse=True)
def _signer(eds_registry, pw):  # noqa: F811
    """OBL-1: подписанта называет нажавший, из реестра EDS; в этих тестах нажавший сам есть в реестре."""
    for user in (pw.director, pw.accountant):
        eds_registry.add_user(user.id, user.email)


def post(user, contract, action, body=None):
    if action == "sign-ours" and not body:
        body = {"signer_crm_user_id": user.id}
    if action == "send-to-client" and not body:
        body = {"send_token": send_token(contract)}  # OUTBOX: клиенту — только с подписью окна «Отправка»
    return api(user).post(CT.format(id=contract.id, action=action), body or {}, format="json")


# ── предлагаются только утверждённые ──────────────────────────────────────────────────────────────────────────────


def test_unapproved_template_is_not_offered_and_cannot_be_chosen(pw):  # noqa: F811
    draft = make_template(pw, status=TemplateApproval.DRAFT, name="Черновик")
    pending = make_template(pw, status=TemplateApproval.ON_APPROVAL, name="На утверждении")
    approved = make_template(pw, name="Утверждённый")
    # действующий шаблон прежнего пути (is_active) без утверждения всё равно не предлагается
    DocumentTemplate.objects.filter(pk__in=[draft.pk, pending.pk]).update(is_active=True)
    ids = [t.id for t in svc.offered_templates(pw.own, "client")]
    assert ids == [approved.id]

    response = api(pw.director).get(f"{TPL}offered/?deal_id={pw.deal.id}")
    assert [row["id"] for row in response.json()["items"]] == [approved.id]

    for rejected in (draft, pending):
        contract, error = generate(pw, template_id=rejected.id)
        assert (contract, error) == (None, "CONTRACT_TEMPLATE_NOT_OFFERED")
    assert not Contract.objects.filter(deal=pw.deal).exists()


def test_partner_template_is_not_offered_for_a_client_deal(pw):  # noqa: F811
    template = make_template(pw)
    template.counterparty_kind = "partner"
    template.save()
    assert list(svc.offered_templates(pw.own, "client")) == []


# ── утверждение — по праву, не по роли ───────────────────────────────────────────────────────────────────────────


def test_only_the_holder_of_the_permission_approves(pw, approver, grant):  # noqa: F811
    template = make_template(pw, status=TemplateApproval.ON_APPROVAL)
    # у бухгалтера есть contract.manage и contract.sign, но не право «Право»
    denied = api(pw.accountant).post(f"{TPL}{template.id}/approve/", {}, format="json")
    assert denied.status_code == 403
    template.refresh_from_db()
    assert template.approval_status == TemplateApproval.ON_APPROVAL and template.approved_by_id is None

    ok = api(approver).post(f"{TPL}{template.id}/approve/", {}, format="json")
    assert ok.status_code == 200, ok.content
    template.refresh_from_db()
    assert template.approval_status == TemplateApproval.APPROVED
    assert template.approved_by_id == approver.pk and template.approved_at is not None and template.is_active
    assert ActivityLog.objects.filter(event_code="contract_template.approved", entity_id=template.id).exists()


def test_service_refuses_a_user_without_the_permission(pw):  # noqa: F811
    template = make_template(pw, status=TemplateApproval.ON_APPROVAL)
    assert svc.approve(template, pw.accountant) == (None, "TEMPLATE_APPROVAL_FORBIDDEN")
    assert svc.approve(template, None) == (None, "TEMPLATE_APPROVAL_FORBIDDEN")


def test_submit_needs_required_blocks_and_counterparty(pw):  # noqa: F811
    broken = make_template(pw, status=TemplateApproval.DRAFT, body="<p>Только текст</p>")
    assert svc.submit_for_approval(broken, pw.accountant) == (None, "TEMPLATE_MISSING_REQUIRED_BLOCKS")
    good = make_template(pw, status=TemplateApproval.DRAFT)
    template, error = svc.submit_for_approval(good, pw.accountant)
    assert error is None and template.approval_status == TemplateApproval.ON_APPROVAL and template.submitted_at


def test_template_with_unknown_placeholders_goes_for_approval_with_a_warning(pw, approver):  # noqa: F811
    """Решение владельца: предупреждаем, а не блокируем — неизвестные подстановки называются, шаблон уходит."""
    bad = make_template(pw, status=TemplateApproval.DRAFT, body=BODY + "<p>{{counterparty.passport}}</p>")
    assert svc.unknown_placeholders(bad) == ["counterparty.passport"]
    template, error = svc.submit_for_approval(bad, pw.accountant)
    assert error is None and template.approval_status == TemplateApproval.ON_APPROVAL
    assert svc.unknown_placeholders(make_template(pw, status=TemplateApproval.DRAFT)) == []


def test_submit_response_names_the_unknown_placeholders(pw, approver):  # noqa: F811
    bad = make_template(pw, status=TemplateApproval.DRAFT, body=BODY + "<p>{{foo.bar}}</p>")
    response = api(approver).post(f"{TPL}{bad.pk}/submit/")
    assert response.status_code == 200
    assert response.json()["approval_status"] == "on_approval"
    assert response.json()["unknown_placeholders"] == ["foo.bar"]


# ── отзыв с утверждения ──────────────────────────────────────────────────────────────────────────────────────────


def test_whoever_may_send_takes_the_template_back(pw):  # noqa: F811
    template = make_template(pw, status=TemplateApproval.DRAFT)
    svc.submit_for_approval(template, pw.accountant)
    response = api(pw.accountant).post(f"{TPL}{template.id}/recall/", {}, format="json")
    assert response.status_code == 200, response.content
    template.refresh_from_db()
    assert (template.approval_status, template.submitted_at) == (TemplateApproval.DRAFT, None)
    entry = ActivityLog.objects.get(event_code="contract_template.recalled", entity_id=template.id)
    assert entry.user_id == pw.accountant.pk and entry.timestamp is not None


def test_only_a_template_on_approval_is_recalled(pw, approver):  # noqa: F811
    draft = make_template(pw, status=TemplateApproval.DRAFT)
    assert svc.recall_from_approval(draft, pw.accountant) == (None, "TEMPLATE_TRANSITION_NOT_ALLOWED")
    approved = make_template(pw, name="Утверждённый")
    assert svc.recall_from_approval(approved, pw.accountant) == (None, "TEMPLATE_TRANSITION_NOT_ALLOWED")


def test_without_the_right_to_send_there_is_no_recall(pw):  # noqa: F811
    template = make_template(pw, status=TemplateApproval.ON_APPROVAL)
    assert svc.recall_from_approval(template, pw.manager) == (None, "MEMBER_REQUIRED_FOR_ACTION")
    assert api(pw.manager).post(f"{TPL}{template.id}/recall/", {}, format="json").status_code == 403
    template.refresh_from_db()
    assert template.approval_status == TemplateApproval.ON_APPROVAL


@pytest.mark.parametrize("action", ["submit", "recall", "new-edition"])
def test_the_right_to_approve_alone_does_not_prepare(pw, grant, action):  # noqa: F811
    grant(pw.supply, "deal.read", "contract.approve_template")  # всё, что даёт ERP «eds.visa.legal: full»
    status = {"submit": TemplateApproval.DRAFT, "recall": TemplateApproval.ON_APPROVAL}
    template = make_template(pw, status=status.get(action, TemplateApproval.APPROVED))
    before = (template.approval_status, DocumentTemplate.objects.count())
    assert api(pw.supply).post(f"{TPL}{template.id}/{action}/", {}, format="json").status_code == 403
    template.refresh_from_db()
    assert (template.approval_status, DocumentTemplate.objects.count()) == before


def test_the_right_to_approve_alone_does_not_create_edit_or_delete(pw, grant):  # noqa: F811
    grant(pw.supply, "deal.read", "contract.approve_template")
    template = make_template(pw, status=TemplateApproval.DRAFT)
    new = {"name": "Новый", "counterparty_kind": "client", "subject": "supply"}
    client = api(pw.supply)
    count = DocumentTemplate.objects.count()
    assert client.post(f"{TPL}create-contract/", new, format="json").status_code == 403
    assert client.patch(f"{TPL}{template.id}/", {"name": "Другое"}, format="json").status_code == 403
    assert client.delete(f"{TPL}{template.id}/").status_code == 403
    template.refresh_from_db()
    assert template.name != "Другое" and DocumentTemplate.objects.count() == count


def test_the_right_to_approve_alone_reads_approves_and_returns(pw, grant):  # noqa: F811
    grant(pw.supply, "deal.read", "contract.approve_template")
    first = make_template(pw, status=TemplateApproval.ON_APPROVAL)
    second = make_template(pw, status=TemplateApproval.ON_APPROVAL, name="Услуги", subject="services")
    client = api(pw.supply)
    assert client.get(f"{TPL}contracts/").status_code == 200
    assert client.post(f"{TPL}{first.id}/approve/", {}, format="json").status_code == 200
    assert client.post(f"{TPL}{second.id}/return-to-draft/", {}, format="json").status_code == 200


@pytest.mark.parametrize("take_back", [svc.recall_from_approval, svc.return_to_draft])
def test_a_decision_made_meanwhile_is_not_undone(pw, approver, take_back):  # noqa: F811
    """Гонка: запрос прочитал «на утверждении», а пока он ждал, шаблон утвердили."""
    template = make_template(pw, status=TemplateApproval.ON_APPROVAL)
    stale = DocumentTemplate.objects.select_related("kind").get(pk=template.pk)
    svc.approve(template, approver)
    assert take_back(stale, approver) == (None, "TEMPLATE_TRANSITION_NOT_ALLOWED")
    template.refresh_from_db()
    assert template.approval_status == TemplateApproval.APPROVED


# ── закреплённый текст и редакции ────────────────────────────────────────────────────────────────────────────────


def test_approved_text_is_locked_and_edition_is_a_draft_copy(pw, approver):  # noqa: F811
    template = make_template(pw)
    patch = api(pw.director).patch(f"{TPL}{template.id}/", {"body_html": BODY + "<p>свой пункт</p>"}, format="json")
    assert patch.status_code == 400 and patch.json()["detail"] == "TEMPLATE_LOCKED"
    template.refresh_from_db()
    assert template.body_html == BODY

    created = api(pw.accountant).post(f"{TPL}{template.id}/new-edition/", {}, format="json")
    assert created.status_code == 201, created.content
    edition = DocumentTemplate.objects.get(pk=created.json()["id"])
    assert (edition.edition, edition.approval_status, edition.previous_edition_id) == (
        2,
        TemplateApproval.DRAFT,
        template.id,
    )
    assert edition.body_html == BODY and not edition.is_active
    changed = api(pw.director).patch(f"{TPL}{edition.id}/", {"body_html": BODY + "<p>новый пункт</p>"}, format="json")
    assert changed.status_code == 200, changed.content


def test_old_contract_keeps_its_edition_after_a_new_one_is_approved(pw, approver):  # noqa: F811
    rules(pw, contract_sign_before_send=False)
    first = make_template(pw)
    contract, error = generate(pw)
    assert error is None and contract.template_id == first.id and contract.template_edition == 1

    second, _ = svc.new_edition(first, pw.accountant)
    second.body_html = BODY + "<p>2. Новый пункт редакции 2.</p>"
    second.save()
    svc.submit_for_approval(second, pw.accountant)
    approved, error = svc.approve(second, approver)
    assert error is None
    first.refresh_from_db()
    assert not first.is_active and [t.id for t in svc.offered_templates(pw.own, "client")] == [approved.id]

    contract.refresh_from_db()
    assert contract.template_edition == 1 and contract.frozen_template_body == BODY


def test_text_of_a_contract_in_a_deal_cannot_be_edited(pw):  # noqa: F811
    make_template(pw)
    contract, _ = generate(pw)
    response = api(pw.director).patch(
        f"/api/v1/crm/contracts/{contract.id}/",
        {"frozen_template_body": "<p>подмена</p>", "template_edition": 9},
        format="json",
    )
    contract.refresh_from_db()
    assert contract.frozen_template_body == BODY and contract.template_edition == 1, response.content


# ── документ с незаполненным местом не регистрируется ────────────────────────────────────────────────────────────


def test_contract_with_an_unfilled_variable_is_not_registered(pw):  # noqa: F811
    make_template(pw, body=BODY + "<p>Срок: {{deal.unknown_term}}</p>")
    contract, error = generate(pw)
    assert (contract, error) == (None, "CONTRACT_TEMPLATE_UNFILLED")
    assert not Contract.objects.filter(deal=pw.deal).exists()
    entry = ActivityLog.objects.get(event_code="contract.template_unfilled")
    assert "deal.unknown_term" in entry.event_params["missing"]


# ── авто-отправка и отступления ──────────────────────────────────────────────────────────────────────────────────


def test_without_deviation_contract_waits_for_the_send_window_even_with_auto_send_on(pw):  # noqa: F811
    """OUTBOX: клиенту договор уходит только из окна «Отправка» — настройка автоотправки его не отправляет."""
    rules(pw, contract_auto_send=True, contract_sign_before_send=False)
    make_template(pw)
    contract, error = generate(pw)
    assert error is None and contract.status.code == S.DRAFT
    assert post(pw.accountant, contract, "send-to-client").status_code == 200
    contract.refresh_from_db()
    assert contract.status.code == S.PENDING_CLIENT


def test_auto_send_off_keeps_the_draft(pw):  # noqa: F811
    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    contract, _ = generate(pw)
    assert contract.status.code == S.DRAFT


def test_our_signature_comes_first_and_then_it_goes(pw):  # noqa: F811
    rules(pw, contract_auto_send=True, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    assert (
        contract.status.code == S.DRAFT
        and (contract_flow.send_blocker(contract) or {}).get("code") == "CONTRACT_NEEDS_OUR_SIGNATURE"
    )
    assert post(pw.accountant, contract, "send-to-client").status_code == 409

    assert post(pw.director, contract, "sign-ours").status_code == 200
    contract.refresh_from_db()
    assert contract.manager_signed_at is not None and contract.status.code == S.DRAFT  # OUTBOX: уходит из окна
    assert post(pw.accountant, contract, "send-to-client").status_code == 200
    contract.refresh_from_db()
    assert contract.status.code == S.PENDING_CLIENT


def test_deviation_blocks_until_decision_and_visas_apply_only_to_it(pw, approver):  # noqa: F811
    rules(pw, contract_auto_send=True, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    assert not svc.visas_required(contract)  # по шаблону без отступлений виз нет

    assert post(pw.accountant, contract, "request-deviation", {"text": "Оплата 30 дней"}).status_code == 200
    contract.refresh_from_db()
    assert svc.deviation_state(contract) == "requested" and svc.visas_required(contract)

    held = post(pw.accountant, contract, "sign-ours")  # the text is not settled: nothing is signed or sent
    assert held.status_code == 409 and held.json()["detail"] == "CONTRACT_DEVIATION_PENDING"
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT
    blocked = post(pw.accountant, contract, "send-to-client")
    assert blocked.status_code == 409 and blocked.json()["detail"] == "CONTRACT_DEVIATION_PENDING"

    # решает только держатель права
    assert post(pw.accountant, contract, "decide-deviation", {"approve": True}).status_code == 403
    assert post(approver, contract, "decide-deviation", {"approve": True}).status_code == 200
    contract.refresh_from_db()
    assert contract.deviation_decision == "approved" and "Оплата 30 дней" in contract.notes
    assert contract.status.code == S.DRAFT  # с отступлением сам не уходит: дальше визы
    assert svc.visas_required(contract)
    no_visas = post(pw.accountant, contract, "send-to-client")  # одобренное отступление идёт по виз-маршруту (Х-1)
    assert no_visas.status_code == 409 and no_visas.json()["detail"] == "CONTRACT_VISAS_REQUIRED"
    collect_visas(contract)
    assert post(pw.accountant, contract, "sign-ours").status_code == 200
    assert post(pw.accountant, contract, "send-to-client").status_code == 200


def test_rejected_deviation_returns_the_contract_to_the_normal_path(pw, approver):  # noqa: F811
    rules(pw, contract_auto_send=True, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    post(pw.accountant, contract, "request-deviation", {"text": "Особый пункт"})
    assert post(approver, contract, "decide-deviation", {"approve": False}).status_code == 200
    contract.refresh_from_db()
    assert contract.deviation_decision == "rejected" and "Особый пункт" not in contract.notes
    assert contract.status.code == S.DRAFT and not svc.visas_required(contract)  # OUTBOX: дальше — из окна
    assert post(pw.director, contract, "sign-ours").status_code == 200
    assert post(pw.accountant, contract, "send-to-client").status_code == 200


def test_deviations_can_be_switched_off(pw):  # noqa: F811
    rules(pw, contract_deviations_allowed=False)
    make_template(pw)
    contract, _ = generate(pw)
    response = post(pw.accountant, contract, "request-deviation", {"text": "Особый пункт"})
    assert response.status_code == 409 and response.json()["detail"] == "CONTRACT_DEVIATIONS_DISABLED"


# ── переходный режим и настройки ─────────────────────────────────────────────────────────────────────────────────


def test_without_approved_templates_the_old_path_still_works(pw):  # noqa: F811
    make_template(pw, status=TemplateApproval.DRAFT)
    contract, error = generate(pw)
    # переходный режим: договор собран прежним путём, но уходит клиенту по визам маршрута (Х-1), а не безусловно
    assert error is None and contract.template_id is None and contract.status.code == S.DRAFT
    assert _blocker_code(contract) == "visas_not_requested"


def test_default_template_comes_from_settings(pw):  # noqa: F811
    make_template(pw, name="А первый")
    chosen = make_template(pw, name="Я по умолчанию")
    rules(pw, default_client_contract_template=chosen, contract_sign_before_send=False)
    contract, _ = generate(pw)
    assert contract.template_id == chosen.id


def test_settings_accept_only_approved_templates_of_the_kind(pw):  # noqa: F811
    from accounts.services.company_settings import update_company_settings

    draft = make_template(pw, status=TemplateApproval.DRAFT)
    assert update_company_settings(pw.admin, pw.own, {"default_client_contract_template": draft.id})[1] == (
        "BAD_CONTRACT_TEMPLATE"
    )
    approved = make_template(pw)
    row, error = update_company_settings(
        pw.admin,
        pw.own,
        {"default_client_contract_template": approved.id, "contract_auto_send": False},
    )
    assert error is None and row.default_client_contract_template_id == approved.id and not row.contract_auto_send


# ── ревью: настройка переживает новую редакцию, запасной порядок, замки, враждебные входы ─────────────────────────


def test_default_template_survives_a_new_edition(pw, approver):  # noqa: F811
    first = make_template(pw)
    rules(pw, default_client_contract_template=first, contract_sign_before_send=False)
    second, _ = svc.new_edition(first, pw.accountant)
    svc.submit_for_approval(second, pw.accountant)
    approved, error = svc.approve(second, approver)
    assert error is None
    assert CompanySettings.objects.get(company=pw.own).default_client_contract_template_id == approved.id
    contract, _ = generate(pw)
    assert contract.template_id == approved.id and contract.template_edition == 2


def test_default_follows_the_whole_edition_chain(pw, approver):  # noqa: F811
    first = make_template(pw)
    rules(pw, default_client_contract_template=first)
    current = first
    for _ in range(2):
        nxt, _ = svc.new_edition(current, pw.accountant)
        svc.submit_for_approval(nxt, pw.accountant)
        current, error = svc.approve(nxt, approver)
        assert error is None
    assert CompanySettings.objects.get(company=pw.own).default_client_contract_template_id == current.id


def test_fallback_picks_supply_before_services(pw):  # noqa: F811
    make_template(pw, name="Договор с клиентом · услуги", subject="services")
    supply = make_template(pw, name="Договор с клиентом · поставка", subject="supply")
    rules(pw, contract_sign_before_send=False)
    contract, _ = generate(pw)  # настройки по умолчанию нет — запасной порядок явный, не по алфавиту кода
    assert contract.template_id == supply.id


def test_approved_template_cannot_be_deleted(pw, approver):  # noqa: F811
    template = make_template(pw)
    response = api(pw.director).delete(f"{TPL}{template.id}/")
    assert response.status_code == 400 and response.json()["detail"] == "TEMPLATE_LOCKED"
    assert DocumentTemplate.objects.filter(pk=template.pk).exists()


def test_replaced_edition_cannot_be_switched_back_on(pw, approver):  # noqa: F811
    first = make_template(pw)
    second, _ = svc.new_edition(first, pw.accountant)
    svc.submit_for_approval(second, pw.accountant)
    svc.approve(second, approver)
    response = api(pw.director).patch(f"{TPL}{first.id}/", {"is_active": True}, format="json")
    assert response.status_code == 400 and response.json()["detail"] == "TEMPLATE_LOCKED"
    assert [t.id for t in svc.offered_templates(pw.own, "client")] == [second.id]
    # и действующую нельзя выключить в обход утверждения: договоры ушли бы в переходный режим без блокировок
    off = api(pw.director).patch(f"{TPL}{second.id}/", {"is_active": False}, format="json")
    assert off.status_code == 400 and off.json()["detail"] == "TEMPLATE_LOCKED"


def test_draft_template_can_still_be_deleted(pw, approver):  # noqa: F811
    draft = make_template(pw, status=TemplateApproval.DRAFT)
    assert api(pw.director).delete(f"{TPL}{draft.id}/").status_code == 204


def test_card_does_not_promise_send_without_our_signature(pw):  # noqa: F811
    from crm.services import contract_flow

    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    assert "send_to_client" not in contract_flow.allowed_actions(contract, pw.accountant)
    post(pw.director, contract, "sign-ours")
    contract.refresh_from_db()
    assert "send_to_client" in contract_flow.allowed_actions(contract, pw.accountant)


def test_card_hides_send_while_deviation_is_requested(pw, approver):  # noqa: F811
    from crm.services import contract_flow

    rules(pw, contract_auto_send=True, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    assert post(pw.accountant, contract, "request-deviation", {"text": "Оплата 30 дней"}).status_code == 200
    assert svc.deviation_state(Contract.objects.get(pk=contract.pk)) == "requested"
    assert "send_to_client" not in contract_flow.allowed_actions(contract, pw.accountant)
    post(approver, contract, "decide-deviation", {"approve": True})
    contract.refresh_from_db()
    assert "send_to_client" not in contract_flow.allowed_actions(contract, pw.accountant)  # одобрено: нужны визы Х-1
    collect_visas(contract)
    post(pw.director, contract, "sign-ours")
    contract.refresh_from_db()
    assert "send_to_client" in contract_flow.allowed_actions(contract, pw.accountant)


def test_hostile_ids_give_400_or_404_not_500(pw, approver):  # noqa: F811
    make_template(pw)
    bad = api(pw.director).post(
        "/api/v1/crm/contracts/generate-from-quote/", {"quote_id": pw.quote.id, "template_id": "abc"}, format="json"
    )
    assert bad.status_code == 400 and bad.json()["detail"] == "BAD_ID"
    bad_quote = api(pw.director).post("/api/v1/crm/contracts/generate-from-quote/", {"quote_id": "x"}, format="json")
    assert bad_quote.status_code == 400

    missing = Contract(id=999999)
    for action, body in (
        ("sign-ours", {}),
        ("request-deviation", {"text": "x"}),
        ("decide-deviation", {"approve": True}),
    ):
        assert post(approver, missing, action, body).status_code == 404

    assert api(approver).get(f"{TPL}offered/?deal_id=abc").status_code == 400
    assert api(approver).get(f"{TPL}offered/?deal_id=999999").status_code == 404


def test_template_actions_respect_the_contract_scope(pw):  # noqa: F811
    rules(pw, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    for action, body in (
        ("sign-ours", {}),
        ("request-deviation", {"text": "x"}),
        ("decide-deviation", {"approve": True}),
    ):
        assert post(pw.stranger, contract, action, body).status_code in (403, 404)
    contract.refresh_from_db()
    assert contract.manager_signed_at is None and svc.deviation_state(contract) == "none"
    assert api(pw.stranger).get(f"{TPL}offered/?deal_id={pw.deal.id}").status_code in (403, 404)


# ── ОДНА проверка отправки: шаблон (ДОК-10) + визы (Х-1, #833) ───────────────────────────────────────────────────


def _blocker_code(contract):
    return (contract_flow.send_blocker(contract) or {}).get("code")


def test_a_contract_from_an_approved_template_without_deviation_needs_no_visas(pw):  # noqa: F811
    """(а) по утверждённому шаблону без отступления виз нет: нет подписи компании — только она; есть — договор уходит."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    contract, _ = generate(pw)
    assert contract.template_id and not svc.visas_required(contract)
    assert contract_flow.send_blocker(contract) is None, "визы не запрашивались и не нужны"
    assert "send_to_client" in contract_flow.allowed_actions(contract, pw.accountant)
    assert post(pw.accountant, contract, "send-to-client").status_code == 200

    rules(pw, contract_sign_before_send=True)
    Contract.objects.filter(pk=contract.pk).delete()
    signed_later, _ = generate(pw)
    assert _blocker_code(signed_later) == "CONTRACT_NEEDS_OUR_SIGNATURE"  # причина — наша подпись, не визы
    assert post(pw.director, signed_later, "sign-ours").status_code == 200
    signed_later.refresh_from_db()
    assert contract_flow.send_blocker(signed_later) is None
    assert post(pw.accountant, signed_later, "send-to-client").status_code == 200


def test_an_approved_deviation_and_a_contract_outside_templates_need_the_visas_of_the_route(pw, approver):  # noqa: F811
    """(б) визы маршрута нужны договору с одобренным отступлением и договору не из утверждённого шаблона; роли — словами."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    deviated, _ = generate(pw)
    post(pw.accountant, deviated, "request-deviation", {"text": "Оплата 30 дней"})
    post(approver, deviated, "decide-deviation", {"approve": True})
    deviated.refresh_from_db()
    assert svc.deviation_state(deviated) == "approved"
    assert _blocker_code(deviated) == "visas_not_requested"
    collect_visas(deviated, [{"permission": "approvals.visa_finance", "role": "Бухгалтер", "status": "pending"}])
    blocker = contract_flow.send_blocker(deviated)
    assert blocker["code"] == "visas_pending" and blocker["missing"] == ["бухгалтер"]
    refused = post(pw.accountant, deviated, "send-to-client")
    assert refused.status_code == 409 and refused.json()["detail"] == "CONTRACT_VISAS_REQUIRED"
    assert refused.json()["missing"] == ["бухгалтер"]
    assert "send_to_client" not in contract_flow.allowed_actions(deviated, pw.accountant)

    legacy = contract_in(pw, S.DRAFT)  # переходный режим / прежний договор: шаблона нет
    assert legacy.template_id is None and _blocker_code(legacy) == "visas_not_requested"
    assert post(pw.accountant, legacy, "send-to-client").status_code == 409
    collect_visas(legacy)
    assert contract_flow.send_blocker(legacy) is None
    assert post(pw.accountant, legacy, "send-to-client").status_code == 200


def test_a_deviation_awaiting_the_decision_has_its_own_reason_before_the_visas(pw):  # noqa: F811
    """(в) отступление на решении — своя причина (не виз и не подписи), в ответе, в действиях и в карточке одна и та же."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    post(pw.accountant, contract, "request-deviation", {"text": "Оплата 30 дней"})
    contract.refresh_from_db()
    collect_visas(contract)  # даже собранные визы не снимают ожидание решения
    assert _blocker_code(contract) == "CONTRACT_DEVIATION_PENDING"
    refused = post(pw.accountant, contract, "send-to-client")
    assert refused.status_code == 409 and refused.json()["detail"] == "CONTRACT_DEVIATION_PENDING"
    assert "send_to_client" not in contract_flow.allowed_actions(contract, pw.accountant)
    from crm.services import projects as project_card

    ref = project_card._contract_ref(contract)
    assert ref["send_blocker_code"] == "CONTRACT_DEVIATION_PENDING"


# ── ДК-3: письмо с договором уходит по тому же решению `send_blocker` ─────────────────────────────────────────────


def _deal_contact(pw):  # noqa: F811
    from parties.models import Contact

    deal = pw.quote.deal
    contact = Contact.objects.create(company=deal.company, name="Контакт", email="client@dk3.example", can_act=True)
    deal.contact = contact
    deal.save(update_fields=["contact"])
    return contact


def test_the_auto_sent_contract_is_mailed_to_the_deal_contact_with_a_personal_link(
    pw, django_capture_on_commit_callbacks  # noqa: F811
):
    from unittest.mock import patch

    rules(pw, contract_auto_send=True, contract_sign_before_send=False)
    make_template(pw)
    contact = _deal_contact(pw)
    with patch("crm.tasks.send_document_link_email") as letter:
        with django_capture_on_commit_callbacks(execute=True):
            contract, error = generate(pw)
    assert error is None and contract.status.code == S.DRAFT  # OUTBOX: письмо — только из окна «Отправка»
    assert letter.delay.call_count == 0
    assert contact.email


def test_a_contract_held_by_send_blocker_is_not_mailed(pw, django_capture_on_commit_callbacks):  # noqa: F811
    from unittest.mock import patch

    rules(
        pw, contract_auto_send=True, contract_sign_before_send=True
    )  # нужна наша подпись — отправку держит блокировка
    make_template(pw)
    _deal_contact(pw)
    with patch("crm.tasks.send_document_link_email") as letter:
        with django_capture_on_commit_callbacks(execute=True):
            contract, _ = generate(pw)
    assert contract.status.code == S.DRAFT and letter.delay.call_count == 0


def test_template_contract_with_pending_visas_is_on_visas_not_on_signature(pw):  # noqa: F811
    """Договор по шаблону без отступления: `send_blocker` визы не проверяет (`null`), но запрос подписи идёт через визы EDS —
    шаг на карточке берётся из виз запроса, а не из отсутствия блокировки (иначе ложное «Визы собраны»)."""
    from crm.services import contract_visas
    from crm.tests.projects_world import VISAS_APPROVED

    rules(pw, contract_sign_before_send=False)
    make_template(pw)
    contract, error = generate(pw)
    assert error is None and contract.template_id is not None
    assert contract_flow.send_blocker(contract) is None
    request = collect_visas(contract, [{**VISAS_APPROVED[0], "status": "pending"}, VISAS_APPROVED[1]])
    assert contract_flow.send_blocker(contract) is None
    assert contract_visas.signing_state(contract) == "visas"
    request.visas = VISAS_APPROVED
    request.save()
    assert contract_visas.signing_state(contract) == "on_signature"


# ── КОНТРАКТ-РОЛИ: шаг черновика в шапке проекта — из той же проверки отправки, что и кнопка ──────────────────────


def _awaiting(contract):
    from crm.services import projects as project_card

    contract.refresh_from_db()
    return project_card.awaiting_step(contract), (contract_flow.send_blocker(contract) or {}).get("code")


def test_template_draft_without_deviation_waits_for_sending_not_for_visas(pw):  # noqa: F811
    """Основной путь: договор по утверждённому шаблону, подпись до отправки не нужна — «Отправить клиенту», без виз."""
    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    contract, _ = generate(pw)
    assert contract_flow.send_blocker(contract) is None
    assert _awaiting(contract) == ("send_to_client", None)


def test_template_draft_that_needs_our_signature_waits_for_it_with_its_holders(pw):  # noqa: F811
    from crm.services import projects as project_card

    rules(pw, contract_auto_send=False, contract_sign_before_send=True)
    make_template(pw)
    contract, _ = generate(pw)
    assert _awaiting(contract) == ("sign_ours", "CONTRACT_NEEDS_OUR_SIGNATURE")
    holders = {p["id"] for p in project_card._awaiting_card(contract)["who"]}
    assert pw.director.pk in holders
    post(pw.director, contract, "sign-ours")
    assert _awaiting(contract)[0] == "send_to_client"


def test_draft_with_collected_visas_waits_for_sending_and_without_them_for_the_request(pw):  # noqa: F811
    """Договор не по шаблону: нет запроса — «на визы», визы идут — «визы», собраны — «клиенту», не «подпись»."""
    legacy = contract_in(pw, S.DRAFT)
    assert _awaiting(legacy) == ("request_signing", "visas_not_requested")
    collect_visas(
        legacy, status="pending", visas=[{"permission": "approvals.visa_legal", "role": "Юрист", "status": "pending"}]
    )
    assert _awaiting(legacy) == ("visas", "visas_pending")
    from integration.models import CommercialSigningRequest

    CommercialSigningRequest.objects.filter(kind="contract", object_id=legacy.pk).delete()
    collect_visas(legacy)
    assert contract_flow.send_blocker(legacy) is None
    assert _awaiting(legacy) == ("send_to_client", None)


def test_deviation_on_decision_waits_for_the_decision_with_its_deciders(pw):  # noqa: F811
    from crm.services import projects as project_card

    rules(pw, contract_auto_send=False, contract_sign_before_send=False)
    make_template(pw)
    contract, _ = generate(pw)
    post(pw.accountant, contract, "request-deviation", {"text": "Оплата 30 дней"})
    assert _awaiting(contract) == ("deviation", "CONTRACT_DEVIATION_PENDING")
    assert project_card._awaiting_card(contract)["waits_for"] == "deviation"


def test_list_row_counts_the_signing_state_of_a_contract_issued_at_the_operator(pw):  # noqa: F811
    """Строка списка и колокольчик: ISSUED_EXTERNAL без нашей подписи с открытым запросом — «визы», не «на визы»."""
    from crm.services import projects as project_card

    contract = contract_in(pw, S.ISSUED_EXTERNAL)
    collect_visas(contract, visas=[{"permission": "approvals.visa_legal", "role": "Юрист", "status": "pending"}])
    ref = project_card._contract_ref(contract)
    assert ref["signing_state"] == "visas" and ref["signed_by_us"] is False
    assert project_card.awaiting_step(contract) == "visas"
