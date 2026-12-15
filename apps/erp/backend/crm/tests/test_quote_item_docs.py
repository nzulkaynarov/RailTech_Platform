"""QUOTE-ITEM-DOCS: документы товаров позиций КП — вложениями в письмо КП из окна отправки.

Правило видимости одно, с Кабинетом (`catalog.published.client_visible_documents` + опубликованная карточка); невидимый
документ не приложить даже прямым запросом к API; выдача пишется в журнал выдачи документов товара (`quote_mail`).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone
from integration.models import CrmClientMapping

from accounts.constants import Permission
from accounts.models import Company, CompanyRole, CompanyType
from catalog.models import Category, DocumentKind, DomainType, Product, ProductStatus, TechDocument
from crm.models import ActivityLog, Deal, DealStage, Quote, QuoteItem, QuoteStatus
from crm.services.quotes import mail_documents
from crm.tests.test_eds_quote_approval import _api, _contact, _deliver, _member, _user
from master_data.models import Country, Currency, UnitOfMeasure

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
CLIENT_EMAIL = "client-docs@example.test"


@pytest.fixture
def qworld(db):
    Country.objects.get_or_create(code="UZ", defaults={"name": "Uzbekistan", "sort_order": 10})
    supplier_type = CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})[
        0
    ]
    client_type = CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client", "sort_order": 10})[0]
    seller = Company.objects.create(name="Demo Seller LLC", inn="7700000201")
    seller.types.add(supplier_type)
    role = CompanyRole.objects.create(
        company=seller, name="Quote", permissions=[Permission.QUOTE_BUILD.value, Permission.QUOTE_SEND.value]
    )
    calc = _user("calc-docs@railtech.test", crm_user_id=31)
    _member(seller, calc, [role])
    client = Company.objects.create(name="Demo Buyer LLC", inn="6600000201")
    client.types.add(client_type)
    CrmClientMapping.objects.create(company=client, crm_client_id=52)
    deal = Deal.objects.create(
        title="Demo supply", company=client, manager=calc, stage=DealStage.objects.get(code="CALCULATING")
    )
    for code, name in (("DRAFT", "Draft"), ("PUBLISHED", "Published")):
        ProductStatus.objects.get_or_create(code=code, defaults={"name": name, "sort_order": 10})
    goods = DomainType.objects.get_or_create(
        code="GENERAL_GOODS", defaults={"name": "Goods", "sku_prefix": "GD", "sort_order": 10}
    )[0]
    unit = UnitOfMeasure.objects.filter(code="796").first() or UnitOfMeasure.objects.create(code="796", name="pcs")
    Currency.objects.get_or_create(code="USD", defaults={"name": "USD", "symbol": "$"})
    return {
        "seller": seller,
        "calc": calc,
        "deal": deal,
        "client": client,
        "goods": goods,
        "unit": unit,
        "category": Category.objects.create(name="Demo category"),
    }


def _product(world, name="Demo bearing", *, published=True):
    return Product.objects.create(
        name=name,
        owner_company=world["seller"],
        domain_type=world["goods"],
        category=world["category"],
        uom=world["unit"],
        status=ProductStatus.objects.get(code="PUBLISHED" if published else "DRAFT"),
    )


def _doc(
    product, *, title="Conformity certificate", visible=True, review="approved", valid_until=None, content=PDF, **kw
):
    DocumentKind.objects.get_or_create(code="certificate", defaults={"name": "Certificate", "has_validity": True})
    doc = TechDocument(
        kind="certificate",
        title=title,
        client_visible=visible,
        review_state=review,
        valid_until=valid_until,
        product=product,
        original_name="supplier-scan.pdf",
        content_type="application/pdf",
        **kw,
    )
    doc.file.save("scan.pdf", ContentFile(content), save=False)
    doc.size_bytes = len(content)
    doc.save()
    return doc


def _quote_with(world, *products, version=1):
    quote = Quote.objects.create(
        deal=world["deal"],
        version=version,
        status=QuoteStatus.objects.get(code="DRAFT"),
        prepared_by=world["calc"],
        seller_company=world["seller"],
        tax_country=Country.objects.get(code="UZ"),
        vat_rate=Decimal("12.00"),
        subtotal_excl_vat=Decimal("100.00"),
        vat_amount=Decimal("12.00"),
        total_incl_vat=Decimal("112.00"),
    )
    for product in products:
        QuoteItem.objects.create(
            quote=quote, product=product, imported_raw_name=product.name, quantity=1, frozen_base_price=Decimal("10")
        )
    return quote


def _ready(world, quote, django_capture_on_commit_callbacks=None):
    """КП одобрено директором без каналов: «Готово к отправке», контакт с e-mail."""
    from integration.services import eds_inbound

    from crm.services.quotes import QuoteLifecycleService as QLS
    from crm.tests.test_eds_quote_approval import decided

    _contact(world, email=CLIENT_EMAIL)
    QLS.submit_for_review(quote.id, world["calc"])
    quote.refresh_from_db()
    assert eds_inbound.apply_approval_decided(decided(quote, "approve")).applied
    quote.refresh_from_db()
    return quote


@pytest.fixture
def stand(qworld):
    """КП с тремя карточками: у первой — видимый и скрытые документы, у второй — видимый, третья вне КП."""
    card = _product(qworld)
    other = _product(qworld, "Demo gasket")
    outside = _product(qworld, "Demo valve")
    shown = _doc(card, title="Certificate A")
    second = _doc(other, title="Passport B")
    hidden = _doc(card, title="Internal drawing", visible=False)
    pending = _doc(card, title="Partner scan", review="pending")
    rejected = _doc(card, title="Rejected scan", review="rejected")
    expired = _doc(card, title="Old certificate", valid_until=timezone.localdate() - timezone.timedelta(days=1))
    foreign = _doc(outside, title="Certificate of another product")
    quote = _quote_with(qworld, card, other)
    return {
        "quote": quote,
        "shown": shown,
        "second": second,
        "hidden": [hidden, pending, rejected, expired],
        "foreign": foreign,
        "card": card,
    }


def _window(world, quote):
    body = _api(world["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    return body["mail_documents"]


def test_window_lists_only_documents_visible_to_the_client(qworld, stand):
    rows = _window(qworld, stand["quote"])

    assert [row["id"] for row in rows] == [stand["shown"].pk, stand["second"].pk]
    first = rows[0]
    assert first["title"] == "Certificate A" and first["file_name"] == "Certificate_A.pdf"
    assert first["size_bytes"] == len(PDF)
    assert "supplier-scan" not in str(rows), "имя загруженного файла клиенту не отдаётся"


def test_visible_document_of_an_unpublished_card_is_offered_but_an_expired_one_is_not(qworld):
    draft = _product(qworld, "Demo draft card", published=False)
    ok = _doc(draft)
    _doc(draft, title="Expired", valid_until=timezone.localdate() - timezone.timedelta(days=1))

    assert [r["id"] for r in _window(qworld, _quote_with(qworld, draft))] == [ok.pk]


def test_quote_without_item_documents_has_an_empty_block(qworld):
    bare = _product(qworld, "Demo bare card")

    assert _window(qworld, _quote_with(qworld, bare)) == []
    assert _window(qworld, _quote_with(qworld, version=2)) == []


def _capture(monkeypatch):
    """Перехват письма: что именно уходит в `send_templated_email` (имена и число вложений)."""
    from core.models import EmailLog

    sent = []

    def fake(template, context, to, **kwargs):
        sent.append({"template": template, "to": list(to), "attachments": list(kwargs.get("attachments") or [])})
        return EmailLog(status=EmailLog.STATUS_QUEUED)

    monkeypatch.setattr("notifications.emails.send_templated_email", fake)
    return sent


def _attach_pdf(quote):
    quote.pdf_file.save("КП.pdf", ContentFile(PDF), save=True)


def _send_email(world, quote, document_ids, monkeypatch, capture_callbacks):
    from crm import tasks

    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda quote_id: None)
    response = _api(world["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/deliver/", {"channel": "email", "document_ids": document_ids}, format="json"
    )
    return response


def test_letter_carries_the_quote_pdf_and_the_selected_documents(qworld, stand, monkeypatch):
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)

    response = _send_email(qworld, quote, [stand["shown"].pk, stand["second"].pk], monkeypatch, None)
    assert response.status_code == 200, response.content
    tasks.send_quote_email.apply(args=[quote.pk])

    assert len(sent) == 1
    names = [name for name, _content, _type in sent[0]["attachments"]]
    assert len(names) == 3
    assert names[1:] == ["Certificate_A.pdf", "Passport_B.pdf"]
    assert names[0].lower().endswith(".pdf") and names[0] not in names[1:]
    assert sent[0]["attachments"][0][1].startswith(b"%PDF"), "первым — PDF КП"
    assert all(content == PDF for _n, content, _t in sent[0]["attachments"][1:])


def test_unchecked_document_is_not_in_the_letter(qworld, stand, monkeypatch):
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)

    assert _send_email(qworld, quote, [stand["second"].pk], monkeypatch, None).status_code == 200
    tasks.send_quote_email.apply(args=[quote.pk])

    names = [name for name, _c, _t in sent[0]["attachments"]]
    assert "Certificate_A.pdf" not in names and "Passport_B.pdf" in names and len(names) == 2


def test_no_selection_sends_the_quote_pdf_alone(qworld, stand, monkeypatch):
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)

    assert _send_email(qworld, quote, [], monkeypatch, None).status_code == 200
    tasks.send_quote_email.apply(args=[quote.pk])

    assert len(sent[0]["attachments"]) == 1


def test_hidden_and_foreign_documents_cannot_be_attached_by_a_direct_request(qworld, stand, monkeypatch):
    """Прямой запрос с id невидимого, непроверенного, просроченного или чужого (не из этого КП) документа — отказ,
    письмо не уходит, статус КП не меняется."""
    from crm import tasks

    queued = []
    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda quote_id: queued.append(quote_id))
    quote = _ready(qworld, stand["quote"])

    for bad in [*stand["hidden"], stand["foreign"]]:
        response = _api(qworld["calc"]).post(
            f"/api/v1/crm/quotes/{quote.pk}/deliver/",
            {"channel": "email", "document_ids": [stand["shown"].pk, bad.pk]},
            format="json",
        )
        assert response.status_code == 400 and response.json()["detail"] == "DOCUMENT_NOT_AVAILABLE", bad.title
    assert _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/deliver/", {"channel": "email", "document_ids": [987654]}, format="json"
    ).json() == {"detail": "DOCUMENT_NOT_AVAILABLE"}
    assert _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/deliver/", {"channel": "email", "document_ids": ["x"]}, format="json"
    ).json() == {"detail": "DOCUMENT_NOT_AVAILABLE"}
    quote.refresh_from_db()
    assert queued == [] and quote.status.code == "READY_TO_SEND"
    assert mail_documents.staged_ids(quote) == []


def test_document_hidden_after_the_choice_does_not_reach_the_letter(qworld, stand, monkeypatch):
    """Выбор сделан, потом документ скрыт: при сборке письма видимость проверяется ещё раз."""
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    assert _send_email(qworld, quote, [stand["shown"].pk, stand["second"].pk], monkeypatch, None).status_code == 200
    TechDocument.objects.filter(pk=stand["shown"].pk).update(client_visible=False)

    tasks.send_quote_email.apply(args=[quote.pk])

    assert [n for n, _c, _t in sent[0]["attachments"]][1:] == ["Passport_B.pdf"]


def test_issue_is_written_to_the_issue_journal_with_the_quote_letter_source(qworld, stand, monkeypatch):
    from crm import tasks

    _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    assert _send_email(qworld, quote, [stand["shown"].pk], monkeypatch, None).status_code == 200
    tasks.send_quote_email.apply(args=[quote.pk])

    rows = ActivityLog.objects.filter(entity_type="tech_document", event_code="catalog.document_mailed")
    assert [r.entity_id for r in rows] == [stand["shown"].pk]
    params = rows[0].event_params
    assert params["source"] == "quote_mail" and params["quote_id"] == quote.pk
    assert params["document_id"] == stand["shown"].pk and params["product_id"] == stand["card"].pk
    flat = str(params) + rows[0].detail + rows[0].action
    assert CLIENT_EMAIL not in flat and "Бахтиёр" not in flat, "ни имени, ни почты получателя в записи нет"
    assert not ActivityLog.objects.filter(entity_id=stand["second"].pk, entity_type="tech_document").exists()
    quote.refresh_from_db()
    assert mail_documents.staged_ids(quote) == [], "выбор стирается после сборки письма"


def test_failed_hand_off_writes_no_issue(qworld, stand, monkeypatch):
    from core.models import EmailLog
    from crm import tasks

    monkeypatch.setattr(
        "notifications.emails.send_templated_email", lambda *a, **k: EmailLog(status=EmailLog.STATUS_FAILED)
    )
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    assert _send_email(qworld, quote, [stand["shown"].pk], monkeypatch, None).status_code == 200
    tasks.send_quote_email.apply(args=[quote.pk])

    assert not ActivityLog.objects.filter(event_code="catalog.document_mailed").exists()


def test_oversize_selection_is_refused_before_sending(qworld, stand, monkeypatch):
    from crm import tasks

    queued = []
    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda quote_id: queued.append(quote_id))
    monkeypatch.setattr(mail_documents, "MAX_DOCUMENTS_BYTES", len(PDF) + 1)
    quote = _ready(qworld, stand["quote"])

    response = _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/deliver/",
        {"channel": "email", "document_ids": [stand["shown"].pk, stand["second"].pk]},
        format="json",
    )

    assert response.status_code == 400 and response.json()["detail"] == "DOCUMENTS_TOO_LARGE"
    quote.refresh_from_db()
    assert queued == [] and quote.status.code == "READY_TO_SEND"


def test_too_many_documents_are_refused(qworld, stand, monkeypatch):
    monkeypatch.setattr(mail_documents, "MAX_DOCUMENTS", 1)
    quote = _ready(qworld, stand["quote"])

    response = _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/deliver/",
        {"channel": "email", "document_ids": [stand["shown"].pk, stand["second"].pk]},
        format="json",
    )

    assert response.status_code == 400 and response.json()["detail"] == "DOCUMENTS_TOO_MANY"


def test_mail_total_limit_stops_the_request_before_the_hand_off():
    from notifications import mail_bus

    big = mail_bus.Attachment("a.pdf", b"x" * (mail_bus.MAX_ATTACHMENTS_TOTAL_BYTES // 2 + 1), "application/pdf")
    with pytest.raises(mail_bus.MailRequestError) as raised:
        mail_bus.build_request(
            request_key="erp:test:1",
            purpose="quote_sent",
            to=["a@example.test"],
            subject="s",
            text="t",
            attachments=[big, big],
        )
    assert raised.value.code == "MAIL_ATTACHMENTS_TOO_LARGE"


def test_approval_choice_travels_with_the_decision_into_the_auto_sent_letter(
    qworld, stand, monkeypatch, django_capture_on_commit_callbacks
):
    """Директор одобряет: окно сохранило выбор до решения, автоотправка по почте кладёт документы в письмо."""
    from integration.services import eds_inbound

    from crm import tasks
    from crm.services.quotes import QuoteLifecycleService as QLS
    from crm.tests.test_eds_quote_approval import decided

    sent = _capture(monkeypatch)
    queued = []
    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda quote_id: queued.append(quote_id))
    _contact(qworld, email=CLIENT_EMAIL)
    quote = stand["quote"]
    QLS.submit_for_review(quote.id, qworld["calc"])
    quote.refresh_from_db()
    _attach_pdf(quote)
    staged = _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/mail-documents/", {"document_ids": [stand["second"].pk]}, format="json"
    )
    assert staged.status_code == 200 and staged.json() == {"document_ids": [stand["second"].pk]}
    data = decided(quote, "approve")
    data["channels"] = ["email"]

    with django_capture_on_commit_callbacks(execute=True):
        assert eds_inbound.apply_approval_decided(data).applied

    quote.refresh_from_db()
    assert quote.status.code == "SENT" and queued == [quote.pk]
    tasks.send_quote_email.apply(args=[quote.pk])
    names = [n for n, _c, _t in sent[0]["attachments"]]
    assert len(names) == 2 and names[1] == "Passport_B.pdf"


def test_staging_refuses_a_hidden_document_and_keeps_the_previous_choice(qworld, stand):
    quote = _ready(qworld, stand["quote"])
    ok = _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/mail-documents/", {"document_ids": [stand["shown"].pk]}, format="json"
    )
    assert ok.status_code == 200

    bad = _api(qworld["calc"]).post(
        f"/api/v1/crm/quotes/{quote.pk}/mail-documents/",
        {"document_ids": [stand["hidden"][0].pk]},
        format="json",
    )

    assert bad.status_code == 400 and bad.json()["detail"] == "DOCUMENT_NOT_AVAILABLE"
    quote.refresh_from_db()
    assert mail_documents.staged_ids(quote) == [stand["shown"].pk]


def test_staging_needs_the_right_to_send(qworld, stand):
    outsider = _user("outsider-docs@railtech.test")

    response = _api(outsider).post(
        f"/api/v1/crm/quotes/{stand['quote'].pk}/mail-documents/", {"document_ids": []}, format="json"
    )

    assert response.status_code in (403, 404)


def test_telegram_delivery_never_stages_documents(qworld):
    contact = _contact(qworld, telegram=700501, email="")
    from crm.tests.test_eds_quote_approval import _approve_with

    quote, _ = _approve_with(qworld, ["telegram"])
    assert contact.telegram_user_id
    response = _deliver(qworld["calc"], quote, "telegram")
    assert response.status_code == 200
    quote.refresh_from_db()
    assert mail_documents.staged_ids(quote) == []


# ── Постоянные сценарии ревью: отзыв и удалённый контакт не дают письма с документами ───────────────────────────


def _withdraw(quote):
    quote.status = QuoteStatus.objects.get(code="WITHDRAWN")
    quote.save(update_fields=["status"])


def _archive_deal_contact(world):
    contact = Deal.objects.get(pk=world["deal"].pk).contact
    contact.archived_at = timezone.now()
    contact.save(update_fields=["archived_at"])
    return contact


def _no_mail_no_issue(sent):
    assert sent == []
    assert not ActivityLog.objects.filter(event_code="catalog.document_mailed").exists()


def test_withdrawn_before_the_send_task_sends_no_mail_and_writes_no_issue(qworld, stand, monkeypatch):
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    assert _send_email(qworld, quote, [stand["shown"].pk], monkeypatch, None).status_code == 200
    _withdraw(quote)

    result = tasks.send_quote_email.apply(args=[quote.pk]).get()

    assert result["status"] == "withdrawn"
    _no_mail_no_issue(sent)


def test_withdrawn_between_collecting_documents_and_sending_sends_no_mail_and_writes_no_issue(
    qworld, stand, monkeypatch
):
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    assert _send_email(qworld, quote, [stand["shown"].pk], monkeypatch, None).status_code == 200
    collect = mail_documents.collect_for_email

    def collect_then_withdraw(q):
        found = collect(q)
        _withdraw(q)  # «Отозвать и исправить» успело, пока собиралось письмо
        return found

    monkeypatch.setattr(mail_documents, "collect_for_email", collect_then_withdraw)

    result = tasks.send_quote_email.apply(args=[quote.pk]).get()

    assert result["status"] == "withdrawn"
    _no_mail_no_issue(sent)


def test_archived_contact_before_the_window_refuses_the_send_and_saves_no_choice(qworld, stand, monkeypatch):
    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _archive_deal_contact(qworld)

    response = _send_email(qworld, quote, [stand["shown"].pk], monkeypatch, None)

    assert response.status_code == 400, response.content
    quote.refresh_from_db()
    assert mail_documents.staged_ids(quote) == []
    _no_mail_no_issue(sent)


def test_archived_contact_after_the_choice_leaves_no_recipient_and_nobody_takes_his_place(qworld, stand, monkeypatch):
    from crm import tasks

    sent = _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    assert _send_email(qworld, quote, [stand["shown"].pk], monkeypatch, None).status_code == 200
    _contact(qworld, email="other-primary@example.test", company=qworld["client"])
    contact = _archive_deal_contact(qworld)
    assert contact.email == CLIENT_EMAIL

    result = tasks.send_quote_email.apply(args=[quote.pk]).get()

    assert result["status"] == "no_recipient"
    _no_mail_no_issue(sent)
