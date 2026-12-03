"""«Создать заявку» из импорта типа «заявка» (ADR-0034 §3, ИМП-2В): компания и человек берутся из записей, строки — из проверенных.

Ничего не вписывается там, где запись уже есть (ADR-0028): компанию выбирает человек из кандидатов сопоставителя
(единственное надёжное совпадение подставляется само, но применить его — тоже его нажатие), человека — из списка людей
компании; нет подходящего — он заводится из подписи письма, а не из набранного вручную текста. Единицы — по справочнику
(`core.units`), как в КП и прайсе; не узнали — текст остаётся как написан, строка помечена, применение не блокируется.

Импорт ничего не отправляет наружу (ADR-0034 §3): событие `request.created` не публикуется, потому что бот CRM отвечает на
него клиентом «Заявка принята». Заявка заводится в ERP тем же `create_request_deal`, что и заявки Кабинета и бота;
если резолюция не нужна и есть кому считать, расчёт встаёт сразу (внутреннее задание сотруднику, без писем).
"""

from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction

from ..models import ImportDraft
from .import_applied import REQUEST_TYPE, AppliedRecords, crm_user_id_of

MAX_LINE_CHARS = 1000
CONTACT_FROM_LETTER = "from_letter"


def _values(row_data: dict) -> dict:
    return row_data.get("values", {})


def _text(values: dict, key: str) -> str:
    value = values.get(key)
    return "" if value is None else str(value).strip()


def unit_of(values: dict, resolve) -> dict | None:
    """Единица строки по справочнику: код единицы, который назвала модель, иначе написание текстом; `None` — единицы нет."""
    from core.models import UnitOfMeasure

    code, text = _text(values, "unit_code"), _text(values, "unit")
    if code:
        unit = UnitOfMeasure.objects.filter(code__iexact=code, is_active=True).first()
        if unit is not None:
            return {"code": unit.code, "label": unit.name}
    if text:
        matched = resolve(text)
        if matched:
            return {"code": matched[0], "label": matched[1]}
    return None


def unit_problem(values: dict, resolve) -> bool:
    """Единица написана, а справочник её не узнал: предупреждение, не отказ."""
    return bool(_text(values, "unit")) and unit_of(values, resolve) is None


def _fields(draft: ImportDraft) -> dict:
    return (draft.recognized_header or {}).get("fields", {})


def _field(draft: ImportDraft, key: str) -> str:
    return str((_fields(draft).get(key) or {}).get("value") or "").strip()


def _contact_view(contact) -> dict:
    return {
        "id": contact.pk,
        "name": contact.name,
        "position": contact.position,
        "phone": contact.phone,
        "email": contact.email,
    }


def letter_person(draft: ImportDraft) -> dict | None:
    """Кто подписал письмо, как прочитано: имя, должность, телефон, почта (почта — только если в письме она одна)."""
    name = _field(draft, "contact_name")
    if not name:
        return None
    emails = (draft.recognized_header or {}).get("emails") or []
    return {
        "name": name,
        "position": _field(draft, "contact_position"),
        "phone": _field(draft, "contact_phone"),
        "email": emails[0] if len(emails) == 1 else "",
    }


def chosen_company(draft: ImportDraft):
    """Компания заявки: выбранная человеком, иначе единственное надёжное совпадение сопоставителя. `(компания, источник)`."""
    from parties.models import Company

    header = draft.header or {}
    chosen = header.get("company_id")
    if chosen:
        company = Company.objects.filter(pk=chosen, archived_at__isnull=True).first()
        return (company, "chosen") if company is not None else (None, None)
    party = (draft.recognized_header or {}).get("party") or {}
    if party.get("state") == "matched" and party.get("company_id"):
        company = Company.objects.filter(pk=party["company_id"], archived_at__isnull=True).first()
        if company is not None:
            return company, "matched"
    return None, None


def find_contact(company, person: dict | None):
    """Человек компании: выбранный явно (`contact_id`) проверяет вызывающий; здесь — тот же человек из письма по почте, затем по
    имени без учёта регистра; иначе `None`."""
    if not person:
        return None
    people = company.contacts.filter(archived_at__isnull=True)
    if person["email"]:
        found = people.filter(email__iexact=person["email"]).first()
        if found is not None:
            return found
    return people.filter(name__iexact=person["name"]).first()


def target(draft: ImportDraft) -> dict:
    """Что будет создано и для кого: компания, человек (и откуда он), люди компании для выбора, суть заявки."""
    company, source = chosen_company(draft)
    person = letter_person(draft)
    data: dict[str, Any] = {
        "company": None,
        "contact": None,
        "contacts": [],
        "from_letter": person,
        "summary": summary_of(draft),
    }
    if company is None:
        return data
    data["company"] = {"id": company.pk, "name": company.name, "inn": company.inn or "", "source": source}
    contacts = list(company.contacts.filter(archived_at__isnull=True).order_by("-is_primary", "name"))
    data["contacts"] = [_contact_view(contact) for contact in contacts]
    chosen_id = (draft.header or {}).get("contact_id")
    contact = next((c for c in contacts if c.pk == chosen_id), None) if chosen_id else None
    if contact is not None:
        data["contact"] = {**_contact_view(contact), "source": "chosen"}
    else:
        existing = find_contact(company, person)
        if existing is not None:
            data["contact"] = {**_contact_view(existing), "source": "letter_match"}
        elif person is not None:
            data["contact"] = {**person, "id": None, "source": CONTACT_FROM_LETTER}
        elif contacts:
            primary = contacts[0]
            data["contact"] = {**_contact_view(primary), "source": "primary"}
    return data


def summary_of(draft: ImportDraft) -> str:
    """Суть заявки: что прочитано из письма (суть, тема), иначе имена принятых строк."""
    from .review import accepted_row

    text = _field(draft, "summary") or _field(draft, "subject")
    if text:
        return text
    names = [_text(_values(row.data), "name") for row in draft.rows.all() if accepted_row(row.data)]
    return "; ".join(name for name in names if name)[:300] or draft.file_name


def line_text(values: dict) -> str:
    """Текст строки заявки: наименование, затем артикул, ГОСТ и примечание клиента, если их в названии нет."""
    name = _text(values, "name")
    parts = [name]
    for key, prefix in (("mpn", "арт. "), ("gost_drawing", ""), ("note", "")):
        extra = _text(values, key)
        if extra and extra.lower() not in name.lower():
            parts.append(f"{prefix}{extra}")
    return ", ".join(part for part in parts if part)[:MAX_LINE_CHARS]


def _quantity(values: dict) -> Decimal | None:
    text = _text(values, "quantity").replace(" ", "").replace(",", ".")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return number.quantize(Decimal("0.001")) if 0 < number < Decimal("1000000000") else None


def _ensure_contact(company, draft: ImportDraft, tgt: dict, user):
    """Человек заявки: выбранный или найденный в компании, иначе заводится из подписи письма (ADR-0028: человек — запись
    списка людей компании, не текст). Нет ни того, ни другого — главный человек компании или никто."""
    from parties.models import Contact

    contact = tgt["contact"]
    if contact is None:
        return None, False
    if contact["id"] is not None:
        return company.contacts.filter(pk=contact["id"]).first(), False
    created = Contact.objects.create(
        company=company,
        name=contact["name"][:255],
        position=contact["position"][:255],
        phone=contact["phone"][:50],
        email=contact["email"],
        is_primary=not company.contacts.filter(archived_at__isnull=True).exists(),
        created_by=user,
    )
    return created, True


def apply(import_id: uuid.UUID, user, draft: ImportDraft, rows: list[dict]) -> dict:
    """Заявка, её строки и (если нужно) человек; вызывать внутри транзакции и под блокировкой черновика (`review.apply`)."""
    from integration.services.request_deal import create_request_deal
    from integration.services.stages import initial_fsm_stage
    from portal.models import PortalRequestLine
    from portal.services.requests import _client_manager

    from core.units import unit_resolver
    from crm.models import ActivityLog

    from .review import ReviewError

    tgt = target(draft)
    if tgt["company"] is None:
        raise ReviewError("company_required", 422)
    from parties.models import Company

    company = Company.objects.get(pk=tgt["company"]["id"])
    with transaction.atomic():
        contact, contact_created = _ensure_contact(company, draft, tgt, user)
        summary = tgt["summary"]
        deal = create_request_deal(
            company=company,
            summary=summary,
            contact=contact,
            manager=_client_manager(company) or user,
            stage=initial_fsm_stage(),
            notes=f"Заявка создана из импорта {draft.number}",
        )
        resolve = unit_resolver()
        applied = AppliedRecords()
        lines: list[Any] = []
        for position, values in enumerate(rows, start=1):
            unit = unit_of(values, resolve)
            line = PortalRequestLine.objects.create(
                deal=deal,
                text=line_text(values),
                quantity=_quantity(values),
                unit=(unit["label"] if unit else _text(values, "unit"))[:50],
                sort_order=position,
            )
            lines.append(line)
            applied.add("request_line", line.pk, line.text, "created", parent_ref=deal.number or None)
        ActivityLog.objects.create(
            deal=deal,
            action="Создана заявка из импорта",
            event_code="deal.created",
            detail=f"Заявка создана из импорта {draft.number}: {summary[:300]}",
            event_params={"source": "import", "import_number": draft.number},
        )
        _start_calculation(deal, user)
        applied.publish(import_id, REQUEST_TYPE, author_ref=crm_user_id_of(user))
    return {
        "created": len(lines),
        "request": {"id": deal.pk, "number": deal.number or f"D-{deal.pk}"},
        "company_id": company.pk,
        "contact_id": contact.pk if contact is not None else None,
        "contact_created": contact_created,
    }


def _start_calculation(deal, user) -> None:
    """Резолюция не нужна и есть кому считать — расчёт встаёт сразу (внутреннее задание, без писем); иначе заявка ждёт."""
    from crm.services import request_resolution

    if request_resolution.required():
        return
    responsible = request_resolution.responsible_crm_user_id(deal, crm_user_id_of(user))
    if responsible is not None:
        request_resolution.start_direct_calculation(deal, responsible)
