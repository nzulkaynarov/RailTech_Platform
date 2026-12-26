"""WAY-TAILS-1: invoice actions on the screen are the ERP answer, narrowed by the Platform section.

ERP says what the viewer can do (`finance.invoice` / `finance.payment`); a BFF write also needs
the section «Счета и оплаты» in full, so a role that only reads it is offered nothing.
"""

from typing import Any

import pytest

from tests.backends import Backends
from tests.conftest import Web
from tests.eds_payments_support import PaymentsFake
from tests.eds_projects_support import DEAL, ProjectsFake, card, invoice_card
from tests.roles import custom

BASE = "/api/v1/eds"
READ_ONLY = custom(60, "Своя роль, раздел только на чтение", {"eds.payments": "read"})


@pytest.fixture
def money(be: Backends) -> PaymentsFake:
    return PaymentsFake(be)


async def test_invoice_card_passes_what_the_erp_allows_and_who_can(
    web: Web, money: PaymentsFake
) -> None:
    await web.login(["ACCOUNTANT"])
    body = (await web.client.get(f"{BASE}/payments/142")).json()
    assert (body["can_issue"], body["can_send"], body["can_confirm"]) == (False, True, True)
    assert [p["name"] for p in body["who_can"]["invoice"]] == ["Вера Счетова"]
    assert (await web.client.get(f"{BASE}/payments")).json()["can_confirm"] is True


@pytest.mark.parametrize("role", ["DIRECTOR", READ_ONLY])
async def test_a_reader_of_the_section_is_offered_no_invoice_action(
    web: Web, money: PaymentsFake, role: Any
) -> None:
    await web.login([role])
    body = (await web.client.get(f"{BASE}/payments/142")).json()
    flags = ("can_issue", "can_send", "can_confirm", "can_attach_proof", "can_request_proof")
    assert [body[f] for f in flags] == [False] * len(flags)
    assert (await web.client.get(f"{BASE}/payments")).json()["can_confirm"] is False


@pytest.mark.parametrize(("role", "offered"), [("ACCOUNTANT", True), ("DIRECTOR", False)])
async def test_project_card_offers_sending_only_with_the_full_section(
    web: Web, be: Backends, role: str, offered: bool
) -> None:
    erp = ProjectsFake(be)
    erp.cards[DEAL] = card(invoices=[invoice_card(can_send=True)])
    await web.login([role])
    body = (await web.client.get(f"{BASE}/projects/{DEAL}")).json()
    assert [i["can_send"] for i in body["invoices"]] == [offered]
