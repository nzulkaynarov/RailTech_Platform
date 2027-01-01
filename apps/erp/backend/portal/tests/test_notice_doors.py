"""Уведомление не называет раздел, который получатель не может открыть: каждый вид × каждый шаблон роли кабинета."""

from __future__ import annotations

import ast
import pathlib
import re

import pytest
from django.template.loader import render_to_string
from django.utils import translation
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
    "invoice_paid": "/invoices?focus=1",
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

#: Как текст уведомления называет раздел (ru «…», uz «…», en «… →») и каким модулем раздел открыт.
SECTION_NAMES = {
    "ru": {"«Компания»": "company", "«Команда»": "team", "«Профиль»": "profile", "«Сообщения»": "messages"},
    "uz": {"«Kompaniya»": "company", "«Jamoa»": "team", "«Profil»": "profile", "«Xabarlar»": "messages"},
    "en": {"Company →": "company", "Team →": "team", "Profile →": "profile", "Messages →": "messages"},
}
#: Журнал в «Профиле» есть только там, где нет «Компании».
PROFILE_SECURITY = {"ru": "«Безопасность»", "uz": "«Xavfsizlik»", "en": "→ Security."}

BACKEND = pathlib.Path(doors.__file__).resolve().parents[2]
#: Импорт модуля уведомлений кабинета или его `notify`.
IMPORTS_NOTICES = re.compile(
    r"^\s*from (?:\.|\.\.services|portal\.services) import [^\n]*\bnotices\b|^\s*from (?:\.|portal\.services\.)notices import [^\n]*\bnotify\b",
    re.MULTILINE,
)


def notice_links() -> dict[str, list[str]]:
    """Все `link=` вызовов `notify` в модулях, которые берут уведомления кабинета: список файлов не ведётся руками."""
    found: dict[str, list[str]] = {}
    for path in BACKEND.rglob("*.py"):
        if "tests" in path.parts or any(part.startswith(".") for part in path.relative_to(BACKEND).parts):
            continue
        source = path.read_text()
        if not IMPORTS_NOTICES.search(source):
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call) or getattr(node.func, "id", getattr(node.func, "attr", "")) != "notify":
                continue
            for keyword in node.keywords:
                if keyword.arg == "link":
                    value = keyword.value.values[0] if isinstance(keyword.value, ast.JoinedStr) else keyword.value
                    assert isinstance(value, ast.Constant), f"{path.name}: link= должен начинаться строкой"
                    found.setdefault(path.name, []).append(value.value)
    return found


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
    """Новый экран в `link=` источника заносится в `doors.SCREEN_MODULES` и в таблицу выше; новый файл-источник
    виден здесь же — его ссылки проверяются, а список пополняется вместе с таблицей."""
    links = notice_links()
    assert set(links) == {"notice_sources.py", "new_device.py", "bank_details_change.py"}
    known = {doors.screen_module(link) for link in KIND_LINKS.values()}
    for name, found in links.items():
        for link in found:
            # «/quotes/» — начало f-строки с номером объекта
            assert doors.screen_module(link.rstrip("/")) in known, (name, link)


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
        for language, sections in SECTION_NAMES.items():
            with translation.override(language):
                body = render_to_string("emails/_portal_notice_body.txt", context)
            for section, module in sections.items():
                assert module in modules or section not in body, (kind, language, body)
            assert "company" not in modules or PROFILE_SECURITY[language] not in body, (kind, language, body)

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


@pytest.mark.parametrize(
    "language,expected",
    [
        ("ru", "завершите вход: «Компания» → «Входы с новых устройств»."),
        ("en", "end the sign-in: Company → New device sign-ins."),
        ("uz", "kirişni tugating: «Kompaniya» → «Yangi qurilmalardan kirişlar»."),
    ],
)
def test_letter_names_the_card_a_primary_contact_without_admin_sees(db, language, expected):
    company = make_company("sign-ins", True, None)
    Contact.objects.create(company=company, name="Demo Contact", email="contact@demo.example", is_primary=True)
    [notice] = notices.notify("new_device_login", company=company, object_id=1, link="/company", dedup="1")

    with translation.override(language):
        body = render_to_string("emails/_portal_notice_body.txt", notices.email_context(notice))

    assert expected in body
