"""Роли компании — один источник правды (КОНТР-1б, ADR-0022, ADR-0028).

Компания держит СПИСОК ролей, у каждой своё состояние; роли не сливаются и не угадываются по тому, как компания попала в
систему:

* `client` — состояние `active`, когда компания клиент по фактам (`accounts.services.clients.client_book_q`);
* `partner` — `application` (заявка на подключение рассматривается), `invited` (+ `invite_unsent: true`, если письмо-приглашение не ушло:
  «приглашён» — только пока письмо не отвергнуто, ui-standard §18), `active`, `suspended`; плюс вид партнёра
  (`kind`: изготовитель, поставщик, принципал…) — метка, на права не влияет.

Карточка контрагента, список «Контрагенты», «Люди» и блок «Доступ в кабинет» читают роли отсюда. Здесь же — действие «Не клиент»
(`remove_client_role`): компанию завели клиентом по ошибке, сотрудник снимает роль на месте. Заявки, заведённые по ошибке,
закрываются с причиной «Оформлена по ошибке» (остаются в журнале, из открытых списков и очереди уходят), контакты остаются, а
то, что им открыто в кабинете, следует оставшимся ролям. Настоящая история клиента (КП, договоры, счета) не блокирует действие:
она показывается списком, решает сотрудник. Для оболочки ERP — `dry_run=True` возвращает, что изменится; в ответе нет
персональных данных (только числа и номера заявок).
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone
from parties.models import (
    Company,
    CompanyRelationship,
    CompanyType,
    Contact,
    PartnerApplication,
    PartnerApplicationStatus,
    RelationshipRole,
    RelationshipStatus,
    active_contact_q,
)

from accounts.constants import CompanyTypeCode
from accounts.services.clients import client_book_q
from catalog.desk.audit import record

PENDING_APPLICATION = (
    PartnerApplicationStatus.SUBMITTED,
    PartnerApplicationStatus.CONTRACT_SENT,
    PartnerApplicationStatus.CANDIDATE_AGREED,
)
#: Причина закрытия заявки, заведённой по ошибке (справочник `request-close-reasons`)
MISTAKE_REASON = "ERROR"


def invitation_unsent(company_id: int) -> bool:
    """Все ждущие входа контакты компании приглашены письмом, которое не ушло (отказ почты, почта не настроена).

    Тот же факт, что в блоке «Доступ в кабинет» (`portal.desk.service.contact_row`, `invite_mail`): тег в шапке карточки и
    блок не расходятся. Нет ждущих контактов (вход кандидата без письма) — не «не ушло»."""
    from portal.desk.service import _invite_mail

    waiting = Contact.objects.filter(
        active_contact_q(), company_id=company_id, invited_at__isnull=False, last_login_at__isnull=True
    )
    letters = [_invite_mail(c) for c in waiting]
    return bool(letters) and all(m is not None and m["state"] == "failed" for m in letters)


def role_states_for(ids) -> dict[int, list[dict[str, Any]]]:
    """Роли пачки компаний: `[{role, state, kind}]`, порядок — клиент, партнёр; пустой список — ролей нет.

    Три запроса на пачку, а не на строку: годится и для списков."""
    ids = list(ids)
    clients = set(Company.objects.filter(client_book_q(), pk__in=ids).values_list("pk", flat=True))
    relationships = {
        rel.company_id: rel
        for rel in CompanyRelationship.objects.filter(company__in=ids, role=RelationshipRole.PARTNER)
        .exclude(status=RelationshipStatus.TERMINATED)
        .order_by("pk")
    }
    pending: dict[int, str] = {}
    for company_id, kind in (
        PartnerApplication.objects.filter(company__in=ids, status__in=PENDING_APPLICATION)
        .order_by("pk")
        .values_list("company_id", "kind")
    ):
        pending[company_id] = kind
    out: dict[int, list[dict[str, Any]]] = {}
    for pk in ids:
        states: list[dict[str, Any]] = []
        if pk in clients:
            states.append({"role": "client", "state": "active", "kind": None})
        rel = relationships.get(pk)
        kind = (rel.kind if rel and rel.kind else None) or pending.get(pk)
        if rel is not None and rel.status in (RelationshipStatus.ACTIVE, RelationshipStatus.SUSPENDED):
            states.append({"role": "partner", "state": rel.status, "kind": kind})
        elif pk in pending:
            states.append({"role": "partner", "state": "application", "kind": kind})
        elif rel is not None:
            state: dict[str, Any] = {"role": "partner", "state": "invited", "kind": kind}
            if invitation_unsent(pk):
                state["invite_unsent"] = True
            states.append(state)
        out[pk] = states
    return out


def role_states(company: Company) -> list[dict[str, Any]]:
    return role_states_for([company.pk])[company.pk]


def has_role(states: list[dict[str, Any]], role: str) -> bool:
    """Роль «держится»: у партнёра приостановленное отношение ролью не считается (вход закрыт, в списках — «Приостановлен»)."""
    return any(s["role"] == role and s["state"] != "suspended" for s in states)


def cabinet_truth(company: Company) -> dict[str, Any]:
    """Что с кабинетом на самом деле: открыт ли, когда входили, кем (роли) и что видят (раздел)."""
    from portal.services.access import company_access

    roles, _modules = company_access(company.pk)
    contacts = Contact.objects.filter(active_contact_q(), company=company)
    last_login = max((c.last_login_at for c in contacts if c.last_login_at), default=None)
    states = role_states(company)
    partner = next((s for s in states if s["role"] == "partner"), None)
    if "partner" in roles and "client" in roles:
        sees = "both"
    elif "client" in roles:
        sees = "client"
    elif "partner" in roles:
        sees = "application" if partner and partner["state"] == "application" else "partner"
    else:
        sees = "none"
    return {
        "opened": bool(roles),
        "roles": list(roles),
        "sees": sees,
        "last_login_at": last_login,
        "logged_in_contacts": sum(1 for c in contacts if c.last_login_at),
    }


# ── «Клиент» ────────────────────────────────────────────────────────────────────────────────────────────────────────


def ensure_client_role(company: Company, *, actor=None, source: str = "request") -> bool:
    """Любая заявка компании делает её клиентом (КЛИЕНТ-1): роль `client` выдаётся здесь, один раз и одним способом, а не
    типом «наугад» там, где компанию завели. Компания, заведённая мастером заявки из лида «организацией», иначе оставалась
    без входа в Кабинет. Тип добавляется к имеющимся (поставщик остаётся поставщиком); повтор ничего не делает.
    У компании с отношением «партнёр» роль не выдаётся — её даёт подтверждённая связь (PART-CRM). Возвращает `True`, если роль выдана сейчас (тогда запись в журнале).
    """
    if company.types.filter(code=CompanyTypeCode.CLIENT).exists():
        return False
    if (
        CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER)
        .exclude(status=RelationshipStatus.TERMINATED)
        .exists()
    ):
        # Партнёр становится клиентом только после подтверждённой связи с клиентом CRM (PART-CRM): заявка этого не заменяет
        return False
    client_type, _ = CompanyType.objects.get_or_create(code=CompanyTypeCode.CLIENT, defaults={"name": "Клиент"})
    company.types.add(client_type)
    record(
        actor if getattr(actor, "pk", None) else None,
        entity="company",
        instance=company,
        event="client_role_granted",
        action="Компании выдана роль «Клиент»: по ней создана заявка",
        before={"client": False},
        after={"client": True, "source": source},
        detail=company.name,
    )
    return True


def set_contact_right(contact: Contact, can_act: bool, *, actor) -> bool:
    """«Может подтверждать» контакта клиента (КЛИЕНТ-1): без права контакт в Кабинете только смотрит. Одно место для
    Платформы; запись в журнале с компанией и именем контакта. Повтор с тем же значением ничего не пишет."""
    if contact.can_act == can_act:
        return False
    contact.can_act = can_act
    contact.save(update_fields=["can_act", "updated_at"])
    record(
        actor,
        entity="company",
        instance=contact.company,
        event="contact_right_changed",
        action=("Контакту дано право подтверждать" if can_act else "У контакта снято право подтверждать"),
        before={"can_act": not can_act},
        after={"can_act": can_act},
        detail=f"{contact.name} · {contact.company.name}",
    )
    return True


# ── «Не клиент» ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _deals(company: Company):
    from sales.models import Deal

    return Deal.objects.filter(company=company).select_related("stage")


def client_role_plan(company: Company) -> dict[str, Any]:
    """Что сделает «Не клиент» и что в этой компании настоящее. Ничего не меняет, персональных данных нет."""
    from finance.models import Invoice
    from sales.models import Contract, Quote

    from crm.constants import QuoteStatusCode
    from crm.services import calculation

    open_requests, kept_requests = [], []
    for deal in _deals(company).filter(is_project=False).order_by("pk"):
        stage = deal.stage.code if deal.stage_id else "DRAFT"
        if stage not in calculation.CLOSABLE_STAGES:
            continue
        if calculation.quote_sent_to_client(deal):
            kept_requests.append(deal.number or f"#{deal.pk}")
        else:
            open_requests.append(deal.number or f"#{deal.pk}")
    quotes_sent = Quote.objects.filter(
        deal__company=company,
        status__code__in=(QuoteStatusCode.SENT, QuoteStatusCode.APPROVED, QuoteStatusCode.WITHDRAWN),
    ).count()
    history = {
        "quotes_sent": quotes_sent,
        "contracts": Contract.objects.filter(deal__company=company).count(),
        "invoices": Invoice.objects.filter(deal__company=company).count(),
        "projects": _deals(company).filter(is_project=True).count(),
    }
    contacts = Contact.objects.filter(active_contact_q(), company=company)
    states = role_states(company)
    return {
        "company_id": company.pk,
        "is_client": has_role(states, "client"),
        "has_client_type": company.types.filter(code=CompanyTypeCode.CLIENT).exists(),
        "has_crm_link": hasattr(company, "crm_client_mapping"),
        # клиентский след при любом состоянии роли (NOT-CLIENT-TAIL): тип «Клиент», связь с клиентом CRM (роль могла
        # быть снята раньше — запись клиента в CRM осталась) или открытая клиентская заявка; действие снимает связь
        "has_client_record": bool(open_requests)
        or company.types.filter(code=CompanyTypeCode.CLIENT).exists()
        or hasattr(company, "crm_client_mapping"),
        "requests_to_close": open_requests,
        "requests_kept": kept_requests,
        "history": history,
        "has_history": any(history.values()) or bool(kept_requests),
        "contacts": contacts.count(),
        "contacts_with_cabinet": contacts.filter(last_login_at__isnull=False).count(),
        "remaining_roles": [s for s in states if s["role"] != "client"],
    }


def ensure_candidate_entry(company: Company, app: PartnerApplication | None, actor) -> bool:
    """Заявка на подключение партнёром рассматривается, а отношения нет — временный вход кандидата, тот же, что при отправке
    договора (отношение `partner` «приглашён», только обязательные модули): человек видит заявку, а не пустой кабинет.
    Есть отношение (любое) или заявки нет — ничего не делает."""
    if app is None:
        app = PartnerApplication.objects.filter(company=company, status__in=PENDING_APPLICATION).order_by("-pk").first()
    if app is None or CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER).exists():
        return False
    person = actor if getattr(actor, "pk", None) else None
    CompanyRelationship.objects.create(
        company=company,
        role=RelationshipRole.PARTNER,
        kind=app.kind,
        responsible=person,
        invited_by=person,
        invited_at=timezone.now(),
        modules=[],
        contract_number=app.contract_number,
        contract_date=app.contract_date,
        status=RelationshipStatus.INVITED,
    )
    return True


@transaction.atomic
def release_crm_client(company: Company, actor=None) -> bool:
    """Снять сопоставление компании с клиентом CRM (NOT-CLIENT-TAIL): запись клиента в CRM — клиентский след, и «Не клиент»
    её убирает. Сопоставление и связи контактов удаляются здесь, CRM получает `company.client_role_removed` (в той же
    транзакции — через outbox) и снимает `erp_company_id`, убирая клиента из своих списков. Контакты компании остаются
    (это люди компании, а не клиентская запись). Нет сопоставления — ничего не делает, события нет."""
    from integration.bus import get_bus
    from integration.models import CrmClientMapping, CrmContactMapping
    from integration.services.event_builders import build_actor, event_type_name

    mapping = CrmClientMapping.objects.filter(company=company).first()
    if mapping is None:
        return False
    crm_client_id = mapping.crm_client_id
    CrmContactMapping.objects.filter(contact__company=company).delete()
    mapping.delete()
    # `company.crm_client_mapping` в кэше экземпляра больше не правда
    company.__dict__.pop("crm_client_mapping", None)
    get_bus().publish(
        event_type_name("company.client_role_removed"),
        {
            "erp_company_id": company.pk,
            "crm_client_id": crm_client_id,
            "actor": build_actor(
                user=actor if getattr(actor, "pk", None) else None,
                actor_type="staff" if getattr(actor, "pk", None) else "system",
            ),
        },
        subject=f"company/{company.pk}",
    )
    return True


@transaction.atomic
def remove_client_role(company: Company, *, actor=None, dry_run: bool = False) -> dict[str, Any]:
    """«Не клиент»: снять роль клиента, поставленную по ошибке. `dry_run=True` — только отчёт, ничего не меняется.

    Повтор безопасен. Что делает: закрывает открытые заявки без отправленных клиенту КП причиной «Оформлена по ошибке»
    (запись и журнал остаются, из списков и очереди они уходят); снимает тип `CLIENT`; помечает компанию (`client_role_removed_at`);
    снимает сопоставление с клиентом CRM и просит CRM убрать клиента (`release_crm_client`, событие шины); если заявка на подключение партнёром ещё
    рассматривается, а входа нет — оставляет контактам вход кандидата, чтобы они видели «заявка рассматривается». Настоящая
    история (КП, договоры, счета) в ответе (`history`, `requests_kept`) — действие её не блокирует и не стирает."""
    from sales.models import DealCloseReason

    from crm.services import calculation

    company = Company.objects.select_for_update().get(pk=company.pk)
    plan = client_role_plan(company)
    plan["dry_run"] = dry_run
    if dry_run:
        return plan
    leftover = bool(plan["requests_to_close"])
    if (
        company.client_role_removed_at is not None
        and not plan["is_client"]
        and not plan["has_client_type"]
        and not plan["has_crm_link"]
        and not leftover
    ):
        # повтор: роль уже снята, ничего не осталось — ни даты, ни второй записи в журнале
        plan.update(dry_run=False, requests_closed=[], candidate_entry=False, remaining_roles=role_states(company))
        return plan
    closed: list[str] = []
    reason = DealCloseReason.objects.filter(code=MISTAKE_REASON).first()
    # роль могла быть выключена раньше, а открытые заявки остались (NOT-CLIENT-TAIL): добираем их тем же действием
    for deal in _deals(company).filter(is_project=False).order_by("pk"):
        stage = deal.stage.code if deal.stage_id else "DRAFT"
        if stage not in calculation.CLOSABLE_STAGES or calculation.quote_sent_to_client(deal):
            continue
        if reason is not None:
            calculation.close_deal_as(deal, actor if getattr(actor, "pk", None) else None, reason)
            closed.append(deal.number or f"#{deal.pk}")
    company.types.remove(*company.types.filter(code=CompanyTypeCode.CLIENT))
    if company.client_role_removed_at is None:
        company.client_role_removed_at = timezone.now()
        company.client_role_removed_by = actor if getattr(actor, "pk", None) else None
        company.save(update_fields=["client_role_removed_at", "client_role_removed_by"])
    crm_released = release_crm_client(company, actor)
    entry = ensure_candidate_entry(company, None, actor)
    record(
        actor,
        entity="company",
        instance=company,
        event="client_role_removed",
        action="Роль «Клиент» снята: компания заведена клиентом по ошибке",
        before={"client": True},
        after={
            "client": False,
            "requests_closed": closed,
            "history": plan["history"],
            "candidate_entry": entry,
            "crm_client_released": crm_released,
        },
        detail=company.name,
        level="WARNING" if plan["has_history"] else "INFO",
    )
    plan.update(
        dry_run=False,
        requests_closed=closed,
        candidate_entry=entry,
        remaining_roles=[s for s in role_states(company)],
        is_client=False,
        has_client_record=False,
    )
    return plan
