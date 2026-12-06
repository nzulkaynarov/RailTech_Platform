"""КЛИЕНТ-ЗАМЕЧАНИЯ: замечания клиента к договору и его отказ от продления вносит сотрудник «со слов».

Клиент без Кабинета сообщил письмом, по телефону или на бумаге. Путь тот же, что из Кабинета (ДП-1, ДС-1): разбор, уведомление
ответственным, срок отказа. Защиты, без которых тесты краснеют (мутационная проверка в PR): проверка атрибуции
(`on_behalf_attribution`), права `contract.manage`, статус «у клиента», «одни замечания на согласовании», срок отказа.
"""

import datetime as dt

import pytest
from django.utils import timezone

from crm.constants import ContractStatusCode as S
from crm.models import ActivityLog, ContractRemark
from crm.services import contract_remarks, contract_term
from crm.tests.projects_world import api, contract_in, pw, scan  # noqa: F401
from crm.tests.test_contract_remarks import BODY, docx_bytes, world  # noqa: F401
from notifications.models import Notification

pytestmark = pytest.mark.django_db

D = dt.date


def today() -> dt.date:
    """Дата считается в теле теста: часы при сборе тестов не читаем (после полуночи значение устареет)."""
    return timezone.localdate()


THEIRS = ["1.1. Поставщик передаёт оборудование.", "2.2. Покупатель вносит предоплату 30 % в течение 5 дней."]


def record(world, **over):  # noqa: F811
    args = {
        "channel": "email",
        "person": "Ш. Юсупов",
        "occurred_on": today(),
        "comment": "Предоплата 30 %",
        **over,
    }
    return contract_remarks.staff_record_remark(world.contract.id, world.accountant, **args)


def docx_upload(paragraphs=THEIRS, name="client.docx"):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile(name, docx_bytes(paragraphs), content_type="application/octet-stream")


class TestRemarksByStaff:
    def test_recorded_with_attribution_and_reviewers_are_told_who_recorded(self, world):  # noqa: F811
        remark, error = record(world, upload=docx_upload())
        assert error is None and remark.resolution == ""
        assert (remark.source, remark.source_person, remark.occurred_on) == ("email", "Ш. Юсупов", today())
        assert remark.recorded_by_id == world.accountant.pk and remark.author_name == "Ш. Юсупов"
        assert remark.summary["comparable"] is True and remark.summary["changed"] == ["2.2"]
        mails = Notification.objects.filter(event_code="contract.remark_received")
        assert {world.director.pk, world.legal.pk} <= set(mails.values_list("user_id", flat=True))
        assert all("записал сотрудник: почта, Ш. Юсупов" in m.message for m in mails)
        log = ActivityLog.objects.get(event_code="contract.remark_recorded_by_staff", entity_id=world.contract.pk)
        assert log.user_id == world.accountant.pk

    def test_without_a_file_only_words(self, world):  # noqa: F811
        remark, error = record(world)
        assert error is None and not remark.file and remark.summary["comparable"] is False

    def test_attribution_is_required(self, world):  # noqa: F811
        future = today() + dt.timedelta(days=1)
        for over, code in (
            ({"channel": "pigeon"}, "CHANNEL_INVALID"),
            ({"person": "  "}, "COUNTERPARTY_PERSON_REQUIRED"),
            ({"occurred_on": None}, "OCCURRED_ON_INVALID"),
            ({"occurred_on": future}, "OCCURRED_ON_IN_FUTURE"),
            ({"comment": " "}, "COMMENT_REQUIRED"),
        ):
            assert record(world, **over) == (None, code)
        assert ContractRemark.objects.count() == 0

    def test_only_while_the_contract_is_with_the_client(self, world):  # noqa: F811
        from crm.services.contract_flow import _status_row

        world.contract.status = _status_row(S.PENDING_MANAGER)
        world.contract.save()
        assert record(world) == (None, "CONTRACT_REMARK_NOT_ALLOWED")

    def test_only_one_open_remark(self, world):  # noqa: F811
        assert record(world)[1] is None
        assert record(world) == (None, "REMARK_OPEN")

    def test_needs_the_contract_manage_right(self, world):  # noqa: F811
        _, error = contract_remarks.staff_record_remark(
            world.contract.id,
            world.manager,
            channel="email",
            person="Ш. Юсупов",
            occurred_on=today(),
            comment="x",
        )
        assert error == "MEMBER_REQUIRED_FOR_ACTION"

    def test_hostile_file_is_refused_and_nothing_is_stored(self, world):  # noqa: F811
        from django.core.files.uploadedfile import SimpleUploadedFile

        bad = SimpleUploadedFile("client.docx", b"not a docx", content_type="application/octet-stream")
        assert record(world, upload=bad) == (None, "FILE_INVALID")
        assert ContractRemark.objects.count() == 0

    def test_then_the_usual_vote_and_acceptance_path(self, world):  # noqa: F811
        record(world)
        for user in (world.director, world.accountant, world.legal):
            contract_remarks.vote(world.contract.id, user, agree=True)
        world.contract.refresh_from_db()
        assert world.contract.status.code == S.PENDING_MANAGER

    def test_http_and_the_card(self, world):  # noqa: F811
        url = f"/api/v1/crm/contracts/{world.contract.id}/record-remark/"
        body = {"channel": "phone", "counterparty_person": "Ш. Юсупов", "occurred_on": str(today()), "comment": "Пеня"}
        assert api(world.manager).post(url, body, format="json").status_code == 403
        assert api(world.accountant).post(url, {**body, "channel": "x"}, format="json").status_code == 400
        card = api(world.accountant).post(url, body, format="json")
        assert card.status_code == 200, card.content
        assert api(world.accountant).post(url, body, format="json").status_code == 409
        from crm.services import projects

        remark = projects._remark_card(world.contract, world.accountant)
        assert remark["on_behalf"]["source"] == "phone" and remark["on_behalf"]["recorded_by"]
        assert projects._record_actions(world.contract, world.accountant) == []  # замечания уже на согласовании


class TestClientRenewalByStaff:
    def signed(self, pw):  # noqa: F811
        contract = contract_in(pw, S.SIGNED)
        contract_term.apply_at_signing(contract, signed_on=D(2026, 3, 10))
        contract.refresh_from_db()
        return contract

    def attribution(self, **over):
        return {"channel": "paper", "person": "Ш. Юсупов", "occurred_on": today(), **over}

    def test_decline_is_recorded_for_the_client_with_who_and_from_whom(self, pw):  # noqa: F811
        contract = self.signed(pw)
        done, error = contract_term.record_client_renewal(
            contract.pk, pw.accountant, decline=True, today=D(2026, 11, 1), **self.attribution()
        )
        assert error is None
        assert done.renewal_declined_by == "client" and done.renewal_declined_source == "paper"
        assert (done.renewal_declined_person, done.renewal_declined_recorded_by_id) == ("Ш. Юсупов", pw.accountant.pk)
        log = ActivityLog.objects.get(event_code="contract.renewal_declined", entity_id=contract.pk)
        assert log.user_id == pw.accountant.pk and "бумага" in log.event_params["on_behalf"]
        card = contract_term.term_card(done, pw.accountant, today=D(2026, 11, 1))
        assert card["declined_on_behalf"]["person"] == "Ш. Юсупов"
        assert card["record_actions"] == ["record_client_restore"]

    def test_notice_term_and_rights_are_the_same_as_from_the_cabinet(self, pw):  # noqa: F811
        contract = self.signed(pw)
        late = contract_term.record_client_renewal(
            contract.pk, pw.accountant, decline=True, today=D(2026, 12, 2), **self.attribution()
        )
        assert late == (None, "TERM_NOTICE_PASSED")
        denied = contract_term.record_client_renewal(
            contract.pk, pw.manager, decline=True, today=D(2026, 11, 1), **self.attribution()
        )
        assert denied == (None, "MEMBER_REQUIRED_FOR_ACTION")
        contract.refresh_from_db()
        assert contract.renewal_declined_at is None

    def test_attribution_is_required(self, pw):  # noqa: F811
        contract = self.signed(pw)
        future = today() + dt.timedelta(days=1)
        for over, code in (
            ({"channel": "x"}, "CHANNEL_INVALID"),
            ({"person": ""}, "COUNTERPARTY_PERSON_REQUIRED"),
            ({"occurred_on": future}, "OCCURRED_ON_IN_FUTURE"),
        ):
            result = contract_term.record_client_renewal(
                contract.pk, pw.accountant, decline=True, today=D(2026, 11, 1), **self.attribution(**over)
            )
            assert result == (None, code)

    def test_restore_clears_the_mark_and_the_company_decline_is_not_the_clients(self, pw):  # noqa: F811
        contract = self.signed(pw)
        contract_term.record_client_renewal(
            contract.pk, pw.accountant, decline=True, today=D(2026, 11, 1), **self.attribution()
        )
        done, error = contract_term.record_client_renewal(
            contract.pk, pw.accountant, decline=False, today=D(2026, 11, 2), **self.attribution(channel="phone")
        )
        assert error is None and done.renewal_declined_at is None and done.renewal_declined_source == ""
        contract_term.decline_renewal(contract.pk, "company", actor=pw.accountant, today=D(2026, 11, 3))
        again = contract_term.record_client_renewal(
            contract.pk, pw.accountant, decline=False, today=D(2026, 11, 4), **self.attribution()
        )
        assert again == (None, "TERM_NOT_DECLINED")

    def test_decline_from_the_cabinet_has_no_staff_mark(self, pw):  # noqa: F811
        contract = self.signed(pw)
        done, _ = contract_term.decline_renewal(contract.pk, "client", today=D(2026, 11, 1))
        assert done.renewal_declined_source == "" and contract_term.declined_on_behalf(done) is None

    def test_http(self, pw):  # noqa: F811
        contract = self.signed(pw)
        contract.valid_until = today() + dt.timedelta(days=40)
        contract.last_notice_date = today() + dt.timedelta(days=10)  # срок отказа считается от сегодняшней даты
        contract.save()
        body = {"channel": "email", "counterparty_person": "Ш. Юсупов", "occurred_on": str(today())}
        url = f"/api/v1/crm/contracts/{contract.pk}/record-client-decline/"
        assert api(pw.manager).post(url, body, format="json").status_code == 403
        assert api(pw.accountant).post(url, {**body, "occurred_on": "2999-01-01"}, format="json").status_code == 400
        response = api(pw.accountant).post(url, body, format="json")
        assert response.status_code == 200, response.content
        contract.refresh_from_db()
        assert contract_term.declined_on_behalf(contract)["source"] == "email"
        assert api(pw.accountant).post(url, body, format="json").status_code == 409
