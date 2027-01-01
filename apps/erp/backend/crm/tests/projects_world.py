"""Мир тестов D2-5: своя компания с сотрудниками по ролям каталога Платформы, клиент и сделка-проект.

Роли (права ERP из `packages/contracts/platform-rbac.yaml`, раздел `eds.projects`): директор, бухгалтер и менеджер
(CONTRACT-ROLE) — `full` (`contract.manage`, `contract.sign`, `fulfillment.act`); снабженец, юрист — `read` (прав ERP на действия нет);
администратор платформы (`is_superuser`) со своей ролью на все права — всё (RESP-OWNER-1). `outsider` — участник компании клиента этой сделки (не сотрудник), `stranger` — участник чужой компании.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from integration.models import CrmUserMapping
from integration.tests import world as w
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import Company, CompanyMember, CompanyType, CustomUser, WorkspaceRole
from core.tests.rights import grant_all_rights
from crm.constants import ContractStatusCode, DealStageCode, QuoteStatusCode

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
FULL = ("contract.manage", "contract.sign", "fulfillment.act")


def api(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def scan(name="scan.pdf", content=PDF, content_type="application/pdf"):
    """Файл скана: годится и для multipart-загрузки, и для прямого вызова сервиса."""
    return SimpleUploadedFile(name, content, content_type=content_type)


@dataclass
class ProjectWorld:
    own: Company
    client: Company
    deal: object
    quote: object
    director: CustomUser
    accountant: CustomUser
    manager: CustomUser
    supply: CustomUser
    admin: CustomUser
    outsider: CustomUser
    stranger: CustomUser


def _staff(own, email, owner_role):
    user = CustomUser.objects.create_user(email=email, username=email, password="x", is_active=True)
    CompanyMember.objects.create(user=user, company=own, role=owner_role, is_active=True, is_primary=True)
    # A Platform employee: CRM provisioned them — only such people are named in «who can» (ZONE-EXEC-2)
    CrmUserMapping.objects.create(crm_user_id=5000 + user.pk, user=user)
    return user


@pytest.fixture
def pw(db, grant):
    owner = WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})[0]
    for code in ("CLIENT", "SUPPLIER"):
        CompanyType.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 10})
    own = Company.objects.create(name="Своя компания", inn="300000001")
    own.types.add(CompanyType.objects.get(code="SUPPLIER"))
    director = _staff(own, "director@own.test", owner)
    accountant = _staff(own, "accountant@own.test", owner)
    manager = _staff(own, "manager@own.test", owner)
    supply = _staff(own, "supply@own.test", owner)
    grant(director, *FULL)
    grant(accountant, *FULL)
    grant(manager, "deal.manage", "quote.send")  # менеджер: eds.projects read — действий по договору и акту нет
    grant(supply, "quote.build")
    admin = grant_all_rights(
        CustomUser.objects.create_superuser(email="admin@own.test", username="admin@own.test", password="x"),
        own,
        without=("contract.approve_template", "contract.sign"),  # the remark votes are the named circle's
    )
    client = w.make_company("ООО Клиент", crm_client_id=9001)
    outsider = CustomUser.objects.create_user(email="out@client.test", username="out@client.test", password="x")
    CompanyMember.objects.create(user=outsider, company=client, role=owner, is_active=True, is_primary=True)
    other = w.make_company("ООО Чужой", crm_client_id=9002)
    stranger = CustomUser.objects.create_user(email="str@other.test", username="str@other.test", password="x")
    CompanyMember.objects.create(user=stranger, company=other, role=owner, is_active=True, is_primary=True)
    deal = w.make_deal(client, DealStageCode.CONTRACT_SIGNED, title="Поставка рельсов")
    deal.manager = manager
    deal.save(update_fields=["manager"])
    quote = w.add_quote(deal, 1, QuoteStatusCode.APPROVED, "5000000")
    return ProjectWorld(own, client, deal, quote, director, accountant, manager, supply, admin, outsider, stranger)


def contract_in(pw, status=ContractStatusCode.PENDING_CLIENT, **fields):
    """Договор проекта в нужном статусе ERP."""
    return w.add_contract(pw.deal, pw.quote, status, **fields)


VISAS_APPROVED = [
    {"permission": "approvals.visa_finance", "label": "Виза бухгалтера", "role": "Бухгалтер", "status": "approved"},
    {"permission": "approvals.visa_legal", "label": "Виза юриста", "role": "Юрист", "status": "approved"},
]


def send_token(contract) -> str:
    """Подпись окна «Отправка» договора: то, что браузер возвращает после подтверждения (OUTBOX)."""
    from crm.services import outbox

    contract.refresh_from_db()
    return outbox.window("contract", contract)["token"]


def collect_visas(contract, visas=None, *, status="pending", comment=""):
    """Х-1: договор отправлен «На подпись» и визы собраны (по умолчанию обе поставлены).

    Запрос подписи привязан к ТЕКУЩЕЙ редакции договора (отпечаток), как в рабочем потоке.
    """
    from django.utils import timezone
    from integration.models import CommercialSigningRequest

    from crm.services.signing_outbound import fingerprint

    contract.refresh_from_db()
    return CommercialSigningRequest.objects.create(
        kind="contract",
        object_id=contract.pk,
        number=contract.number,
        fingerprint=fingerprint("contract", contract),
        status=status,
        comment=comment,
        visas=VISAS_APPROVED if visas is None else visas,
        visas_changed_at=timezone.now(),
    )


class FakeSigningRegistry:
    """Реестр полномочий EDS в тестах ERP (OBL-1): кто вправе подписать договор; без сети.

    `add_person` — человек без учётной записи (`erp_person_id`), `add_user` — сотрудник (`crm_user_id`); `down()` — EDS не
    отвечает. `checks` — что ERP спрашивал у EDS (вид, сумма, дата, кого проверял).
    """

    def __init__(self) -> None:
        self.people: dict[tuple, dict] = {}
        self.is_down = False
        self.checks: list[dict] = []
        self.barred: dict[tuple, str] = {}  # SIGN-DEPUTY-3: who put a visa for another, with the words
        self.documents: list = []

    def add_person(self, erp_person_id: int, name: str, position: str | None = "Директор") -> dict:
        item = {
            "crm_user_id": None,
            "erp_person_id": erp_person_id,
            "full_name": name,
            "position": position,
            "signs_off_system": True,
            "basis_text": "на основании Устава",
            "authority": {"basis": "charter"},
        }
        self.people[("p", erp_person_id)] = item
        return item

    def add_user(self, crm_user_id: int, name: str, position: str | None = "Директор") -> dict:
        item = {
            "crm_user_id": crm_user_id,
            "erp_person_id": None,
            "full_name": name,
            "position": position,
            "signs_off_system": False,
            "basis_text": None,
            "authority": {"basis": "order"},
        }
        self.people[("u", crm_user_id)] = item
        return item

    def down(self) -> None:
        self.is_down = True

    def _check(self, kind, amount, currency, on_date, *, crm_user_id=None, erp_person_id=None, document=None):
        self.documents.append(document)
        from integration.services.eds_signing import EdsSigningUnavailable

        if self.is_down:
            raise EdsSigningUnavailable("down")
        key = ("u", crm_user_id) if crm_user_id else ("p", erp_person_id)
        self.checks.append({"kind": kind, "amount": amount, "currency": currency, "on_date": on_date, "key": key})
        if (bar := self.barred.get(key)) is not None:
            return {"allowed": False, "signer": None, "reason": "own_deputy_visa", "message": bar}
        found = self.people.get(key)
        if found is None:
            return {"allowed": False, "signer": None, "reason": "no_authority", "message": "Нет полномочия подписи."}
        return {"allowed": True, "signer": found, "reason": None, "message": None}

    def _list(self, kind, amount, currency, on_date, *, document=None):
        from integration.services.eds_signing import EdsSigningUnavailable

        if self.is_down:
            raise EdsSigningUnavailable("down")
        return list(self.people.values())


@pytest.fixture
def eds_registry(monkeypatch) -> FakeSigningRegistry:
    from integration.services import eds_signing

    registry = FakeSigningRegistry()
    monkeypatch.setattr(eds_signing, "check_paper_signer", registry._check)
    monkeypatch.setattr(eds_signing, "paper_signers", registry._list)
    return registry
