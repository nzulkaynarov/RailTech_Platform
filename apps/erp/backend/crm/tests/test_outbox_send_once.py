# flake8: noqa: F811  (fixtures `world`/`lookups`/`pw` are imported from sibling tests)
"""OUT-B-2: одна подпись окна «Отправка» отправляет один раз — и при двух запросах сразу (DECISIONS 2026-12-15)."""

import threading
import time
from unittest.mock import patch

import pytest
from django.db import connection
from portal.services import doc_links

from crm.constants import ContractStatusCode as S
from crm.models import Invoice
from crm.services import contract_flow, outbox
from crm.services.invoice_lifecycle import send_invoice
from crm.tests.projects_world import api, collect_visas, contract_in, pw, send_token  # noqa: F401
from crm.tests.test_post_contract_emails import _invoice, contacts, lookups, world  # noqa: F401


@pytest.fixture(autouse=True)
def dictionaries(db):
    """Транзакционный тест после себя очищает таблицы: справочники (статусы договора и пр.) заводим заново."""
    from core.seeds.accounts import seed_roles
    from core.seeds.catalog import seed_catalog_lookups
    from core.seeds.parties import seed_company_types
    from core.seeds.sales import seed_sales_lookups

    seed_sales_lookups()
    seed_catalog_lookups()
    seed_company_types()
    seed_roles()


def _in_parallel(call, times=2):
    """Одновременные вызовы: проверка подписи задержана, чтобы без замка оба прочли документ до записи."""
    barrier = threading.Barrier(times)
    results, errors = [], []
    real = outbox.confirmed

    def slow(*args):
        answer = real(*args)
        time.sleep(0.5)
        return answer

    def worker():
        try:
            barrier.wait(timeout=10)
            results.append(call())
        except Exception as exc:  # noqa: BLE001 — ошибка потока должна дойти до теста
            errors.append(exc)
        finally:
            connection.close()

    with patch.object(outbox, "confirmed", slow):
        threads = [threading.Thread(target=worker) for _ in range(times)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
    assert errors == []
    return results


def test_one_token_sends_once_even_for_copies_read_before_the_write(
    world, contacts, django_capture_on_commit_callbacks
):
    invoice = _invoice(world, "ISSUED")
    first, second = Invoice.objects.get(pk=invoice.pk), Invoice.objects.get(pk=invoice.pk)
    token = outbox.window("invoice", invoice)["token"]
    with patch("crm.tasks.send_document_link_email") as letter:
        with django_capture_on_commit_callbacks(execute=True):
            assert send_invoice(first, world["seller_user"], token)[1] is None
        with django_capture_on_commit_callbacks(execute=True):
            assert send_invoice(second, world["seller_user"], token) == (None, outbox.WINDOW_STALE)
    assert letter.delay.call_count == len(doc_links.deal_recipients(world["deal"]))


def test_a_resend_makes_the_previous_window_stale(world, contacts, django_capture_on_commit_callbacks):
    invoice = _invoice(world, "ISSUED")  # уже передан клиенту: это повторная отправка
    token = outbox.window("invoice", invoice)["token"]
    with patch("crm.tasks.send_document_link_email"):
        with django_capture_on_commit_callbacks(execute=True):
            assert send_invoice(invoice, world["seller_user"], token)[1] is None
    assert send_invoice(invoice, world["seller_user"], token) == (None, outbox.WINDOW_STALE)


def test_nobody_to_receive_it_is_refused_and_not_marked_sent(world):
    invoice = _invoice(world, "ISSUED")
    Invoice.objects.filter(pk=invoice.pk).update(sent_to_client_at=None)
    invoice.refresh_from_db()
    with patch.object(outbox, "reaches_nobody", return_value=True):
        token = outbox.window("invoice", invoice)["token"]
        assert send_invoice(invoice, world["seller_user"], token) == (None, outbox.NO_RECIPIENTS)
    invoice.refresh_from_db()
    assert invoice.sent_to_client_at is None


@pytest.mark.django_db(transaction=True)
def test_two_parallel_invoice_sends_with_one_token_give_one_letter(world, contacts):
    invoice = _invoice(world, "ISSUED")
    token = outbox.window("invoice", invoice)["token"]
    seller = world["seller_user"]
    with patch("crm.tasks.send_document_link_email") as letter:
        results = _in_parallel(lambda: send_invoice(Invoice.objects.get(pk=invoice.pk), seller, token)[1])
    assert sorted(results, key=str) == [None, outbox.WINDOW_STALE]
    assert letter.delay.call_count == len(doc_links.deal_recipients(world["deal"]))


@pytest.mark.django_db(transaction=True)
def test_two_parallel_contract_sends_with_one_token_give_one_letter(pw):
    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    token = send_token(contract)
    with patch("crm.tasks.send_document_link_email") as letter:
        results = _in_parallel(
            lambda: contract_flow.apply_transition(contract.id, "send_to_client", pw.accountant, send_token=token)[1]
        )
    # второму договор уже «у клиента»: для него это повтор, а подпись окна устарела (OUT-D)
    assert sorted(results, key=str) == [None, outbox.WINDOW_STALE]
    assert letter.delay.call_count == len(doc_links.deal_recipients(contract.deal))


@pytest.mark.parametrize("status", [S.PENDING_MANAGER, S.SIGNED, S.REJECTED, S.CANCELLED])
def test_a_contract_the_client_is_done_with_offers_no_window(pw, status):
    contract = contract_in(pw, status)
    response = api(pw.accountant).get(f"/api/v1/crm/contracts/{contract.id}/send-window/")
    assert response.status_code == 409 and response.json()["detail"] == outbox.NOT_SENDABLE
