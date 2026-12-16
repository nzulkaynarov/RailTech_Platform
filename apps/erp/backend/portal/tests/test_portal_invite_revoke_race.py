"""INVITE-CONFIRM: гонка «человек входит по ссылке» и «менеджер отзывает приглашение» — реальные соединения Postgres.

Исход всегда один из двух: вход состоялся (сессия + ссылка погашена, отзыв получил `INVITE_USED`) либо отзыв успел (ссылка
погашена, вход получил 410, сессии нет). Оба сразу невозможны: вход держит строку токена `select_for_update`, отзыв гасит
её условным `UPDATE ... WHERE used_at IS NULL`, поэтому проигравший перечитывает уже погашенную строку. Мутационная проверка —
в описании PR (ORCHESTRATOR §4.1): если отзыв гасит токены без условия `used_at IS NULL` (или вход не блокирует строку), тест
краснеет.
"""

from __future__ import annotations

import threading
import time

import pytest
from django.db import connection
from django.utils import timezone
from portal.exceptions import PortalGone
from portal.models import MagicLinkToken, PortalSession
from portal.services import magic_link
from portal.services.invitation import InviteRevokeError, revoke_invitation
from portal.services.login_code import INVITE_LINK_TTL, issue_login

pytestmark = pytest.mark.django_db(transaction=True)


def _race(contact, raw_token, monkeypatch, *, slow: str):
    """`slow` — кто держит свою транзакцию дольше: `accept` (вход) или `revoke` (отзыв); второй стартует внутри этого окна."""
    inside = threading.Event()
    first_pause = threading.Event()

    def pause():
        if not first_pause.is_set():
            first_pause.set()
            inside.set()
            time.sleep(1.5)

    if slow == "accept":
        original = magic_link.company_has_cabinet_access

        def slow_access(company_id):
            pause()
            return original(company_id)

        monkeypatch.setattr(magic_link, "company_has_cabinet_access", slow_access)
    else:
        from catalog.desk import audit

        original_record = audit.record

        def slow_record(*args, **kwargs):
            pause()
            return original_record(*args, **kwargs)

        monkeypatch.setattr(audit, "record", slow_record)

    results: dict = {}

    def accept():
        try:
            results["accept"] = magic_link.exchange_magic_link(raw_token)
        except PortalGone as exc:
            results["accept"] = exc
        finally:
            connection.close()

    def revoke():
        try:
            results["revoke"] = revoke_invitation(contact)
        except InviteRevokeError as exc:
            results["revoke"] = exc
        finally:
            connection.close()

    first, second = (accept, revoke) if slow == "accept" else (revoke, accept)
    t1 = threading.Thread(target=first)
    t2 = threading.Thread(target=second)
    t1.start()
    assert inside.wait(5)
    t2.start()
    t1.join(15)
    t2.join(15)
    return results


@pytest.mark.parametrize("slow", ["accept", "revoke"])
def test_accept_and_revoke_never_both_win(client_contact, monkeypatch, slow):
    issued = issue_login(client_contact, MagicLinkToken.PURPOSE_INVITE, INVITE_LINK_TTL)

    results = _race(client_contact, issued.raw_token, monkeypatch, slow=slow)

    token = MagicLinkToken.objects.get(contact=client_contact, purpose=MagicLinkToken.PURPOSE_INVITE)
    sessions = PortalSession.objects.filter(contact=client_contact).count()
    assert token.used_at is not None
    accepted = isinstance(results["accept"], tuple)
    revoked = isinstance(results["revoke"], int)
    assert accepted != revoked, results  # ровно один победитель
    if accepted:
        assert sessions == 1
        assert isinstance(results["revoke"], InviteRevokeError) and results["revoke"].code == "INVITE_USED"
    else:
        assert sessions == 0
        assert isinstance(results["accept"], PortalGone)
    assert timezone.now() > token.used_at
