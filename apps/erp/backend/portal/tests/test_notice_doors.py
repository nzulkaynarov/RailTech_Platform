"""Уведомление не называет раздел, который получатель не может открыть: каждый вид × каждый шаблон роли кабинета."""

from __future__ import annotations

import ast
import pathlib

import pytest
from django.template.loader import render_to_string
from integration.models import CrmClientMapping, CrmContactMapping
from integration.tests import bus_support
from parties.models import Company, CompanyRelationship, CompanyType, Contact, RelationshipRole, RelationshipStatus
from portal.models import PortalNotice
from portal.services import doors, notices
from portal.services.access import company_access
from portal.services.roles import PARTNER_DEFAULT_TOGGLEABLE, PARTNER_TOGGLEABLE, modules_for
from portal.views_notifications import PortalNotificationSerializer

#: Ссылка, которую вид получает от источника (`notice_sources`, `new_device`, `bank_details_change`).
KIND_LINKS = {
    "quote_sent": "/quotes/1",
    "invoice_issued": "/invoices?focus=1",
    "payment_overdue": "/invoices?focus=1",
    "act_issued": "/acts?focus=1",
    "delivery_status_changed": "/deals/1",
    "delivery_eta_changed": "/deals/1",
    "manager_replied": "/messages",
    "partner_card_returned": "/my-products?card=1",
    "partner_card_published": "/my-products?card=1",
    "partner_order_sent": "/partner/orders?orderId=1",
    "partner_rfq_sent": "/partner/orders?view=rfq&rfqId=1",
    "partner_goods_received": "/partner/orders?orderId=1",
    "bank_requisites_changed": "/company",
    "bank_requisites_change_requested": "/company",
    "bank_requisites_change_rejected": "/company",
    "contract_renewed": "/contracts",
    "contract_renewal_declined": "/contracts",
    "contract_remark_answered": "/contracts",
    "contract_awaiting_signature": "/contracts",
    "contract_sent": "/contracts?focus=1",
    "contract_your_signature": "/contracts?focus=1",
    "contract_signed": "/contracts?focus=1",
    "new_device_login": "/company",
}

#: Шаблоны ролей: тип CLIENT и модули партнёрского отношения (`None` — отношения нет).
ROLE_TEMPLATES = {
    "client": (True, None),
    "partner": (False, PARTNER_DEFAULT_TOGGLEABLE),
    "partner_all_modules": (False, PARTNER_TOGGLEABLE),
    "partner_no_modules": (False, ()),
    "client_and_partner": (True, PARTNER_TOGGLEABLE),
}

#: Названия разделов, которые текст уведомления может произнести, и модуль, которым раздел открыт.
SECTION_NAMES = {"«Компания»": "company", "«Команда»": "team"}


def make_company(name: str, is_client: bool, partner_modules) -> Company:
    company = Company.objects.create(name=f"Demo {name}", inn="302000001", language="ru")
    if is_client:
        company.types.add(CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Клиент"})[0])
    if partner_modules is not None:
        CompanyRelationship.objects.create(
            company=company,
            role=RelationshipRole.PARTNER,
            status=RelationshipStatus.ACTIVE,
            modules=list(partner_modules),
        )
    return company


def test_every_kind_has_a_link_in_the_table():
    assert set(KIND_LINKS) == set(notices.KINDS)


def test_every_link_of_a_source_leads_to_a_known_screen():
    """Новый экран в `link=` источника заносится в `doors.SCREEN_MODULES` и в таблицу выше."""
    services = pathlib.Path(doors.__file__).parent
    links = []
    for name in ("notice_sources.py", "new_device.py", "bank_details_change.py"):
        for node in ast.walk(ast.parse((services / name).read_text())):
            if not isinstance(node, ast.Call) or getattr(node.func, "id", getattr(node.func, "attr", "")) != "notify":
                continue
            for keyword in node.keywords:
                if keyword.arg != "link":
                    continue
                value = keyword.value.values[0] if isinstance(keyword.value, ast.JoinedStr) else keyword.value
                links.append(value.value)
    assert links
    known = {doors.screen_module(link) for link in KIND_LINKS.values()}
    for link in links:
        # «/quotes/» — начало f-строки с номером объекта
        assert doors.screen_module(link.rstrip("/")) in known, link


@pytest.mark.parametrize("template", ROLE_TEMPLATES)
def test_no_notice_leads_outside_the_recipients_modules(db, template, django_capture_on_commit_callbacks):
    is_client, partner_modules = ROLE_TEMPLATES[template]
    company = make_company(template, is_client, partner_modules)
    contact = Contact.objects.create(
        company=company,
        name="Demo Contact",
        email="contact@demo.example",
        language="ru",
        is_admin=True,
        is_primary=True,
        telegram_user_id=700100,
    )
    CrmClientMapping.objects.create(company=company, crm_client_id=91)
    CrmContactMapping.objects.create(contact=contact, crm_contact_id=601)
    _roles, modules = company_access(company.pk)
    roles = [*(["client"] if is_client else []), *(["partner"] if partner_modules is not None else [])]
    assert modules == modules_for(roles, partner_modules)

    for number, (kind, link) in enumerate(KIND_LINKS.items()):
        # Telegram видов безопасности уходит тем же вызовом: схема события принимает каждый из них
        [notice] = notices.notify(kind, company=company, object_id=number + 1, link=link, dedup=f"{number}")

        assert doors.screen_module(notice.link) in modules, (kind, notice.link)
        context = notices.email_context(notice)
        path = context["open_url"].removeprefix(notices.cabinet_url())
        assert doors.screen_module(path) in modules, (kind, path)
        body = render_to_string("emails/_portal_notice_body.txt", context)
        for section, module in SECTION_NAMES.items():
            assert module in modules or section not in body, (kind, body)

    place = "company" if "company" in modules else "profile"
    [event] = [
        e for e in bus_support.published() if e["type"] == "uz.railtech.erp.contact.new_device_notice_requested.v1"
    ]
    assert event["data"]["payload"]["place"] == place


@pytest.mark.parametrize("template", ["partner", "client"])
def test_feed_and_letter_repair_a_stored_link(db, template):
    """Строка ленты, записанная с чужим экраном (или до смены модулей), отдаётся с доступной ссылкой."""
    is_client, partner_modules = ROLE_TEMPLATES[template]
    company = make_company(template, is_client, partner_modules)
    contact = Contact.objects.create(company=company, name="Demo Contact", email="contact@demo.example")
    [notice] = notices.notify("new_device_login", company=company, object_id=1, link="/company", dedup="1")
    PortalNotice.objects.filter(pk=notice.pk).update(link="/company")
    notice.refresh_from_db()
    _roles, modules = company_access(company.pk)

    expected = "/company" if is_client else "/profile#security"
    assert PortalNotificationSerializer(notice, context={"modules": modules}).data["link"] == expected
    assert notices.email_context(notice)["open_url"].endswith(expected)
    assert contact.pk == notice.contact_id
