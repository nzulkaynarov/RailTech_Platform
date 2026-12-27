"""Сервис очереди заявок кандидатов в партнёры (PART-ONBOARD-2, ADR-0022; шлюз — FX-1).

Договорной шлюз для отдела снабжения:
- Просмотр очереди заявок с фильтрацией по статусу и подсчётом `pending_count`;
- Сопоставление с существующими контрагентами по ИНН или рег. номеру. Совпадение — предложение человеку, не автопривязка
  (правило PART-CRM, DECISIONS 2026-11-04): ИНН анкеты никем не проверен, а привязка даёт контакту вход и `can_act` в чужой
  компании. Пока сотрудник не выбрал `company_id` или `create_new_company`, ни отправка договора, ни одобрение не проходят;
- Подготовка договора (`service_partner_contract`: утверждённый шаблон либо свой файл, согласование держателем «Право»)
  и его отправка кандидату (`contract_sent`): кандидат получает вход в кабинет при любом источнике заявки (ПД-1);
- Одобрение заявки (`approved`): только после согласия кандидата (`candidate_agreed`) либо явным обходом с причиной в журнале;
  создание/привязка компании (`parties.Company`), активация отношения `partner` с разделом `my_products` (раздел
  покупателя `catalog_requests` сотрудник включает отдельно в карточке партнёра), фиксация номера и даты договора, связывание с CRM (`PART-CRM`) и отправка приглашения;
- Отклонение заявки (`rejected`) с указанием причины; временный вход кандидата закрывается.
"""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

import pghistory
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from documents.models import GeneratedDocument
from integration.models import CrmContactMapping
from integration.services.partner_client import lock_company, request_client_in_crm
from parties import persons, test_companies
from parties.company_admin import ensure_company_admin
from parties.models import (
    Company,
    CompanyRelationship,
    CompanyType,
    Contact,
    PartnerApplication,
    PartnerApplicationSource,
    PartnerApplicationStatus,
    PartnerContractSource,
    PartnerKind,
    RelationshipRole,
    RelationshipStatus,
    active_contact_q,
)
from portal.desk import company_roles
from portal.desk import service_partner_contract as contract_step
from portal.desk.service import LANGUAGES, AccessError, _person
from portal.models import PortalMessage
from portal.models_letters import PortalLetter
from portal.services.invitation import invite_contact
from portal.services.roles import PARTNER_DEFAULT_TOGGLEABLE
from portal.services.who_can import can_sign_in
from sales.models import Deal
from supply.models import SupplierOrder

from catalog.desk.audit import record
from core.models import Country
from core.models.notifications import EmailLog
from crm.services.zone_access import cached_holders

ROLE = RelationshipRole.PARTNER
INVITE_TEMPLATE = "portal_invitation"
INN_MAX_LENGTH = Company._meta.get_field("inn").max_length
MAX_NAMED = 5


class _Undo(Exception):
    """Откат при сбое отправки приглашения."""


def _company_match(app: PartnerApplication) -> tuple[str | None, Company | None]:
    """Существующая компания с ключом заявки и основание: ИНН, затем пара «страна + рег. номер»."""
    if app.inn:
        matched = Company.objects.filter(inn=app.inn).first()
        if matched:
            return "inn", matched
    if app.registration_number:
        matched = Company.objects.filter(
            registration_number__iexact=app.registration_number,
            country=app.country,
        ).first()
        if matched:
            return "registration_number", matched
    return None, None


def _people_by_company(company_ids) -> dict[int, list[Contact]]:
    """Active contacts of each company, the primary one first."""
    people: dict[int, list[Contact]] = {}
    contacts = Contact.objects.filter(active_contact_q(), company_id__in=company_ids)
    for person in contacts.order_by("-is_primary", "name", "pk"):
        people.setdefault(person.company_id, []).append(person)
    return people


def _working_ids(company_ids) -> set[int]:
    """The companies that work: a deal, a supplier order, correspondence, an active partner relation or a person who has
    ever signed in (archived too). The client role is not a condition. A document belongs to a company through its deal
    or contact; `GeneratedDocument.company` is the company that issued it."""
    found: set[int] = set()
    for records, field in (
        (Deal.objects.all(), "company_id"),
        (SupplierOrder.objects.all(), "supplier_id"),
        (PortalMessage.objects.all(), "company_id"),
        (PortalLetter.objects.all(), "company_id"),
        (CompanyRelationship.objects.filter(role=ROLE, status=RelationshipStatus.ACTIVE), "company_id"),
        (Contact.objects.filter(last_login_at__isnull=False), "company_id"),
        (GeneratedDocument.objects.all(), "deal__company_id"),
        (GeneratedDocument.objects.all(), "contact__company_id"),
    ):
        owned = records.filter(**{f"{field}__in": company_ids}).order_by()
        found.update(owned.values_list(field, flat=True).distinct())
    return found


class _Facts(NamedTuple):
    """What the access rule needs to know about a set of companies, read with a fixed number of queries."""

    people: dict[int, list[Contact]]
    working: set[int]


def _facts(company_ids) -> _Facts:
    ids = set(company_ids)
    return _Facts(_people_by_company(ids), _working_ids(ids))


def _company_people(app: PartnerApplication, company: Company, people=None) -> list[Contact]:
    """People the company has of its own: its active contacts. The one this application added counts only once they
    have signed in."""
    if people is None:
        people = _people_by_company([company.pk])
    return [
        person
        for person in people.get(company.pk, [])
        if not (app.applicant_contact_created and person.pk == app.applicant_contact_id and not person.last_login_at)
    ]


def _is_closed(app: PartnerApplication, company: Company, facts: _Facts) -> bool:
    """The application does not open this company: it works, nobody is in it and the application has no person of its
    own there. An application from the Cabinet is sent from inside its company."""
    if app.source == PartnerApplicationSource.CLIENT_CABINET or _company_people(app, company, facts.people):
        return False
    if app.company_id == company.pk and app.applicant_contact and app.applicant_contact.company_id == company.pk:
        return False
    return company.pk in facts.working


def _who_gives_access(people: list[Contact]) -> list[str]:
    """Names of the company's administrators who can sign in."""
    return [person.name for person in people if person.is_admin and person.name and can_sign_in(person)][:MAX_NAMED]


def _access_refusal(app: PartnerApplication, company: Company) -> AccessError:
    """SEC-ERP-1: access to a working company is given from inside it, by an administrator who can sign in — the refusal
    names them. With no such person our employee adds one on the company card."""
    names = _who_gives_access(_company_people(app, company))
    if not names:
        return AccessError("COMPANY_ACCESS_BY_CARD")
    return AccessError("COMPANY_HAS_CABINET", who_can=[{"name": name} for name in names])


def _company_access(app: PartnerApplication, company: Company | None, facts: _Facts) -> str | None:
    """Why the applicant gets no letter from this company: `company` — it gives access itself; `card` — nobody in it can,
    our employee adds the person on the company card; `closed` — the application does not open it. `None`: as usual."""
    if company is None or app.source == PartnerApplicationSource.CLIENT_CABINET:
        return None
    if app.status in (PartnerApplicationStatus.APPROVED, PartnerApplicationStatus.REJECTED):
        return None
    people = _company_people(app, company, facts.people)
    if not people:
        return "closed" if _is_closed(app, company, facts) else None
    email = (app.email or "").strip().lower()
    if app.company_id:
        contact = app.applicant_contact
        known = contact is not None and (contact.email or "").strip().lower() == email
    else:
        known = bool(email) and any((person.email or "").lower() == email for person in people)
    if known:
        return None
    return "company" if _who_gives_access(people) else "card"


def _may_invite(app: PartnerApplication, contact: Contact | None) -> bool:
    """An application invites into a company with people of its own only the person already known by its address."""
    if contact is None:
        return False
    if not _company_people(app, contact.company):
        return True
    return (contact.email or "").strip().lower() == (app.email or "").strip().lower()


def _chosen_company(app: PartnerApplication, data: dict) -> Company | None:
    """Компания заявки по решению сотрудника; `None` — завести новую. Совпадение без решения — отказ (FX-1, PART-CRM)."""
    company_id = data.get("company_id")
    if company_id and app.company_id and company_id != app.company_id:
        # Привязка решена при отправке договора: иначе первая компания осталась бы с приглашением и открытым входом
        raise AccessError("COMPANY_MISMATCH")
    if company_id:
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            raise AccessError("COMPANY_NOT_FOUND", 404)
        # SEC-ERP-1: a working company is not opened by an application; a confirmed match with people of its own goes on
        facts = _facts([company.pk])
        if company.pk != app.company_id and _company_people(app, company, facts.people):
            matched = _company_match(app)[1]
            refused = matched is None or matched.pk != company.pk
        else:
            refused = _is_closed(app, company, facts)
        if refused:
            raise _access_refusal(app, company)
        return company
    if app.company_id:
        if _is_closed(app, app.company, _facts([app.company_id])):
            raise _access_refusal(app, app.company)
        return app.company
    basis, matched = _company_match(app)
    if matched is None:
        return None
    if not data.get("create_new_company"):
        raise AccessError("COMPANY_MATCH_CONFIRMATION_REQUIRED")
    if basis == "inn":  # ИНН уникален: «другая компания с тем же ИНН» — опечатка заявки, отклоняется с причиной
        raise AccessError("COMPANY_INN_TAKEN")
    return None


def _create_company(app: PartnerApplication, kind: str) -> Company:
    company_inn = app.inn.strip() if app.inn else None
    company_reg = app.registration_number.strip() if app.registration_number else ""
    # Если передан не-UZ и указан только ИНН — считаем рег. номером
    if app.country and app.country.code != "UZ" and company_inn and not company_reg:
        company_reg = company_inn
        company_inn = None
    if company_inn and len(company_inn) > INN_MAX_LENGTH:
        raise AccessError("INN_TOO_LONG")

    company = Company.objects.create(
        name=app.company_name,
        country=app.country,
        inn=company_inn,
        registration_number=company_reg,
        is_active=True,
    )
    supplier_type = CompanyType.objects.filter(code="SUPPLIER").first()
    if supplier_type:
        company.types.add(supplier_type)
    if kind == PartnerKind.MANUFACTURER:
        manuf_type = CompanyType.objects.filter(code="MANUFACTURER").first()
        if manuf_type:
            company.types.add(manuf_type)
    return company


def _applicant_contact(app: PartnerApplication, company: Company, user) -> Contact | None:
    """The applicant's person in the company. `None`: the company has people of its own and the applicant is not among
    them — nobody is added (SEC-ERP-1)."""
    if app.applicant_contact and app.applicant_contact.company_id == company.pk:
        return app.applicant_contact
    # Пустая почта не сопоставляет контакт: иначе заявка без почты «нашла» бы любой контакт без адреса
    contact = (
        Contact.objects.filter(active_contact_q(), company=company, email__iexact=app.email).first()
        if app.email.strip()
        else None
    )
    if contact is None:
        # КОНТР-1б: контакт, заведённый по тому же письму, мог получить другую почту или только телефон — тот же человек по
        # телефону (цифры) не заводится второй раз
        digits = "".join(ch for ch in (app.phone or "") if ch.isdigit())
        if len(digits) >= 9:
            for candidate in Contact.objects.filter(active_contact_q(), company=company).exclude(phone=""):
                if "".join(ch for ch in candidate.phone if ch.isdigit()).endswith(digits[-9:]):
                    contact = candidate
                    break
    if contact is None and _company_people(app, company):
        return None
    if contact is None:
        contact = Contact.objects.create(
            company=company,
            name=app.contact_name,
            email=app.email.lower().strip(),
            phone=app.phone or "",
            language=app.language if app.language in LANGUAGES else "ru",
            can_act=True,
            preferred_channel="email",
            created_by=user,
        )
        app.applicant_contact_created = True
    ensure_company_admin(company)
    contact.refresh_from_db()
    return contact


def _invite_deliveries(apps) -> dict[str, str]:
    """Итог последнего письма-приглашения по адресам заявок: `queued`, `sent`, `failed` (одним запросом)."""
    emails = {app.email.lower() for app in apps if app.source != PartnerApplicationSource.CLIENT_CABINET and app.email}
    if not emails:
        return {}
    wanted = Q()
    for email in emails:
        wanted |= Q(to_emails__contains=[email])
    deliveries: dict[str, str] = {}
    logs = EmailLog.objects.filter(wanted, template=INVITE_TEMPLATE).order_by("created_at", "pk")
    for to_emails, status in logs.values_list("to_emails", "status"):
        for email in to_emails:
            if email.lower() in emails:
                deliveries[email.lower()] = status.lower()
    return deliveries


def _matches(apps) -> dict[int, tuple[str | None, Company | None]]:
    """The suggested company of each application that is not bound to one yet."""
    return {app.pk: _company_match(app) for app in apps if not app.company_id}


def _facts_for(apps, matches) -> _Facts:
    companies = (app.company_id or getattr(matches[app.pk][1], "pk", None) for app in apps)
    return _facts(pk for pk in companies if pk)


def _app_dict(app: PartnerApplication, deliveries: dict[str, str], matches, facts: _Facts, viewer=None) -> dict:
    matching_company_id = app.company_id
    matching_company_name = app.company.name if app.company else None
    company_match_pending, matched = None, None
    if not matching_company_id:
        company_match_pending, matched = matches[app.pk]
        if matched:
            matching_company_id = matched.pk
            matching_company_name = matched.name

    return {
        "id": app.pk,
        # Перечень `source` в контракте ERP не растёт (ломающее после 1.0): лид отдаётся как письмо с признаком
        "source": PartnerApplicationSource.LETTER if app.source == PartnerApplicationSource.LEAD else app.source,
        "from_lead": app.source == PartnerApplicationSource.LEAD,
        "status": app.status,
        "source_ref": app.source_ref,
        "kind": app.kind,
        "company_name": app.company_name,
        "country": app.country.code if app.country else None,
        "country_name": app.country.name if app.country else None,
        "inn": app.inn,
        "registration_number": app.registration_number,
        "contact_name": app.contact_name,
        "email": app.email,
        "phone": app.phone,
        "language": app.language if app.language in LANGUAGES else "ru",
        "categories_description": app.categories_description,
        "contract_number": app.contract_number,
        "contract_date": app.contract_date,
        "contract_draft_sent_at": app.contract_draft_sent_at,
        "candidate_agreed_at": app.candidate_agreed_at,
        "candidate_notes": app.candidate_notes,
        "has_contract_pdf": bool(contract_step.current_document(app)),
        **contract_step.contract_facts(app, viewer=viewer),
        "rejected_reason": app.rejected_reason,
        "created_at": app.created_at,
        "reviewed_at": app.reviewed_at,
        "matching_company_id": matching_company_id,
        "matching_company_name": matching_company_name,
        "company_match_pending": company_match_pending,
        "company_access": _company_access(app, app.company or matched, facts),
        "invite_delivery": deliveries.get(app.email.lower()),
    }


def list_applications(status_filter: str | None = None, viewer=None) -> dict:
    qs = (
        PartnerApplication.objects.all()
        .select_related(
            "company",
            "applicant_contact",
            "country",
            "reviewed_by",
            "contract_template",
            "contract_approval_requested_by",
            "contract_approval_decided_by",
            "remarks_recorded_by",
        )
        .prefetch_related("package_documents")
        .order_by("-created_at")
    )
    qs = test_companies.hide(qs, "company")  # ТЕСТ-1: очередь заявок без тестовых компаний
    if status_filter:
        qs = qs.filter(status=status_filter)
    # Ждут сотрудника: новые и согласованные кандидатом
    pending_count = test_companies.hide(
        PartnerApplication.objects.filter(
            status__in=[PartnerApplicationStatus.SUBMITTED, PartnerApplicationStatus.CANDIDATE_AGREED]
        ),
        "company",
    ).count()
    apps = list(qs)
    deliveries = _invite_deliveries(apps)
    matches = _matches(apps)
    facts = _facts_for(apps, matches)
    with cached_holders():  # the rights do not change while the queue is read
        items = [_app_dict(app, deliveries, matches, facts, viewer) for app in apps]
    return {"items": items, "pending_count": pending_count}


@transaction.atomic
def create_from_letter(data: dict, user) -> dict:
    """«Передать в работу» по входящему письму (план 1.9): сотрудник заводит заявку кандидата сам.

    Согласия кандидата на обработку данных ещё нет (`consent=False`): дальше — тот же договорный шлюз, кандидат
    соглашается с проектом договора; одобрение без согласия — только с причиной в журнале (FX-1)."""
    country_code = (data.get("country") or "UZ").strip().upper()
    app = PartnerApplication.objects.create(
        source=PartnerApplicationSource.LETTER,
        source_ref=data["source_ref"].strip(),
        country=Country.objects.filter(code__iexact=country_code).first(),
        company_name=data["company_name"].strip(),
        inn=(data.get("inn") or "").strip(),
        kind=data.get("kind") or "supplier",
        categories_description=data["categories_description"].strip(),
        contact_name=data["contact_name"].strip(),
        email=data["email"].strip().lower(),
        phone=(data.get("phone") or "").strip(),
        language=data.get("language") or "ru",
        consent=False,
        status=PartnerApplicationStatus.SUBMITTED,
    )
    record(
        user,
        entity="partner_application",
        instance=app,
        event="created_from_letter",
        action=f"Заявка заведена по письму {app.source_ref}",
        before=None,
        after={"status": app.status, "source_ref": app.source_ref},
        detail=app.company_name,
    )
    return get_application(app.pk, user)


@transaction.atomic
def create_from_lead(data: dict) -> tuple[PartnerApplication, bool]:
    """«Партнёр» из карточки лида CRM (ЛП-1): заявка кандидата по лиду, `source = lead`, `source_ref` — номер лида.

    Идемпотентно по номеру лида: повтор и параллельный повтор (блокировка на номер) возвращают ту же заявку без второй
    строки в очереди. Отклонённая заявка не блокирует: тот же лид можно подать снова. Согласия кандидата ещё нет
    (`consent=False`) — дальше обычный договорный шлюз; компания заводится при одобрении, а не здесь."""
    from integration.services.handoff import _advisory_lock

    ref = data["source_ref"].strip()
    _advisory_lock("partner-lead", ref)
    existing = (
        PartnerApplication.objects.filter(source=PartnerApplicationSource.LEAD, source_ref=ref)
        .exclude(status=PartnerApplicationStatus.REJECTED)
        .order_by("-created_at")
        .first()
    )
    if existing is not None:
        return existing, False
    country_code = (data.get("country") or "UZ").strip().upper()
    app = PartnerApplication.objects.create(
        source=PartnerApplicationSource.LEAD,
        source_ref=ref,
        country=Country.objects.filter(code__iexact=country_code).first(),
        company_name=data["company_name"].strip(),
        inn=(data.get("inn") or "").strip(),
        kind=data.get("kind") or "supplier",
        categories_description=data["categories_description"].strip(),
        contact_name=data["contact_name"].strip(),
        email=(data.get("email") or "").strip().lower(),
        phone=(data.get("phone") or "").strip(),
        language=data.get("language") or "ru",
        consent=False,
        status=PartnerApplicationStatus.SUBMITTED,
    )
    record(
        None,
        entity="partner_application",
        instance=app,
        event="created_from_lead",
        action=f"Заявка заведена по лиду {app.source_ref}",
        before=None,
        after={"status": app.status, "source_ref": app.source_ref},
        detail=app.company_name,
    )
    return app, True


def get_application(pk: int, viewer=None) -> dict:
    app = (
        PartnerApplication.objects.filter(pk=pk)
        .select_related(
            "company",
            "reviewed_by",
            "applicant_contact",
            "contract_template",
            "contract_approval_requested_by",
            "contract_approval_decided_by",
        )
        .first()
    )
    if app is None:
        raise AccessError("NOT_FOUND", 404)
    matches = _matches([app])
    with cached_holders():
        data = _app_dict(app, _invite_deliveries([app]), matches, _facts_for([app], matches), viewer)
    data["company_id"] = app.company_id
    data["applicant_contact_id"] = app.applicant_contact_id
    data["reviewed_by"] = _person(app.reviewed_by)
    return data


def send_contract(pk: int, data: dict, user) -> dict:
    """Отправка подготовленного договора кандидату (ПД-1): нечего отправлять или он ждёт решения «Право» — отказ с причиной.

    Кандидат получает вход в кабинет при любом источнике заявки, кроме кабинета клиента (там он уже внутри): компания и
    контакт заводятся или привязываются по решению сотрудника, письмо уходит на языке контакта."""
    with transaction.atomic():
        app = PartnerApplication.objects.select_for_update().filter(pk=pk).first()
        if app is None:
            raise AccessError("NOT_FOUND", 404)
        if app.status in (PartnerApplicationStatus.APPROVED, PartnerApplicationStatus.REJECTED):
            raise AccessError("APPLICATION_ALREADY_DECIDED", 400)
        if data.get("company_id") and app.company_id and data["company_id"] != app.company_id:
            raise AccessError(
                "COMPANY_MISMATCH"
            )  # привязка решена: молча игнорировать выбор сотрудника нельзя (B-FX1-1)
        blocker = contract_step.send_blocker(app)
        if blocker:
            raise AccessError(blocker)

        invited_contact = None
        # Кандидату нужен вход, чтобы прочитать и согласовать договор; из кабинета клиента он уже вошёл
        # ПК-1: путь не останавливается на отсутствии почты — компания и контакт заводятся, приглашение в Кабинет уходит
        # позже (`invite_candidate`), когда адрес появится; сотрудник видит это в карточке.
        if app.source != PartnerApplicationSource.CLIENT_CABINET:
            if not app.company_id:
                company = _chosen_company(app, data) or _create_company(app, app.kind)
                contact = _applicant_contact(app, company, user)
                app.company = company
                app.applicant_contact = contact

                # Создаём отношение с INVITED и пустыми модулями (только вход в ЛК для согласования)
                rel = CompanyRelationship.objects.filter(company=company, role=ROLE).first()
                if rel is None:
                    rel = CompanyRelationship.objects.create(
                        company=company,
                        role=ROLE,
                        kind=app.kind,
                        responsible=user,
                        invited_by=user,
                        invited_at=timezone.now(),
                        modules=[],
                        contract_number=app.contract_number,
                        contract_date=app.contract_date,
                        status=RelationshipStatus.INVITED,
                    )
                elif rel.status == RelationshipStatus.SUSPENDED:
                    raise AccessError("PARTNER_SUSPENDED")
                elif rel.status == RelationshipStatus.INVITED:
                    # Действующему партнёру договор меняет только одобрение: кандидат ещё ничего не согласовал
                    rel.contract_number = app.contract_number
                    rel.contract_date = app.contract_date
                    rel.save(update_fields=["contract_number", "contract_date"])
            else:
                # КОНТР-1б: компания уже была (заведена клиентом по письму или найдена) — вход кандидата тоже нужен: если
                # клиентская роль снята или её не было, без отношения человек остался бы без кабинета и без заявки.
                company_roles.ensure_candidate_entry(app.company, app, user)
            has_address = bool((app.email or "").strip())
            invited_contact = app.applicant_contact if has_address and _may_invite(app, app.applicant_contact) else None

        app.status = PartnerApplicationStatus.CONTRACT_SENT
        app.contract_draft_sent_at = timezone.now()
        app.candidate_agreed_at = None  # договор отправлен заново — прежнее согласие к нему не относится
        app.candidate_returned_at = None
        app.package_documents.update(candidate_remark="")  # замечания учтены в отправляемой редакции
        app.reviewed_by = user
        app.reviewed_at = timezone.now()

        if invited_contact is not None:
            # Письмо со ссылкой для входа; не ушло — вся операция откатывается, сотрудник видит причину (FX-1)
            outcome = invite_contact(invited_contact, actor=user, channel="email", language=invited_contact.language)
            if outcome.error:
                raise AccessError(outcome.error)
        app.save()

        record(
            user,
            entity="partner_application",
            instance=app,
            event="contract_sent",
            action="Договор отправлен кандидату",
            before=None,
            after={"status": app.status, "contract_number": app.contract_number, "source": app.contract_source},
            detail=app.company_name,
        )
    return get_application(app.pk, user)


def invite_candidate(pk: int, data: dict, user) -> dict:
    """«Пригласить в Кабинет» позже (ПК-1): почты не было, когда договор отправили, — теперь она есть.

    Адрес из запроса записывается в заявку и контакт кандидата; приглашение уходит письмом. Договор в Кабинете кандидат
    увидит после входа."""
    email = (data.get("email") or "").strip().lower()
    with transaction.atomic():
        app = PartnerApplication.objects.select_for_update().filter(pk=pk).first()
        if app is None:
            raise AccessError("NOT_FOUND", 404)
        if app.status in (PartnerApplicationStatus.APPROVED, PartnerApplicationStatus.REJECTED):
            raise AccessError("APPLICATION_ALREADY_DECIDED", 400)
        contact = app.applicant_contact
        company = app.company
        has_people = company is not None and bool(_company_people(app, company))
        if company is None or (contact is None and not has_people):
            raise AccessError("CONTRACT_NOT_SENT", 400)
        email = email or (app.email or "").strip().lower()
        if not email:
            raise AccessError("CANDIDATE_EMAIL_REQUIRED", 400)
        # SEC-ERP-1: in a company with people of its own an application neither adds a person nor changes an address
        if has_people and (contact is None or (contact.email or "").strip().lower() != email):
            raise _access_refusal(app, company)
        app.email = email
        app.save(update_fields=["email", "updated_at"])
        if (contact.email or "").strip().lower() != email:
            contact.email = email
            with persons.edited_by(user):
                contact.save(update_fields=["email"])
        outcome = invite_contact(contact, actor=user, channel="email", language=contact.language)
        if outcome.error:
            raise AccessError(outcome.error)
        record(
            user,
            entity="partner_application",
            instance=app,
            event="candidate_invited",
            action="Кандидат приглашён в Кабинет",
            before=None,
            after={"email_set": True},
            detail=app.company_name,
        )
    return get_application(app.pk, user)


def approve_application(pk: int, data: dict, user, *, archive: bool = False, signed_on=None) -> dict:
    """Одобрить заявку. `archive` (ОСН-1): бумажный пакет подписан раньше — согласия кандидата и скана не ждём, приглашение
    и письма не отправляем; срок договора считается от `signed_on` (реальная дата подписи), а не от сегодняшнего дня."""
    contract_number = (data.get("contract_number") or "").strip()
    if not contract_number:
        raise AccessError("CONTRACT_NUMBER_REQUIRED", 400)
    kind = data.get("kind") or ""
    override_reason = (data.get("override_reason") or "").strip()

    try:
        with transaction.atomic(), pghistory.context(user=getattr(user, "pk", None), source="partner_application"):
            app = PartnerApplication.objects.select_for_update().filter(pk=pk).first()
            if app is None:
                raise AccessError("NOT_FOUND", 404)
            if app.status == PartnerApplicationStatus.APPROVED:
                raise AccessError("APPLICATION_ALREADY_APPROVED", 400)
            if app.status == PartnerApplicationStatus.REJECTED:
                raise AccessError("APPLICATION_ALREADY_DECIDED", 400)
            # Без согласия кандидата — только явный обход с причиной в журнале и только после отправки договора (FX-1)
            bypassed_agreement = app.status != PartnerApplicationStatus.CANDIDATE_AGREED and not archive
            may_bypass = app.status == PartnerApplicationStatus.CONTRACT_SENT and override_reason
            if bypassed_agreement and not may_bypass:
                raise AccessError("CANDIDATE_AGREEMENT_REQUIRED", 400)

            # ПК-1: «Отметить: подписан» — скан ИЛИ заметка (скан не обязателен); договор подготовлен в системе
            signed_note = (data.get("signed_note") or "").strip()[:1000]
            if app.contract_source and not archive and not app.signed_scan and not (signed_note or override_reason):
                raise AccessError("SIGNED_PROOF_REQUIRED", 400)

            # 1. Компания: выбранная сотрудником, уже привязанная или новая
            target_kind = kind if kind in PartnerKind.values else app.kind
            company = _chosen_company(app, data) or _create_company(app, target_kind)

            lock_company(company.pk)

            # 2. Поиск или создание контакта
            contact = _applicant_contact(app, company, user)

            # 3. Отношение партнёра
            now = timezone.now()
            rel = CompanyRelationship.objects.select_for_update().filter(company=company, role=ROLE).first()
            if rel is not None and rel.status == RelationshipStatus.SUSPENDED:
                # Приостановку снимает только решение в карточке поставщика, не одобрение заявки (FX-1)
                raise AccessError("PARTNER_SUSPENDED")
            contract_date = (
                data.get("contract_date")
                or app.contract_date
                or (rel.contract_date if rel else None)
                or timezone.localdate()
            )
            if rel is None:
                rel = CompanyRelationship(
                    company=company,
                    role=ROLE,
                    kind=target_kind,
                    responsible=user,
                    invited_by=user,
                    invited_at=now,
                    modules=list(PARTNER_DEFAULT_TOGGLEABLE),
                    contract_number=contract_number,
                    contract_date=contract_date,
                    status=(
                        RelationshipStatus.ACTIVE
                        if app.source == PartnerApplicationSource.CLIENT_CABINET or (contact and contact.last_login_at)
                        else RelationshipStatus.INVITED
                    ),
                )
                # Кто уже входил в кабинет (как клиент), второго «первого входа» не ждёт: партнёрский раздел открыт сразу
                if app.source == PartnerApplicationSource.CLIENT_CABINET or (contact and contact.last_login_at):
                    rel.activated_at = now
                rel.save()
            else:
                if rel.status == RelationshipStatus.INVITED:
                    rel.invited_by = user
                    rel.invited_at = now
                    # Пустые модули — временный вход кандидата; настроенные сотрудником не перезаписываем (FX-1)
                    if not rel.modules:
                        rel.modules = list(PARTNER_DEFAULT_TOGGLEABLE)
                rel.kind = target_kind
                rel.contract_number = contract_number
                rel.contract_date = contract_date
                rel.status = RelationshipStatus.ACTIVE
                if not rel.activated_at:
                    rel.activated_at = now
                rel.save()

            # 4. Завершение заявки
            app.company = company
            app.applicant_contact = contact
            app.status = PartnerApplicationStatus.APPROVED
            app.contract_number = contract_number
            app.contract_date = contract_date
            app.reviewed_by = user
            app.reviewed_at = now
            app.signed_note = signed_note
            app.signed_marked_at = now
            # Срок договора считается в момент отметки по правилу компании (ДС-1, тот же сервис, что у клиентов)
            from crm.services.contract_term import apply_to_package, apply_to_partner_application

            apply_to_partner_application(app, signed_on=signed_on or timezone.localdate())
            apply_to_package(app, signed_on=signed_on or timezone.localdate())
            app.from_archive = archive

            # 5. Приглашение и интеграция с CRM
            if (
                not archive
                and app.source != PartnerApplicationSource.CLIENT_CABINET
                and _may_invite(app, contact)
                and not contact.last_login_at
                and (contact.email or "").strip()
            ):
                outcome = invite_contact(contact, actor=user, channel="email", language=contact.language)
                if outcome.error and "ALREADY" not in outcome.error:
                    raise _Undo(outcome.error)

            request_client_in_crm(company, user)

            app.save()

            after = {"status": app.status, "company": company.pk, "contract_number": contract_number}
            if signed_note:
                after["signed_note"] = signed_note
            if archive:
                record(
                    user,
                    entity="partner_application",
                    instance=app,
                    event="approved_from_archive",
                    action="Пакет кандидата в партнёры внесён из архива",
                    before=None,
                    after={**after, "signed_on": str(signed_on)},
                    detail=app.company_name,
                )
            elif bypassed_agreement:
                record(
                    user,
                    entity="partner_application",
                    instance=app,
                    event="approved_without_agreement",
                    action="Заявка кандидата в партнёры одобрена без согласия кандидата",
                    before=None,
                    after={**after, "override_reason": override_reason},
                    detail=app.company_name,
                    level="WARNING",
                )
            else:
                record(
                    user,
                    entity="partner_application",
                    instance=app,
                    event="approved",
                    action="Заявка кандидата в партнёры одобрена",
                    before=None,
                    after=after,
                    detail=app.company_name,
                )
    except _Undo as undo:
        code = str(undo)
        raise AccessError(code) from None

    return get_application(app.pk, user)


@transaction.atomic
def _store_archive_package(app: PartnerApplication, data: dict, files: dict, number: str, signed_on) -> None:
    """Документы пакета, подписанные на бумаге: настоящая дата подписи и скан — по каждому; неполные данные допустимы."""
    from django.core.exceptions import ValidationError
    from django.core.files.base import ContentFile
    from documents.models.documents import BaseRole
    from parties.models import PartnerApplicationDocument

    from core.validators import validate_scan_upload

    plan = contract_step.package_plan()
    app.package_documents.all().delete()
    primary = next((i for i in plan if i["role"] == "partnership"), plan[0] if plan else None)
    for position, item in enumerate(plan):
        tpl = item["template"]
        role = item["role"]
        row = PartnerApplicationDocument(
            application=app,
            base_role=role,
            template=tpl,
            template_edition=tpl.edition if tpl else 1,
            title=tpl.name if tpl else str(BaseRole(role).label),
            number=number if item is primary else f"{number}/{position + 1}",
            position=position,
            signed_on=data.get(f"signed_on_{role}") or signed_on,
            from_archive=True,
        )
        scan = files.get(f"scan_{role}")
        if scan is not None:
            try:
                validate_scan_upload(scan)
            except ValidationError:
                raise AccessError("SCAN_INVALID") from None
            payload = scan.read()
            row.signed_scan.save(scan.name, ContentFile(payload), save=False)
            if item is primary:
                app.signed_scan.save(scan.name, ContentFile(payload), save=False)
                app.signed_scan_at = timezone.now()
        row.save()
    if primary is not None and primary["template"] is not None:
        app.contract_template = primary["template"]
        app.contract_source = PartnerContractSource.TEMPLATE
    else:
        app.contract_source = PartnerContractSource.UPLOAD
    app.contract_language = app.language if app.language in LANGUAGES else "ru"


def record_from_archive(pk: int, data: dict, files: dict, user) -> dict:
    """«Уже подписано на бумаге» (ОСН-1, правило владельца 26.11 о прошлом): пакет записывается подписанным сразу, с реальными
    датами и сканами, без Кабинета и уведомлений; пометка «внесено из архива». Номер — прежний, если задан."""
    signed_on = data.get("signed_on")
    if not isinstance(signed_on, date) or signed_on > timezone.localdate():
        raise AccessError("SIGNED_ON_INVALID")
    for role in ("partnership", "nda", "offer"):
        own = data.get(f"signed_on_{role}")
        if own is not None and (not isinstance(own, date) or own > timezone.localdate()):
            raise AccessError("SIGNED_ON_INVALID")
    with transaction.atomic():
        app = PartnerApplication.objects.select_for_update().filter(pk=pk).first()
        if app is None:
            raise AccessError("NOT_FOUND", 404)
        if app.status in (PartnerApplicationStatus.APPROVED, PartnerApplicationStatus.REJECTED):
            raise AccessError("APPLICATION_ALREADY_DECIDED", 400)
        number = (data.get("contract_number") or "").strip() or app.contract_number
        if not number:
            from portal.services import partner_contract as contract_service

            number = contract_service.generate_partner_contract_number(app.pk)
        app.contract_number = number
        app.contract_date = signed_on
        app.save()
        _store_archive_package(app, data, files, number, signed_on)
        app.save()
        approve_data = {
            "contract_number": number,
            "contract_date": signed_on,
            "signed_note": (data.get("note") or "").strip()[:1000],
            "company_id": data.get("company_id"),
            "create_new_company": bool(data.get("create_new_company")),
        }
        return approve_application(pk, approve_data, user, archive=True, signed_on=signed_on)


def _close_candidate_access(app: PartnerApplication) -> None:
    """Отклонённый кандидат не становится партнёром первым входом (FX-1): временный вход снимается, приглашённое сотрудником
    отношение приостанавливается. Действующего партнёра отклонение новой заявки не меняет."""
    if not app.company_id:
        return
    invited = CompanyRelationship.objects.filter(
        company_id=app.company_id, role=ROLE, status=RelationshipStatus.INVITED
    )
    invited.filter(modules=[]).delete()
    invited.update(status=RelationshipStatus.SUSPENDED, suspended_at=timezone.now())
    _archive_created_contact(app)


def _archive_created_contact(app: PartnerApplication) -> None:
    """Контакт, заведённый этой заявкой, снимается (решение архитектора, #427): вход читает `active_contact_q`.

    Существующий контакт компании не трогаем, как и связанный с CRM или с другой неотклонённой заявкой.
    """
    contact = app.applicant_contact
    if contact is None or not app.applicant_contact_created or contact.is_archived:
        return
    other_application = PartnerApplication.objects.filter(applicant_contact=contact).exclude(pk=app.pk)
    if other_application.exclude(status=PartnerApplicationStatus.REJECTED).exists():
        return
    if CrmContactMapping.objects.filter(contact=contact).exists():
        return
    contact.archived_at = timezone.now()
    contact.can_act = False
    contact.is_admin = False
    contact.save(update_fields=["archived_at", "can_act", "is_admin"])


def reject_application(pk: int, data: dict, user) -> dict:
    rejected_reason = (data.get("rejected_reason") or "").strip()
    if not rejected_reason:
        raise AccessError("REJECTED_REASON_REQUIRED", 400)

    with transaction.atomic():
        app = PartnerApplication.objects.select_for_update().filter(pk=pk).first()
        if app is None:
            raise AccessError("NOT_FOUND", 404)
        if app.status in (PartnerApplicationStatus.APPROVED, PartnerApplicationStatus.REJECTED):
            raise AccessError("APPLICATION_ALREADY_DECIDED", 400)

        app.status = PartnerApplicationStatus.REJECTED
        app.rejected_reason = rejected_reason
        app.reviewed_by = user
        app.reviewed_at = timezone.now()
        app.save()
        _close_candidate_access(app)

        record(
            user,
            entity="partner_application",
            instance=app,
            event="rejected",
            action="Заявка кандидата в партнёры отклонена",
            before=None,
            after={"status": app.status, "rejected_reason": rejected_reason},
            detail=app.company_name,
        )
    return get_application(app.pk, user)
