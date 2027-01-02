"""Клиенты · Ждут ответа (D1-1, контракт BFF 0.22.0, тег `messages`): прокси к CRM и подсказка SSE.

CRM — на respx (`messages_support`), ответы BFF сверяются со схемами platform-bff.yaml. Проверяется
то, что делает BFF: раздел каталога (`crm.leads` — чтение для очереди и ленты, полный для действий;
директор читает, но не забирает и не отвечает — 403 до CRM), токен сотрудника в CRM, словарь
(группы, режим, номер лида, `PersonRef`), что не уходит в браузер (ключ хранилища вложения,
служебная пометка причины, неизвестные коды), перевод отказов CRM в `Error`, и путь события
`lead.message_added` → подсказка `messages` в открытом потоке (факт и порядок; время — на гейте).
"""

import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI

from app.cookies import CSRF_HEADER
from tests.backends import Backends
from tests.bus_support import CRM_SECRET, delivery, envelope
from tests.conftest import ContractChecker, Web
from tests.messages_support import CrmMessagesFake, escalation, lead, lead_detail, message
from tests.test_events_stream import Asgi
from tests.waits import until

BASE = "/api/v1/crm/messages"


@pytest.fixture
def crm(be: Backends) -> CrmMessagesFake:
    return CrmMessagesFake(be)


# --- очередь -------------------------------------------------------------------------------------


async def test_inbox_groups_leads_once_with_the_handoff_note(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    response = check(await web.client.get(BASE), "/crm/messages", "get")

    items = response.json()["items"]
    assert [(i["lead"], i["group"]) for i in items] == [
        ("L-2041", "handoff"),
        ("L-2050", "mine"),
        ("L-2060", "unassigned"),
    ]
    first = items[0]
    assert first["handoff"]["priority"] == "hot"
    assert first["handoff"]["reasons"] == ["price_or_contract_asked"]  # мусорный код не уходит
    assert first["handoff"]["sla_due_at"] == "2026-10-27T09:03:00Z"
    assert first["note"] == {
        "request": "Насосы Н65, 40 т",
        "facts": {
            "interest": ["Насосы"],
            "timeline": "<3m",
            "decision_role": "decision_maker",
            "budget_hint": None,
            "company": "ООО Демо-Логистик",
            "company_size": None,
            "region": "unknown-code-is-text",
        },
        "last_message": "Сколько стоит?",
    }
    mine = items[1]
    assert mine["unread"] is True
    assert mine["assigned"] == {"id": "7", "name": "Дилшод Менеджеров", "initials": "ДМ"}
    assert items[2]["note"]["request"] == "Насосы Н65, 40 т"  # без записки — резюме лида
    assert crm.last("GET", "inbox").headers["authorization"].startswith("Bearer crm-access-")


async def test_service_notes_of_the_reason_do_not_reach_the_screen(
    web: Web, crm: CrmMessagesFake
) -> None:
    crm.answer(
        "GET",
        "inbox",
        body={
            "escalations": [lead(2041, escalation=escalation(reason_text="dialog: no_kb_match"))],
            "mine": [],
            "unassigned": [],
        },
    )
    await web.login(["MANAGER"])
    item = (await web.client.get(BASE)).json()["items"][0]
    assert item["handoff"]["reason_text"] is None


async def test_without_the_leads_section_the_inbox_is_forbidden_before_crm(
    web: Web, crm: CrmMessagesFake
) -> None:
    await web.login(["SUPPLY"])
    response = await web.client.get(BASE)
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert response.json()["details"] == {"resource": "crm.leads", "need": "read"}
    assert crm.calls == []


async def test_reader_role_does_not_take_reply_or_use_templates(
    web: Web, crm: CrmMessagesFake
) -> None:
    await web.login(["REGISTRAR"])  # лиды — только чтение, «Чужих лидов» нет
    assert (await web.client.get(BASE)).status_code == 200
    for path, body in (
        ("take", None),
        ("reply", {"text": "Добрый день", "client_message_id": "draft-0001"}),
        ("note", {"text": "x"}),
        ("assist", {"mode": "draft"}),
        ("return-to-bot", None),
    ):
        response = await web.send("POST", f"{BASE}/L-2041/{path}", json=body)
        assert response.status_code == 403, path
        assert response.json()["details"]["need"] == "full"
    assert (await web.client.get("/api/v1/crm/reply-templates")).status_code == 403
    assert not [c for c in crm.calls if c.method == "POST"]


async def test_director_with_the_override_capability_reaches_crm_for_every_action(
    web: Web, crm: CrmMessagesFake
) -> None:
    """RESP-1: «Чужие лиды» пускает к действиям лида; что можно в самом лиде, решает CRM."""
    await web.login(["DIRECTOR"])
    for path, body in (
        ("take", None),
        ("reply", {"text": "Добрый день", "client_message_id": "draft-0001"}),
        ("note", {"text": "x"}),
        ("assist", {"mode": "draft"}),
        ("return-to-bot", None),
    ):
        response = await web.send("POST", f"{BASE}/L-2041/{path}", json=body)
        assert response.status_code != 403, path
    assert [c for c in crm.calls if c.method == "POST"]


async def test_crm_down_is_backend_unavailable(web: Web, crm: CrmMessagesFake) -> None:
    crm.answer("GET", "inbox", 503, {"code": "unavailable"})
    await web.login(["MANAGER"])
    response = await web.client.get(BASE)
    assert response.status_code == 503
    assert response.json()["code"] == "BACKEND_UNAVAILABLE"
    assert response.json()["source"] == "crm"


# --- карточка и лента ----------------------------------------------------------------------------


async def test_card_maps_contacts_facts_and_owner(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    response = check(await web.client.get(f"{BASE}/L-2041"), "/crm/messages/{lead}", "get")
    body = response.json()
    assert body["lead"] == "L-2041"
    assert body["owner_mode"] == "waiting"
    assert body["contacts"] == {
        "telegram": "aziz_demo",
        "phone": "+998900000000",
        "email": None,
        "company": "ООО Демо-Логистик",
    }
    assert body["facts"]["interest"] == ["Насосы"]
    assert body["facts"]["decision_role"] is None  # неизвестный код роли — не показываем
    assert body["facts"]["company"] == "ООО Демо"
    assert body["handoff"]["state"] == "open"


async def test_unknown_lead_number_is_404(web: Web, crm: CrmMessagesFake) -> None:
    await web.login(["MANAGER"])
    assert (await web.client.get(f"{BASE}/L-9999")).status_code == 404
    assert (await web.client.get(f"{BASE}/ZV-1")).status_code == 422  # не номер лида


async def test_thread_hides_the_storage_key_and_names_the_manager(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    response = check(
        await web.client.get(f"{BASE}/L-2041/thread?limit=4"), "/crm/messages/{lead}/thread", "get"
    )
    body = response.json()
    assert [(m["id"], m["author"], m["author_name"]) for m in body["items"]] == [
        (90, "lead", None),
        (91, "bot", None),
        (92, "manager", "Дилшод Менеджеров"),
        (94, "manager", "Дилшод Менеджеров"),
    ]
    # B-013: ответ, доставка которого не подтверждена дольше срока CRM, — «unconfirmed»; ключ
    # повтора наружу не уходит
    assert [m["delivery"] for m in body["items"][2:]] == [None, "unconfirmed"]
    assert "draft-2041-zz9" not in response.text
    assert body["items"][0]["attachments"] == [
        {
            "index": 0,
            "name": "Заявка.pdf",
            "mime": "application/pdf",
            "size": 1200,
            "url": "/api/v1/crm/messages/L-2041/attachments/90/0",
            "note": None,
        },
        {
            "index": 1,
            "name": "big.zip",
            "mime": "application/zip",
            "size": None,
            "url": None,
            "note": None,
        },
    ]
    assert "storage_key" not in response.text
    assert "tg/5001" not in response.text
    assert body["has_more"] is True
    assert [n["author_name"] for n in body["notes"]] == ["Дилшод Менеджеров"]
    assert crm.last("GET", "leads/2041/messages").url.params["limit"] == "4"


async def test_cabinet_channel_is_kept_with_the_reply_channel_and_the_document_label(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """CHAT-1: канал `cabinet` не подменяется на telegram; в очереди — канал последнего сообщения
    клиента, в карточке — куда уйдёт ответ, у сообщения из кабинета — имя контакта и метка."""
    crm.answer(
        "GET",
        "inbox",
        body={"escalations": [lead(2041, reply_channel="cabinet")], "mine": [], "unassigned": []},
    )
    crm.answer("GET", "leads/2041", body=lead_detail(2041, reply_channel="cabinet"))
    context = {"kind": "quote", "erp_id": 301, "number": "KP-2026-0042"}
    crm.answer(
        "GET",
        "leads/2041/messages",
        body=[
            message(95, channel="cabinet", author_name="Анна Петрова", context=context),
            message(96, "manager", channel="cabinet"),
        ],
    )
    await web.login(["MANAGER"])

    inbox = check(await web.client.get(BASE), "/crm/messages", "get").json()
    assert inbox["items"][0]["channel"] == "cabinet"
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/messages/{lead}", "get").json()
    assert (card["channel"], card["reply_channel"]) == ("telegram", "cabinet")
    thread = check(
        await web.client.get(f"{BASE}/L-2041/thread?limit=2"),
        "/crm/messages/{lead}/thread",
        "get",
    ).json()
    first, second = thread["items"]
    assert (first["channel"], first["author_name"]) == ("cabinet", "Анна Петрова")
    assert first["context"] == {"kind": "quote", "number": "KP-2026-0042"}
    assert (second["channel"], second["context"]) == ("cabinet", None)


async def test_thread_carries_the_letter_of_the_client_and_the_card_the_reply_copy(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """CONV-1: a letter in the conversation shows its subject, sender, copy and collapsed quote;
    the card tells who stays in the copy of the reply; a broken `meta.letter` is no letter."""
    letter = {
        "mail_id": 18,
        "subject": "Запрос КП",
        "from_email": "buyer@client.test",
        "from_name": "Покупатель",
        "cc": ["boss@client.test"],
        "quote": "> прошлое письмо",
        "sender_check": "unverified",
    }
    crm.answer(
        "GET",
        "leads/2041/messages",
        body=[
            message(2_000_000_018, channel="email", meta={"letter": letter}),
            message(97, meta={"letter": {"subject": "без номера"}}),
        ],
    )
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(2041, reply_via="email", reply_cc=["boss@client.test"]),
    )
    await web.login(["MANAGER"])

    thread = check(
        await web.client.get(f"{BASE}/L-2041/thread"), "/crm/messages/{lead}/thread", "get"
    ).json()
    first, second = thread["items"]
    assert (first["channel"], first["letter"]) == ("email", letter)
    assert second["letter"] is None
    assert thread["has_more"] is False, (
        "a letter is not a message of the page: `limit` counts messages"
    )
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/messages/{lead}", "get").json()
    assert card["reply_cc"] == ["boss@client.test"]


async def test_the_site_request_is_not_a_message_of_the_page(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """LEADS-WAIT-1: CRM adds the site request on top of `limit`, so it never promises «earlier»."""
    crm.answer(
        "GET",
        "leads/2041/messages",
        body=[
            message(2_000_000_000, channel="web", meta={"channel": "web", "web_request": True}),
            message(97),
        ],
    )
    await web.login(["MANAGER"])

    thread = check(
        await web.client.get(f"{BASE}/L-2041/thread?limit=2"),
        "/crm/messages/{lead}/thread",
        "get",
    ).json()
    assert (thread["items"][0]["id"], thread["items"][0]["channel"]) == (2_000_000_000, "web")
    assert thread["has_more"] is False


async def test_reply_passes_the_copy_as_chosen_and_keeps_it_out_when_not_given(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    body = {"text": "Ответ", "client_message_id": "draft-2041-cc1234"}

    check(
        await web.send("POST", f"{BASE}/L-2041/reply", json={**body, "cc": []}),
        "/crm/messages/{lead}/reply",
        "post",
    )
    assert crm.body("POST", "leads/2041/messages")["cc"] == []
    await web.send("POST", f"{BASE}/L-2041/reply", json=body)
    assert "cc" not in crm.body("POST", "leads/2041/messages")
    await web.send("POST", f"{BASE}/L-2041/reply", json={**body, "via": "email"})
    assert crm.body("POST", "leads/2041/messages")["via"] == "email", "the shown channel goes on"
    await web.send("POST", f"{BASE}/L-2041/reply", json={**body, "signature_set": "direct"})
    assert crm.body("POST", "leads/2041/messages")["signature_set"] == "direct", "the manual set"
    await web.send("POST", f"{BASE}/L-2041/reply", json=body)
    assert "signature_set" not in crm.body("POST", "leads/2041/messages"), "no choice: the rule"
    unknown = {**body, "signature_set": "everyone"}
    assert (await web.send("POST", f"{BASE}/L-2041/reply", json=unknown)).status_code == 422
    too_many = {**body, "cc": [f"a{n}@client.test" for n in range(21)]}
    assert (await web.send("POST", f"{BASE}/L-2041/reply", json=too_many)).status_code == 422


async def test_card_of_a_lead_from_a_letter_carries_the_letter_reference(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041,
            reply_via="email",
            source="email",
            letter={"inbound_mail_id": 18, "subject": "Запрос КП"},
        ),
    )
    await web.login(["MANAGER"])
    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/messages/{lead}", "get").json()
    assert card["letter"] == {"id": 18, "subject": "Запрос КП"}
    assert card["reply_via"] == "email"


async def test_card_carries_the_reply_channel_that_crm_decided(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """CH-1: BFF ничего не придумывает — `reply_via`, `reply_blocked` и «Вернуть боту» идут из CRM;
    отказ «отвечать некуда» доходит до экрана с `details.reason`."""
    crm.answer(
        "GET",
        "leads/2041",
        body=lead_detail(
            2041, reply_via=None, reply_blocked="phone_only", can_return_to_bot=False, source="web"
        ),
    )
    await web.login(["MANAGER"])

    card = check(await web.client.get(f"{BASE}/L-2041"), "/crm/messages/{lead}", "get").json()
    assert (card["reply_via"], card["reply_blocked"], card["can_return_to_bot"]) == (
        None,
        "phone_only",
        False,
    )

    crm.answer(
        "GET", "leads/2041", body=lead_detail(2041, reply_via="email", can_return_to_bot=False)
    )
    mail = (await web.client.get(f"{BASE}/L-2041")).json()
    assert (mail["reply_via"], mail["reply_blocked"]) == ("email", None)

    crm.error("POST", "leads/2041/messages", 409, "conflict", reason="no_reply_channel")
    refused = await web.send(
        "POST",
        f"{BASE}/L-2041/reply",
        json={"text": "Здравствуйте", "client_message_id": "draft-2041-zzz111"},
    )
    assert (refused.status_code, refused.json()["details"]["reason"]) == (409, "no_reply_channel")


def test_attachment_link_does_not_depend_on_the_storage_key_and_never_leaks_it() -> None:
    """D1-8: CRM ключа не отдаёт — ссылка по `stored`; ключ старого CRM наружу не идёт."""
    from app.crm_messages_view import attachments

    modern = {"kind": "file", "name": "a.pdf", "mime": "application/pdf", "size": 1, "stored": True}
    legacy = {**modern, "storage_key": "tg/5001/77/a.pdf"}

    for raw in (modern, legacy):
        [item] = attachments("L-1", 5, [raw])
        assert item.url == "/api/v1/crm/messages/L-1/attachments/5/0"
        assert "storage_key" not in item.model_dump_json()
        assert "tg/5001" not in item.model_dump_json()
    [skipped] = attachments("L-1", 5, [{**modern, "stored": False}])
    assert skipped.url is None


async def test_older_page_asks_crm_before_id_and_skips_notes(
    web: Web, crm: CrmMessagesFake
) -> None:
    await web.login(["MANAGER"])
    body = (await web.client.get(f"{BASE}/L-2041/thread?before=90")).json()
    assert crm.last("GET", "leads/2041/messages").url.params["before_id"] == "90"
    assert body["notes"] == []
    assert body["has_more"] is False
    assert crm.to("leads/2041/notes") == []


async def test_attachment_is_relayed_as_a_download(web: Web, crm: CrmMessagesFake) -> None:
    await web.login(["DIRECTOR"])
    response = await web.client.get(f"{BASE}/L-2041/attachments/90/0")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.4 demo"
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    missing = await web.client.get(f"{BASE}/L-2041/attachments/90/1")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


# --- действия ------------------------------------------------------------------------------------


async def test_take_uses_the_employee_token_and_explains_who_took_it(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    ok = await web.send("POST", f"{BASE}/L-2041/take")
    check(ok, "/crm/messages/{lead}/take", "post")
    assert (
        crm.last("POST", "leads/2041/actions/take").headers["authorization"].startswith("Bearer ")
    )

    crm.error(
        "POST",
        "leads/2041/actions/take",
        409,
        "conflict",
        reason="lead_taken",
        assigned_user_name="Камила Демо",
    )
    taken = check(
        await web.send("POST", f"{BASE}/L-2041/take"), "/crm/messages/{lead}/take", "post"
    )
    assert taken.status_code == 409
    assert taken.json()["code"] == "CONFLICT"
    assert taken.json()["details"]["reason"] == "lead_taken"
    assert taken.json()["details"]["assigned_user_name"] == "Камила Демо"


async def test_reply_passes_the_retry_key_and_reports_telegram_failure(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    body = {"text": "Цена — в КП сегодня", "client_message_id": "draft-2041-abc123"}
    sent = check(
        await web.send("POST", f"{BASE}/L-2041/reply", json=body),
        "/crm/messages/{lead}/reply",
        "post",
    )
    assert sent.json() == {"id": 93}
    assert crm.body("POST", "leads/2041/messages") == body

    crm.error("POST", "leads/2041/messages", 502, "delivery_failed")
    failed = check(
        await web.send("POST", f"{BASE}/L-2041/reply", json=body),
        "/crm/messages/{lead}/reply",
        "post",
    )
    assert failed.status_code == 502
    assert failed.json()["code"] == "INTEGRATION_FAILED"
    assert failed.json()["source"] == "crm"
    assert failed.json()["details"]["reason"] == "delivery_failed"

    crm.error("POST", "leads/2041/messages", 409, "conflict", reason="take_first")
    first = await web.send("POST", f"{BASE}/L-2041/reply", json=body)
    assert (first.status_code, first.json()["details"]["reason"]) == (409, "take_first")

    bad = await web.send("POST", f"{BASE}/L-2041/reply", json={**body, "client_message_id": "x"})
    assert bad.status_code == 422


async def test_reply_carries_the_structured_body_and_needs_text_or_body(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """MAIL-ED2: структурное тело ответа лиду уходит в CRM как есть, `None` не подставляется."""
    await web.login(["MANAGER"])
    doc = {
        "type": "doc",
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Добрый день"}]}],
    }
    body = {
        "body": {"version": 1, "lang": "ru", "doc": doc},
        "client_message_id": "draft-2041-rich1",
    }
    sent = check(
        await web.send("POST", f"{BASE}/L-2041/reply", json=body),
        "/crm/messages/{lead}/reply",
        "post",
    )
    assert sent.status_code == 200
    assert crm.body("POST", "leads/2041/messages") == body
    empty = await web.send(
        "POST", f"{BASE}/L-2041/reply", json={"client_message_id": "draft-2041-rich2"}
    )
    assert empty.status_code == 422


async def test_note_assist_return_and_templates(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    await web.login(["MANAGER"])
    note = await web.send("POST", f"{BASE}/L-2041/note", json={"text": "Перезвонить после обеда"})
    check(note, "/crm/messages/{lead}/note", "post")
    assert (note.status_code, note.json()) == (201, {"id": 6})
    assert crm.body("POST", "leads/2041/actions/note") == {
        "text": "Перезвонить после обеда",
        "visible_to_bot": False,
    }

    hint = check(
        await web.send("POST", f"{BASE}/L-2041/assist", json={"mode": "draft"}),
        "/crm/messages/{lead}/assist",
        "post",
    )
    assert hint.json() == {"text": "Добрый день! Цену пришлём в КП сегодня.", "notice": None}
    crm.error("POST", "leads/2041/assist", 409, "conflict", reason="assist_disabled")
    off = await web.send("POST", f"{BASE}/L-2041/assist", json={"mode": "draft"})
    assert (off.status_code, off.json()["details"]["reason"]) == (409, "assist_disabled")

    back = await web.send("POST", f"{BASE}/L-2041/return-to-bot")
    check(back, "/crm/messages/{lead}/return-to-bot", "post")
    assert crm.body("POST", "leads/2041/actions/return_to_bot") == {"note": None}

    templates = check(
        await web.client.get("/api/v1/crm/reply-templates"), "/crm/reply-templates", "get"
    )
    assert templates.json()["items"][0]["title"] == "Приветствие"


async def test_actions_need_the_csrf_header(web: Web, crm: CrmMessagesFake) -> None:
    await web.login(["MANAGER"])
    response = await web.client.post(
        f"{BASE}/L-2041/take", headers={CSRF_HEADER: "wrong-token-123456"}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"
    assert crm.to("leads/2041/actions/take") == []


# --- живые обновления: событие CRM → подсказка `messages` ----------------------------------------


async def test_a_client_message_reaches_the_open_stream_as_a_messages_hint(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D1-1: приём события шины BFF → кадр `invalidate` с темой `messages` в открытом потоке
    сотрудника. Проверяются факт и порядок (до события подсказки нет, после — есть), а не
    время по часам: «≤ 2 с» замеряется на гейте на стенде."""
    monkeypatch.setenv("RT_BUS_SECRET_CRM_PLATFORM_BFF", CRM_SECRET)
    app: FastAPI = web.app
    assert app.state.settings.events_coalesce_ms == 300
    assert (await web.login(["MANAGER"])).status_code == 200
    conn = Asgi(app, "/api/v1/events/stream", f"rt_pf_session={web.sid}")
    await until(lambda: conn.status == 200 and b": connected" in conn.body, conn.task)
    await until(lambda: bool(web.redis.subscribers), conn.task)
    assert b"event: invalidate" not in conn.body

    headers, raw = delivery(
        envelope("crm", "lead.message_added"), publisher="crm", secret=CRM_SECRET
    )
    response = await web.client.post("/bus/v1/events", content=raw, headers=headers)
    assert response.status_code == 200
    await until(lambda: b"event: invalidate" in conn.body, conn.task)

    data = conn.body.decode().split("data: ", 1)[1].split("\n", 1)[0]
    assert json.loads(data) == {
        "topics": ["counters", "queue", "messages"],
        "reason": "uz.railtech.crm.lead.message_added.v1",
    }
    await conn.disconnect()


async def test_a_fresh_reply_is_shown_as_sending(web: Web, crm: CrmMessagesFake) -> None:
    fresh = datetime.now(UTC).isoformat()
    crm.answer(
        "GET",
        "leads/2041/messages",
        body=[
            message(95, "manager", created_at=fresh, meta={"delivery": "sending"}),
            message(96, "manager", meta={"delivery": "unconfirmed"}),
            message(97, "lead", meta={"delivery": "sending"}),  # не ответ менеджера — без пометки
        ],
    )
    await web.login(["MANAGER"])
    items = (await web.client.get(f"{BASE}/L-2041/thread")).json()["items"]
    assert [m["delivery"] for m in items] == ["sending", "unconfirmed", None]


async def test_a_deputy_reply_carries_the_owner_name(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """СЦ-9: ответ заместителя (CRM `meta.on_behalf_of_user_id`) — «<заместитель> за <владелец>»;
    свой ответ и чужое поле у клиента или бота — без владельца."""
    crm.answer(
        "GET",
        "leads/2041/messages",
        body=[
            message(95, "manager", meta={"on_behalf_of_user_id": 7}),
            message(96, "manager"),
            message(97, "lead", meta={"on_behalf_of_user_id": 7}),
            message(98, "manager", meta={"on_behalf_of_user_id": 999}),  # не из команды — без имени
        ],
    )
    await web.login(["MANAGER"])

    response = check(
        await web.client.get(f"{BASE}/L-2041/thread"), "/crm/messages/{lead}/thread", "get"
    )

    assert [m["on_behalf_of_name"] for m in response.json()["items"]] == [
        "Дилшод Менеджеров",
        None,
        None,
        None,
    ]


async def test_thread_carries_the_state_of_a_reply_letter(
    web: Web, crm: CrmMessagesFake, check: ContractChecker
) -> None:
    """SEND-TRUE-1: письмо ответа несёт состояние и причину; у прочих сообщений поля нет."""
    mail = {"email_log_id": 7, "state": "failed", "reason": "refused", "can_resend": True}
    crm.overrides[("GET", "/api/v1/leads/2041/messages")] = httpx.Response(
        200,
        json=[message(95, "manager", channel="email", mail=mail), message(96, "lead", mail=None)],
    )
    await web.login(["MANAGER"])
    response = check(
        await web.client.get(f"{BASE}/L-2041/thread"), "/crm/messages/{lead}/thread", "get"
    )
    items = response.json()["items"]
    assert items[0]["mail"] == {
        "id": "7",
        "state": "failed",
        "reason": "refused",
        "can_resend": True,
    }
    assert items[1].get("mail") is None
