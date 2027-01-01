"""Статусы договора вместо подписи кликом (D2-5, SPEC-v3 §2.4): допустимые и недопустимые переходы, права, объект, скан, события.

Покрыто:
* вся цепочка Проект → На согласовании → Согласован клиентом → Выставлен у оператора → Подписан (скан) → сделка `CLOSED_WON`;
* таблица недопустимых переходов: любое действие из любого статуса, где оно не разрешено, — 409 `CONTRACT_TRANSITION_NOT_ALLOWED`;
* права домена: прямой вызов без `contract.manage` / `contract.sign` — 403 `ROLE_NOT_PERMITTED`; менеджер и снабженец не действуют;
  посторонний (участник компании клиента) — 403, чужого договора не видит;
* скан: PDF и изображения, сигнатура байтов, лимит, пустой файл; договор остаётся «Выставлен у оператора» при отказе;
* журнал (кто, когда, причина) и событие `contract.status_changed` по схеме контракта в той же транзакции.
"""

import pytest
from django.db import transaction
from django.utils import timezone
from integration.tests import bus_support

from core.tests.rights import grant_all_rights
from crm import services as crm_services
from crm.constants import ContractStatusCode as S
from crm.constants import DealStageCode
from crm.models import ActivityLog, Contract, Deal
from crm.services import contract_flow
from crm.tests.projects_world import PDF, PNG, api, collect_visas, contract_in, pw, scan, send_token  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _admin_signs(pw):  # noqa: F811
    """The administrator of these tests holds the signature right too; without it he only passes the screen."""
    grant_all_rights(pw.admin, pw.own)


URL = "/api/v1/crm/contracts/{id}/{action}/"

# (действие, URL-имя, тело, разрешённые статусы)
CASES = [
    # OUT-D: у клиента на согласовании — повтор отправки без смены статуса
    ("send_to_client", "send-to-client", {}, {S.DRAFT, S.PENDING_CLIENT}),
    # A2 волны 18a: согласие клиента записывает сотрудник — с каналом и лицом со стороны клиента.
    ("client_agreed", "client-agreed", {"channel": "email", "counterparty_person": "Каримов А."}, {S.PENDING_CLIENT}),
    (
        "reject",
        "reject",
        {"reason": "Не устраивает срок оплаты"},
        {S.PENDING_CLIENT, S.PENDING_MANAGER, S.ISSUED_EXTERNAL},
    ),
    ("revise", "revise", {}, {S.REJECTED}),
    ("mark_issued", "mark-issued", {"note": "Didox"}, {S.PENDING_MANAGER}),
]
AGREED = CASES[1][2]
ALL = [S.DRAFT, S.PENDING_CLIENT, S.PENDING_MANAGER, S.ISSUED_EXTERNAL, S.SIGNED, S.REJECTED, S.CANCELLED]


def _post(user, contract, action, body=None, **kw):
    if action == "send-to-client" and not body:
        body = {"send_token": send_token(contract)}  # OUTBOX: клиенту — только с подписью окна «Отправка»
    return api(user).post(URL.format(id=contract.id, action=action), body or {}, format=kw.pop("format", "json"))


def _ours(pw, status, **fields):  # noqa: F811
    """Договор, который наша сторона уже подписала (`manager_signed_at`): без этого «подписан» и скан отклоняются."""
    return contract_in(pw, status, manager_signed_at=timezone.now(), **fields)


def _status(contract) -> str:
    contract.refresh_from_db()
    return contract.status.code


def test_full_chain_from_project_to_signed_scan(pw):  # noqa: F811
    contract = contract_in(pw, S.DRAFT)
    assert contract_flow.contract_v3_status(contract) == "project" and not contract_flow.contract_sent_to_client(
        contract
    )
    collect_visas(contract)  # Х-1: до виз договор клиенту не уходит

    assert _post(pw.accountant, contract, "send-to-client").status_code == 200
    assert _status(contract) == S.PENDING_CLIENT
    assert _post(pw.accountant, contract, "client-agreed", AGREED).status_code == 200
    assert _status(contract) == S.PENDING_MANAGER and contract.client_signed_at is not None
    assert _post(pw.accountant, contract, "mark-issued", {"note": "Didox, № 77"}).status_code == 200
    assert _status(contract) == S.ISSUED_EXTERNAL
    contract.manager_signed_at = timezone.now()  # подпись уполномоченного из EDS
    contract.save(update_fields=["manager_signed_at"])

    response = _post(pw.accountant, contract, "attach-scan", {"file": scan()}, format="multipart")
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.status.code == S.SIGNED and contract.signed_file and contract.is_fully_signed
    assert (
        Deal.objects.get(pk=pw.deal.pk).stage.code == DealStageCode.CLOSED_WON
    ), "договор подписан — сделка закрыта как выигранная"


def test_journal_and_events_follow_every_transition(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER, client_signed_at=pw.deal.created_at)
    _post(pw.accountant, contract, "mark-issued", {"note": "Didox, № 77"})
    entry = ActivityLog.objects.get(event_code="contract.issued_external")
    assert entry.user_id == pw.accountant.pk and entry.entity_type == "contract" and entry.entity_id == contract.id
    assert entry.event_params["note"] == "Didox, № 77" and entry.deal_id == pw.deal.pk

    event = bus_support.only("contract.status_changed")
    bus_support.assert_matches_contract(event)
    assert event["data"]["payload"] == {
        "erp_contract_id": contract.id,
        "number": contract.number,
        "status": "issued_at_operator",
        "sent_to_client": True,
        "amount": "5000000.00",
        "currency": "UZS",
    }
    assert event["data"]["actor"]["type"] == "staff"


def test_reject_needs_a_reason_and_revise_returns_the_draft(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    assert _post(pw.accountant, contract, "reject").json() == {"detail": "REASON_REQUIRED"}
    assert _post(pw.accountant, contract, "reject", {"reason": "  "}).status_code == 400
    assert _status(contract) == S.PENDING_CLIENT
    assert _post(pw.accountant, contract, "reject", {"reason": "Неустойка слишком большая"}).status_code == 200
    assert _status(contract) == S.REJECTED
    assert ActivityLog.objects.get(event_code="contract.rejected").reason == "Неустойка слишком большая"
    assert (
        bus_support.published("contract.status_changed")[-1]["data"]["payload"]["reason"] == "Неустойка слишком большая"
    )

    assert _post(pw.accountant, contract, "revise").status_code == 200
    contract.refresh_from_db()
    assert (
        contract.status.code == S.DRAFT and contract.client_signed_at is None
    ), "новая редакция — согласие клиента сброшено"


@pytest.mark.parametrize(("action", "slug", "body", "allowed"), CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("status", ALL)
def test_transition_only_from_allowed_statuses(pw, action, slug, body, allowed, status):  # noqa: F811
    contract = contract_in(pw, status)
    if action == "send_to_client":
        collect_visas(contract)  # Х-1: здесь проверяется статус, а не визы
    response = _post(pw.accountant, contract, slug, body)
    if status in allowed:
        assert response.status_code == 200, response.content
    else:
        assert response.status_code == 409 and response.json() == {"detail": "CONTRACT_TRANSITION_NOT_ALLOWED"}
        assert _status(contract) == status, "недопустимый переход не меняет договор"
        assert not bus_support.published("contract.status_changed")


@pytest.mark.parametrize("status", [s for s in ALL if s not in (S.ISSUED_EXTERNAL, S.PENDING_MANAGER)])
def test_scan_only_from_waiting_for_signature(pw, status):  # noqa: F811
    contract = contract_in(pw, status)
    response = _post(pw.accountant, contract, "attach-scan", {"file": scan()}, format="multipart")
    assert response.status_code == 409
    contract.refresh_from_db()
    assert contract.status.code == status and not contract.signed_file


def test_signed_contract_is_final(pw):  # noqa: F811
    contract = contract_in(pw, S.SIGNED)
    for _action, slug, body, _ in CASES:
        assert _post(pw.director, contract, slug, body).status_code == 409
    assert _post(pw.director, contract, "attach-scan", {"file": scan()}, format="multipart").status_code == 409


@pytest.mark.parametrize(
    ("name", "content", "content_type", "ok"),
    [
        ("scan.pdf", PDF, "application/pdf", True),
        ("scan.png", PNG, "image/png", True),
        ("scan.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 16, "image/jpeg", True),
        ("fake.pdf", b"MZ\x90\x00 not a pdf", "application/pdf", False),  # сигнатура не совпала с расширением
        ("scan.png", PDF, "image/png", False),
        ("virus.exe", b"MZ\x90\x00", "application/octet-stream", False),
        ("scan.svg", b"<svg onload='x'/>", "image/svg+xml", False),
        ("scan.pdf", PDF, "text/html", False),  # заявленный тип не из списка
        ("empty.pdf", b"", "application/pdf", False),
    ],
)
def test_scan_is_checked_by_signature_and_type(pw, name, content, content_type, ok):  # noqa: F811
    contract = _ours(pw, S.ISSUED_EXTERNAL)
    response = _post(
        pw.accountant, contract, "attach-scan", {"file": scan(name, content, content_type)}, format="multipart"
    )
    if ok:
        assert response.status_code == 200, response.content
        assert _status(contract) == S.SIGNED
    else:
        assert response.status_code == 400 and response.json()["detail"] in ("SCAN_INVALID", "NO_FILE_PROVIDED")
        contract.refresh_from_db()
        assert contract.status.code == S.ISSUED_EXTERNAL and not contract.signed_file, "отказ не меняет договор"
        assert not ActivityLog.objects.filter(event_code="contract.scan_attached").exists()


def test_scan_over_the_limit_is_rejected(pw, settings):  # noqa: F811
    contract = _ours(pw, S.ISSUED_EXTERNAL)
    big = scan("big.pdf", PDF + b"\x00" * (20 * 1024 * 1024 + 1))
    response = _post(pw.accountant, contract, "attach-scan", {"file": big}, format="multipart")
    assert response.status_code == 400 and response.json()["detail"] == "SCAN_INVALID"
    assert _status(contract) == S.ISSUED_EXTERNAL


def test_scan_is_required(pw):  # noqa: F811
    contract = _ours(pw, S.ISSUED_EXTERNAL)
    assert _post(pw.accountant, contract, "attach-scan", {}, format="multipart").status_code == 400
    assert _status(contract) == S.ISSUED_EXTERNAL


# ── Права домена и объектная проверка ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("who", ["manager", "supply", "outsider", "stranger"])
@pytest.mark.parametrize(("action", "slug", "body", "allowed"), CASES, ids=[c[0] for c in CASES])
def test_no_permission_means_403_in_the_domain(pw, who, action, slug, body, allowed):  # noqa: F811
    """Прямой вызов домена ERP без права роли: менеджер и снабженец (`eds.projects` — чтение) и посторонний — 403."""
    status = sorted(allowed)[0]
    contract = contract_in(pw, status)
    response = _post(getattr(pw, who), contract, slug, body)
    assert response.status_code == 403, (who, response.content)
    assert _status(contract) == status
    assert not bus_support.published("contract.status_changed")


@pytest.mark.parametrize("who", ["manager", "supply", "outsider", "stranger"])
def test_scan_without_permission_is_403(pw, who):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL)
    response = _post(getattr(pw, who), contract, "attach-scan", {"file": scan()}, format="multipart")
    assert response.status_code == 403
    contract.refresh_from_db()
    assert contract.status.code == S.ISSUED_EXTERNAL and not contract.signed_file


def test_manage_without_sign_cannot_issue_or_attach(pw, grant):  # noqa: F811
    """`contract.manage` готовит договор, но выставить у оператора и приложить скан — только `contract.sign`."""
    from accounts.models import CompanyMember
    from crm.tests.projects_world import _staff

    owner = CompanyMember.objects.get(user=pw.accountant).role
    preparer = _staff(pw.own, "prep@own.test", owner)
    grant(preparer, "contract.manage")
    contract = contract_in(pw, S.PENDING_MANAGER)
    assert _post(preparer, contract, "mark-issued").status_code == 403
    contract = contract_in(pw, S.PENDING_CLIENT)
    assert _post(preparer, contract, "client-agreed", AGREED).status_code == 200


def test_a_stranger_does_not_see_the_contract_nor_acts_on_it(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_CLIENT)
    assert api(pw.stranger).get(f"/api/v1/crm/contracts/{contract.id}/").status_code in (403, 404)
    assert _post(pw.stranger, contract, "client-agreed", AGREED).status_code in (403, 404)
    assert _status(contract) == S.PENDING_CLIENT


def test_service_checks_the_right_even_without_the_view_gate(pw):  # noqa: F811
    """Сервис не полагается на вьюху: вызов напрямую от менеджера без `contract.manage` — отказ."""
    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    token = send_token(contract)
    updated, error = contract_flow.apply_transition(contract.id, "send_to_client", pw.manager, send_token=token)
    assert updated is None and error == "MEMBER_REQUIRED_FOR_ACTION"
    updated, error = contract_flow.apply_transition(contract.id, "send_to_client", pw.director, send_token=token)
    assert error is None and updated.status.code == S.PENDING_CLIENT
    assert contract_flow.apply_transition(10**9, "send_to_client", pw.director) == (None, "CONTRACT_NOT_FOUND")
    assert contract_flow.apply_transition(contract.id, "no_such_action", pw.director) == (
        None,
        "CONTRACT_TRANSITION_NOT_ALLOWED",
    )


def test_allowed_actions_follow_status_and_rights(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER)
    # КОНТРАКТ-РОЛИ: пока нашей подписи нет, скан и «подписан» не предлагаются (бухгалтеру остаётся «отклонить»)
    assert contract_flow.allowed_actions(contract, pw.accountant) == ["reject", "withdraw"]
    contract = _ours(pw, S.PENDING_MANAGER)
    # ДП-1: «выставлен у оператора» не предлагается; ждёт подписания — скан или заметка
    assert contract_flow.allowed_actions(contract, pw.accountant) == [
        "reject",
        "attach_scan",
        "mark_signed",
        "withdraw",
    ]
    assert contract_flow.allowed_actions(contract, pw.manager) == []
    assert contract_flow.allowed_actions(contract, pw.outsider) == []
    assert set(contract_flow.allowed_actions(contract, pw.admin)) == {
        "reject",
        "attach_scan",
        "mark_signed",
        "withdraw",
    }


# ── Создание проекта договора и события ───────────────────────────────────────────────────────────────


def test_generate_from_quote_without_sending_keeps_the_draft(pw):  # noqa: F811
    response = api(pw.accountant).post(
        "/api/v1/crm/contracts/generate-from-quote/", {"quote_id": pw.quote.id, "send_to_client": False}, format="json"
    )
    assert response.status_code == 201, response.content
    contract = Contract.objects.get(pk=response.json()["id"])
    assert contract.status.code == S.DRAFT
    assert not bus_support.published("document.created"), "клиенту проект не виден — документа в портале нет"
    event = bus_support.only("contract.status_changed")
    assert event["data"]["payload"]["status"] == "project" and event["data"]["payload"]["sent_to_client"] is False
    bus_support.assert_matches_contract(event)

    collect_visas(contract)
    assert _post(pw.accountant, contract, "send-to-client").status_code == 200
    assert bus_support.published("contract.status_changed")[-1]["data"]["payload"]["sent_to_client"] is True
    assert len(bus_support.published("document.created")) == 1, "договор стал виден клиенту — один раз"


def test_generate_from_quote_default_waits_for_visas(pw):  # noqa: F811
    """Х-1: без виз «по умолчанию» договор остаётся проектом (раньше уходил клиенту сразу)."""
    contract, error = crm_services.generate_contract_from_quote(pw.quote.id, actor=pw.director)
    assert error is None and contract.status.code == S.DRAFT


def test_generate_from_quote_requires_staff_rights(pw):  # noqa: F811
    for user in (pw.manager, pw.supply):
        response = api(user).post(
            "/api/v1/crm/contracts/generate-from-quote/",
            {"quote_id": pw.quote.id, "send_to_client": False},
            format="json",
        )
        assert response.status_code == 403
    assert Contract.objects.filter(deal=pw.deal).count() == 0


def test_status_event_is_not_published_when_the_transaction_rolls_back(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER)
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            contract_flow.apply_transition(contract.id, "mark_issued", pw.accountant)
            assert bus_support.types() == ["contract.status_changed"]
            raise RuntimeError("позже в той же транзакции что-то упало")
    assert bus_support.published() == []
    assert _status(contract) == S.PENDING_MANAGER


def test_portal_client_signature_reads_as_client_agreed(pw):  # noqa: F811
    """Клиент в портале «подписывает» — для сотрудника это «Согласован клиентом»; событие статуса публикуется."""
    contract = contract_in(pw, S.PENDING_CLIENT)
    from parties.models import Contact

    contact = Contact.objects.filter(company=pw.client).first()
    updated, error = crm_services.sign_contract_by_client(contract.id, portal_contact=contact)
    assert error is None and updated.status.code == S.PENDING_MANAGER
    assert contract_flow.contract_v3_status(updated) == "client_agreed"
    assert bus_support.only("contract.status_changed")["data"]["payload"]["status"] == "client_agreed"


# ── Старая подпись кликом закрыта: «Подписан» только по скану (ревью #303) ─────────────────────────────


def _contact(pw):  # noqa: F811
    from parties.models import Contact

    return Contact.objects.create(company=pw.client, name="Контакт клиента", can_act=True, language="ru")


@pytest.mark.parametrize("status", [S.DRAFT, S.PENDING_CLIENT, S.PENDING_MANAGER])
def test_click_signature_of_the_seller_is_closed_with_a_code(pw, status):  # noqa: F811
    contract = contract_in(pw, status)
    response = api(pw.admin).post(f"/api/v1/crm/contracts/{contract.id}/sign-manager/")
    assert response.status_code == 409 and response.json() == {"detail": "CONTRACT_SIGN_VIA_SCAN"}
    contract.refresh_from_db()
    assert contract.status.code == status and contract.manager_signed_at is None and contract.manager_signer is None
    assert not bus_support.published("contract.signed")
    assert crm_services.sign_contract_by_manager(contract.id, pw.admin) == (None, "CONTRACT_SIGN_VIA_SCAN")


@pytest.mark.parametrize("status", [S.ISSUED_EXTERNAL, S.SIGNED, S.REJECTED, S.CANCELLED])
def test_click_signature_keeps_the_old_code_for_the_other_statuses(pw, status):  # noqa: F811
    contract = contract_in(pw, status)
    response = api(pw.admin).post(f"/api/v1/crm/contracts/{contract.id}/sign-manager/")
    assert response.status_code == 400 and response.json() == {"detail": "CONTRACT_MANAGER_SIGN_NOT_ALLOWED"}


def test_click_signature_still_checks_the_right_first(pw):  # noqa: F811
    contract = contract_in(pw, S.PENDING_MANAGER)
    assert api(pw.manager).post(f"/api/v1/crm/contracts/{contract.id}/sign-manager/").status_code == 403
    assert crm_services.sign_contract_by_manager(contract.id, pw.manager)[1] == "MEMBER_REQUIRED_FOR_ACTION"


def test_portal_signature_never_signs_around_the_operator_and_the_scan(pw):  # noqa: F811
    """Раньше при проставленной подписи продавца клиент в портале давал SIGNED и закрывал сделку без оператора и скана."""
    from django.utils import timezone

    contract = contract_in(pw, S.PENDING_CLIENT, manager_signed_at=timezone.now())
    updated, error = crm_services.sign_contract_by_client(contract.id, portal_contact=_contact(pw))
    assert error is None and updated.status.code == S.PENDING_MANAGER
    assert contract_flow.contract_v3_status(updated) == "client_agreed"
    deal = Deal.objects.get(pk=pw.deal.pk)
    assert deal.stage.code == DealStageCode.CONTRACT_SIGNED, "сделка не закрыта"
    assert not bus_support.published("contract.signed") or all(
        e["data"]["payload"].get("signed_by") != "both" for e in bus_support.published("contract.signed")
    )
    # дальше — только скан или заметка сотрудника (ДП-1), не клик клиента
    signed, error = contract_flow.apply_transition(contract.id, "attach_scan", pw.accountant, scan=scan())
    assert error is None and signed.status.code == S.SIGNED


def test_revise_drops_every_previous_signature(pw):  # noqa: F811
    from django.utils import timezone

    contract = contract_in(
        pw,
        S.REJECTED,
        client_signed_at=timezone.now(),
        client_signer=pw.admin,
        manager_signed_at=timezone.now(),
        manager_signer=pw.accountant,
    )
    revised, error = contract_flow.apply_transition(contract.id, "revise", pw.accountant)
    assert error is None and revised.status.code == S.DRAFT
    revised.refresh_from_db()
    assert (revised.client_signed_at, revised.client_signer, revised.manager_signed_at, revised.manager_signer) == (
        None,
        None,
        None,
        None,
    )


UPLOAD = "/api/v1/crm/contracts/{id}/upload-signed/"


@pytest.mark.parametrize("status", [S.SIGNED, S.CANCELLED])
def test_upload_signed_is_locked_once_the_contract_is_signed(pw, status):  # noqa: F811
    contract = contract_in(pw, status)
    response = api(pw.accountant).post(UPLOAD.format(id=contract.id), {"file": scan()}, format="multipart")
    assert response.status_code == 409 and response.json() == {"detail": "CONTRACT_SCAN_LOCKED"}
    contract.refresh_from_db()
    assert not contract.signed_file


@pytest.mark.parametrize(
    ("name", "content", "ctype"),
    [
        ("fake.pdf", b"not a pdf at all", "application/pdf"),
        ("note.docx", b"PK\x03\x04docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("empty.pdf", b"", "application/pdf"),
    ],
)
def test_upload_signed_checks_the_signature_like_a_scan(pw, name, content, ctype):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL)
    response = api(pw.accountant).post(
        UPLOAD.format(id=contract.id), {"file": scan(name, content, ctype)}, format="multipart"
    )
    assert response.status_code == 400, response.content
    contract.refresh_from_db()
    assert not contract.signed_file


def test_upload_signed_stores_the_file_and_writes_the_journal(pw):  # noqa: F811
    contract = contract_in(pw, S.ISSUED_EXTERNAL)
    response = api(pw.accountant).post(UPLOAD.format(id=contract.id), {"file": scan()}, format="multipart")
    assert response.status_code == 200, response.content
    contract.refresh_from_db()
    assert contract.signed_file and contract.status.code == S.ISSUED_EXTERNAL, "статус не меняется: подписывает скан"
    entry = ActivityLog.objects.get(event_code="contract.signed_file_uploaded", deal=pw.deal)
    assert entry.user_id == pw.accountant.pk and entry.entity_type == "contract" and entry.entity_id == contract.id


def test_generate_from_quote_locks_the_quote_row(pw):  # noqa: F811
    """Два параллельных «сформировать проект» не создадут два договора: строка КП берётся под `FOR UPDATE`."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as queries:
        crm_services.generate_contract_from_quote(pw.quote.id, actor=pw.accountant, send_to_client=False)
    locks = [q["sql"] for q in queries if "FOR UPDATE" in q["sql"] and "quote" in q["sql"].lower()]
    assert locks, "КП не заблокировано"


def test_upload_signed_locks_the_contract_row_before_writing_the_file(pw):  # noqa: F811
    """Гонка с `attach-scan`: статус перечитывается под `FOR UPDATE` внутри транзакции записи файла."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    contract = contract_in(pw, S.ISSUED_EXTERNAL)
    with CaptureQueriesContext(connection) as queries:
        response = api(pw.accountant).post(UPLOAD.format(id=contract.id), {"file": scan()}, format="multipart")
    assert response.status_code == 200, response.content
    sql = [q["sql"] for q in queries]
    lock = next(i for i, q in enumerate(sql) if "FOR UPDATE" in q and "contract" in q.lower())
    write = next(i for i, q in enumerate(sql) if q.startswith("UPDATE") and "signed_file" in q)
    assert lock < write, "строка договора заблокирована до записи файла"


@pytest.mark.parametrize("status", [S.PENDING_MANAGER, S.ISSUED_EXTERNAL])
@pytest.mark.parametrize(
    ("slug", "body", "fmt"),
    [("mark-signed", {"note": "Подписал по телефону"}, "json"), ("attach-scan", None, "multipart")],
)
def test_signed_by_both_is_refused_without_our_signature(pw, status, slug, body, fmt):  # noqa: F811
    """Клиент согласовал раньше нашей подписи: «подписан обеими» и скан — 409 с причиной словами, договор не меняется."""
    contract = contract_in(pw, status, client_signed_at=timezone.now())
    response = _post(pw.accountant, contract, slug, body or {"file": scan()}, format=fmt)
    assert response.status_code == 409, response.content
    assert response.json()["detail"] == "CONTRACT_OUR_SIGNATURE_REQUIRED"
    assert "не подписан от компании" in response.json()["reason"]
    contract.refresh_from_db()
    assert contract.status.code == status and contract.manager_signed_at is None and not contract.signed_file
    assert not ActivityLog.objects.filter(event_code__in=["contract.marked_signed", "contract.scan_attached"]).exists()
    assert Deal.objects.get(pk=pw.deal.pk).stage.code != DealStageCode.CLOSED_WON


def test_signed_by_both_is_accepted_once_our_signature_is_there(pw):  # noqa: F811
    contract = _ours(pw, S.PENDING_MANAGER, client_signed_at=timezone.now())
    response = _post(pw.accountant, contract, "mark-signed", {"note": "Подписан на бумаге"})
    assert response.status_code == 200, response.content
    assert _status(contract) == S.SIGNED
