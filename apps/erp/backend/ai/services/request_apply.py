"""«Создать заявку» из импорта типа «заявка» (ADR-0034 §3, ИМП-2В): компания и человек берутся из записей, строки — из проверенных.

Ничего не вписывается там, где запись уже есть (ADR-0028): компанию выбирает человек — даже единственный кандидат по
налоговому номеру только показан первым, а выбор — отдельное его действие (запись в `draft.header.company_id`); человека —
по почте, затем по телефону из подписи письма, имя — лишь подсказка (тёзка — не тот же человек); нет подходящего — он
заводится из подписи, если есть хоть один канал связи. Единица каждой строки — код справочника (`core.units`), выбранный
человеком или узнанный по написанию; пока у принятой строки нет кода, «Создать заявку» закрыта. Срок «Нужно к» — предложение
разбора, в заявку попадает только принятый человеком (`draft.header.needed_by`).

Импорт ничего не отправляет наружу (ADR-0034 §3): `request.created` публикуется с источником `erp` — заявка доходит до
CRM и директора (письмо по заявке или сразу расчёт, по настройке компании), а бот CRM клиенту «Заявка принята» не пишет
(заявка сотрудника в ERP клиенту не объявляется: `erp_bot_messages.ACCEPTED_SOURCES`).
Заявка заводится в ERP тем же `create_request_deal`, что и заявки Кабинета и бота, и несёт начало `import` (сама и каждая
строка). Документ прошлых дат вносится как есть: дата заявки — дата документа, событие и расчёт не запускаются.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.utils import timezone

from notifications.text_format import request_ref

from ..models import ImportDraft, ImportDraftRow
from .import_applied import REQUEST_TYPE, AppliedRecords, crm_user_id_of

MAX_LINE_CHARS = 1000
CONTACT_FROM_LETTER = "from_letter"
#: Документ старше этого срока — заявка прошлых дат: вносится как запись, процессы (расчёт, стадия) не запускаются.
HISTORICAL_AFTER_DAYS = 30
_NON_DIGITS = re.compile(r"\D")


def _values(row_data: dict) -> dict:
    return row_data.get("values", {})


def _text(values: dict, key: str) -> str:
    value = values.get(key)
    return "" if value is None else str(value).strip()


def unit_of(values: dict, resolve) -> dict | None:
    """Единица строки по справочнику: код, выбранный человеком или названный моделью, иначе написание текстом; `None` — кода нет."""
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
    """У строки нет кода справочника: «проверка не сошлась», пока человек не выберет единицу."""
    return unit_of(values, resolve) is None


def unit_options() -> list[dict]:
    """Единицы для выбора в строке: код и название справочника (код — до 8 знаков, как в строке КП)."""
    from core.models import UnitOfMeasure

    return [
        {"code": unit.code, "label": unit.name}
        for unit in UnitOfMeasure.objects.filter(is_active=True).order_by("name").only("code", "name")
        if len(unit.code) <= 8
    ]


def _fields(draft: ImportDraft) -> dict:
    return (draft.recognized_header or {}).get("fields", {})


def _field(draft: ImportDraft, key: str) -> str:
    return str((_fields(draft).get(key) or {}).get("value") or "").strip()


def _iso_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10]) if text else None
    except ValueError:
        return None


def document_date(draft: ImportDraft) -> date | None:
    """Дата документа, как прочитана (дата исходящего письма); нет — `None`, и заявка датируется днём создания."""
    return _iso_date(_field(draft, "sender_ref_date"))


def is_historical(draft: ImportDraft) -> bool:
    found = document_date(draft)
    return found is not None and (timezone.localdate() - found) > timedelta(days=HISTORICAL_AFTER_DAYS)


def proposed_needed_by(draft: ImportDraft) -> date | None:
    """«Нужно к», как предложил разбор; в заявку не попадает, пока человек его не принял."""
    return _iso_date(_field(draft, "document_due"))


def accepted_needed_by(draft: ImportDraft) -> date | None:
    return _iso_date(str((draft.header or {}).get("needed_by") or ""))


def phone_key(text: str) -> str:
    """Телефон для сравнения: последние 9 цифр («+998 90 111-22-33» и «90 111 22 33» — один номер); короче 7 цифр — не номер."""
    digits = _NON_DIGITS.sub("", text or "")
    return digits[-9:] if len(digits) >= 7 else ""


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
    """Компания заявки — только выбранная человеком (`draft.header.company_id`); сопоставитель лишь предлагает кандидатов."""
    from parties.models import Company

    chosen = (draft.header or {}).get("company_id")
    if not chosen:
        return None, None
    company = Company.objects.filter(pk=chosen, archived_at__isnull=True).first()
    return (company, "chosen") if company is not None else (None, None)


def candidates_of(draft: ImportDraft) -> list[dict]:
    """Кандидаты сопоставителя для выбора: надёжное совпадение первым, затем остальные с причиной."""
    from parties.models import Company

    party = (draft.recognized_header or {}).get("party") or {}
    found = [item for item in party.get("candidates") or [] if item.get("company_id")]
    first = party.get("company_id") if party.get("state") == "matched" else None
    found.sort(key=lambda item: item["company_id"] != first)
    alive = set(
        Company.objects.filter(pk__in=[item["company_id"] for item in found], archived_at__isnull=True).values_list(
            "pk", flat=True
        )
    )
    return [
        {
            "company_id": item["company_id"],
            "name": str(item.get("name") or ""),
            "inn": str(item.get("inn") or ""),
            "reason": str(item.get("reason") or ""),
        }
        for item in found
        if item["company_id"] in alive
    ]


def find_contact(company, person: dict | None):
    """Тот же человек компании по надёжному признаку: почта из письма (если она одна), затем телефон из подписи.

    Возвращает `(человек, признак)` или `(None, None)`. Имя сюда не входит: тёзки в одной компании — разные люди.
    """
    if not person:
        return None, None
    people = list(company.contacts.filter(archived_at__isnull=True).order_by("-is_primary", "id"))
    if person["email"]:
        for contact in people:
            if contact.email and contact.email.casefold() == person["email"].casefold():
                return contact, "email"
    wanted = phone_key(person["phone"])
    if wanted:
        for contact in people:
            if phone_key(contact.phone) == wanted:
                return contact, "phone"
    return None, None


def name_hint(company, person: dict | None):
    """Человек компании с тем же именем: подсказка для выбора, но не повод привязать заявку (другой человек с тем же именем)."""
    if not person:
        return None
    return company.contacts.filter(archived_at__isnull=True, name__iexact=person["name"]).order_by("id").first()


def _has_channel(person: dict | None) -> bool:
    return bool(person and (person["email"] or person["phone"]))


def target(draft: ImportDraft) -> dict:
    """Что будет создано и для кого: компания (выбранная), кандидаты, человек (и откуда он), срок, единицы, суть заявки."""
    company, source = chosen_company(draft)
    person = letter_person(draft)
    needed, proposed = accepted_needed_by(draft), proposed_needed_by(draft)
    data: dict[str, Any] = {
        "company": None,
        "candidates": candidates_of(draft),
        "contact": None,
        "contact_hint": None,
        "contacts": [],
        "from_letter": person,
        "summary": summary_of(draft),
        "units": unit_options(),
        "needed_by": needed,
        "needed_by_proposed": proposed if proposed != needed else None,
        "request_date": document_date(draft),
        "historical": is_historical(draft),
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
        return data
    existing, _how = find_contact(company, person)
    if existing is not None:
        data["contact"] = {**_contact_view(existing), "source": "letter_match"}
        return data
    hint = name_hint(company, person)
    if hint is not None:
        data["contact_hint"] = _contact_view(hint)
    if _has_channel(person):
        data["contact"] = {**person, "id": None, "source": CONTACT_FROM_LETTER}
    elif contacts:
        data["contact"] = {**_contact_view(contacts[0]), "source": "primary"}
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


def _ensure_contact(company, tgt: dict, user):
    """Человек заявки: выбранный или найденный в компании, иначе заводится из подписи письма (ADR-0028: человек — запись
    списка людей компании, не текст) — через `Contact.clean`: без почты и телефона записи не будет. Нет ни того, ни другого —
    главный человек компании или никто."""
    from parties.models import Contact

    contact = tgt["contact"]
    if contact is None:
        return None, False
    if contact["id"] is not None:
        return company.contacts.filter(pk=contact["id"]).first(), False
    created = Contact(
        company=company,
        name=contact["name"][:255],
        position=contact["position"][:255],
        phone=contact["phone"][:50],
        email=contact["email"],
        is_primary=not company.contacts.filter(archived_at__isnull=True).exists(),
        created_by=user,
    )
    created.clean()
    created.save()
    return created, True


def _line_origin(import_id: uuid.UUID, row: ImportDraftRow) -> dict:
    """Начало строки заявки: импорт, строка разбора, часть и страница, если разбор их знает."""
    origin: dict[str, Any] = {"import_id": str(import_id), "row": row.position}
    for key in ("part", "page"):
        if row.data.get(key) not in (None, ""):
            origin[key] = row.data[key]
    return origin


def apply(import_id: uuid.UUID, user, draft: ImportDraft, rows: list[ImportDraftRow]) -> dict:
    """Заявка, её строки и (если нужно) человек; вызывать внутри транзакции и под блокировкой черновика (`review.apply`)."""
    from integration.services.request_deal import create_request_deal
    from integration.services.stages import initial_fsm_stage
    from parties.models import Company
    from portal.models import PortalRequestLine
    from portal.services.client_manager import working_owner

    from core.units import unit_resolver
    from crm.models import ActivityLog

    from .review import ReviewError

    tgt = target(draft)
    if tgt["company"] is None:
        raise ReviewError("counterparty_required", 422)
    resolve = unit_resolver()
    without_unit = [row.position for row in rows if unit_of(_values(row.data), resolve) is None]
    if without_unit:
        raise ReviewError("unit_required", 422, rows=without_unit)
    company = Company.objects.get(pk=tgt["company"]["id"])
    with transaction.atomic():
        contact, contact_created = _ensure_contact(company, tgt, user)
        summary = tgt["summary"]
        origin = {"import_id": str(import_id), "number": draft.number}
        if getattr(user, "pk", None):
            origin["entered_by"] = user.pk  # кому сказать, если CRM не заведёт клиента (IMP-2E)
        if tgt["historical"]:
            origin["historical"] = (
                True  # реестр заявок показывает такую заявку закрытой записью: процесс прошёл вне Платформы
            )
        deal = create_request_deal(
            company=company,
            summary=summary,
            contact=contact,
            manager=working_owner(company) or user,
            actor_id=user.pk,
            stage=initial_fsm_stage(),
            notes=f"Заявка создана из импорта {draft.number}",
            origin_kind="import",
            origin_ref=origin,
            needed_by=tgt["needed_by"],
            requested_on=tgt["request_date"],
        )
        applied = AppliedRecords()
        lines: list[Any] = []
        for position, row in enumerate(rows, start=1):
            values = _values(row.data)
            unit = unit_of(values, resolve)
            if unit is None:  # проверено выше; защита от гонки правки
                raise ReviewError("unit_required", 422, rows=[row.position])
            line = PortalRequestLine.objects.create(
                deal=deal,
                text=line_text(values),
                quantity=_quantity(values),
                unit=unit["label"][:50],
                unit_code=unit["code"],
                sort_order=position,
                origin_kind="import",
                origin_ref=_line_origin(import_id, row),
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
        if not tgt["historical"]:
            _announce(deal, user, summary)
        # автор в событии — автор черновика, как в пути прайса: EDS принимает итог только от автора импорта,
        # а применить чужой черновик ERP разрешает
        applied.publish(
            import_id, REQUEST_TYPE, author_ref=draft.author_ref if draft.author_kind == "employee" else None
        )
    return {
        "created": len(lines),
        "request": {"id": deal.pk, "number": deal.number or f"D-{deal.pk}"},
        "company_id": company.pk,
        "contact_id": contact.pk if contact is not None else None,
        "contact_created": contact_created,
        "historical": tgt["historical"],
    }


@transaction.atomic
def _announce(deal, user, summary: str) -> None:
    """Заявка из импорта идёт тем же путём, что любая: `request.created` (CRM, письмо директору или сразу расчёт — по настройке
    «Резолюция перед расчётом»); источник `erp` — CRM клиенту «Заявка принята» не пишет (ADR-0034 §3). Компания без
    сопоставления с клиентом CRM события не даёт: расчёт встаёт напрямую, если резолюция не нужна и есть кому считать;
    иначе заявка откладывается (`DeferredRequestEvent`), ERP просит CRM завести клиента (`partner.client_requested`), и
    `request.created` уходит сам, когда CRM ответит (`partner.client_resolved`); сотрудник, внёсший заявку, получает
    уведомление, а не тишину."""
    from integration.models import DeferredRequestEvent
    from integration.services import events, partner_client

    if deal.company_id:
        partner_client.lock_company(deal.company_id)  # ответ CRM и эта заявка идут по очереди (как у заявки партнёра)
    event = events.publish_request_created(
        deal,
        source="erp",
        erp_request_id=deal.pk,
        summary=summary,
        actor=events.build_actor(user=user),
        manager_crm_user_id=crm_user_id_of(user),
        actor_user_id=getattr(user, "pk", None),
    )
    if event is not None or _start_calculation(deal, user):
        return
    state = partner_client.NONE
    if deal.company_id:
        DeferredRequestEvent.objects.get_or_create(deal=deal)
        state = partner_client.request_client_for_deferred(deal.company, user)
    _notify_unrouted(deal, user, summary, state=state)


UNROUTED_NOTIFY_EVENT = "import.request_unrouted"


def _notify_unrouted(deal, user, summary: str, *, state: str = "none") -> None:
    """Компания заявки не сопоставлена клиенту CRM, а расчёт напрямую не встал: письмо директору не заведено. Говорим об
    этом внёсшему заявку (нет такого — администраторам платформы), а не оставляем заявку молча. `state` — что с запросом в
    CRM: ждём ответа (`requested`, `pending_confirmation`) или запрос не идёт (конфликт, удержание, нет e-mail)."""
    from integration.services import partner_client

    from notifications.services import notify_platform_admins, notify_user

    name = deal.company.name if deal.company_id else ""
    requested = state in (partner_client.REQUESTED, partner_client.PENDING_CONFIRMATION)
    title = f"Заявка из импорта ждёт клиента в CRM: «{name}»"
    tails = {
        partner_client.REQUESTED: "Клиента в CRM запросили: как только он будет заведён, заявка уйдёт менеджеру и в расчёт "
        "сама.",
        partner_client.PENDING_CONFIRMATION: "CRM нашла похожего клиента, менеджер CRM подтверждает, та ли это компания: "
        "после подтверждения заявка уйдёт менеджеру и в расчёт сама.",
        partner_client.CONFLICT: "Клиента в CRM завести не удалось: найденный клиент уже сопоставлен другой компании. "
        "Проверьте ИНН или рег. номер в карточке компании и у клиента в CRM, исправьте ошибочный и внесите заявку из "
        "импорта ещё раз либо закройте её.",
        partner_client.HELD: "Связь компании с клиентом CRM удержана до сверки: откройте карточку поставщика, сверьте ИНН и "
        "нажмите «Пригласить ещё раз».",
    }
    tail = tails.get(
        state,
        "Клиента в CRM не запросить: у компании нет контакта с e-mail. Добавьте контакт с почтой и внесите заявку из "
        "импорта ещё раз либо заведите клиента в CRM.",
    )
    message = (
        f"Заявка {request_ref(deal)} внесена в ERP: {summary[:300]}. Компания ещё не сопоставлена клиенту CRM, "
        f"поэтому письмо директору и расчёт не запущены. {tail} Заявка видна в списке «Заявки»."
    )
    params = {"company": name, "deal_id": deal.pk, "requested": requested, "state": state}
    if user is not None:
        notify_user(
            user=user,
            title=title,
            message=message,
            deal=deal,
            type_code="WARNING",
            event_code=UNROUTED_NOTIFY_EVENT,
            event_params=params,
        )
    else:
        notify_platform_admins(
            title=title, message=message, type_code="WARNING", event_code=UNROUTED_NOTIFY_EVENT, event_params=params
        )


def _start_calculation(deal, user) -> bool:
    """Резолюция не нужна и есть кому считать — расчёт встаёт сразу (внутреннее задание, без писем); иначе заявка ждёт.
    Заявку прошлых дат не трогаем: процесс по ней уже прошёл вне Платформы. Вернуло ли оно «расчёт встал»."""
    from crm.services import request_resolution

    if request_resolution.required():
        return False
    responsible = request_resolution.responsible_crm_user_id(deal, crm_user_id_of(user))
    if responsible is None:
        return False
    request_resolution.start_direct_calculation(deal, responsible, actor_id=getattr(user, "pk", None))
    return True
