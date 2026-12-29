"""Письма компании в кабинете — проекция из событий EDS (ЛИД-8, ADR-0026).

* `uz.railtech.eds.letter.registered.v2` → входящее компании (`in`): квитанция о регистрации ВХ;
* `uz.railtech.eds.document.registered.v2` с блоком `document.letter` → наше исходящее (`out`); если это ответ на
  входящее той же компании — входящее становится «Отвечено».

Чьё письмо решает только его сторона (ADR-0026 п. 2): отправитель входящего, адресат исходящего — ссылка на компанию
ERP из события (`links.erp_company_id` у входящего, `recipient.erp_company_id` у исходящего), иначе точное совпадение
ИНН. Сделка владельца не определяет: она сохраняется у строки, только если это сделка той же компании. Стороны нет —
письма нет ни в чьём кабинете, а прежняя строка убирается (запись в журнал, не ошибка: повтор ничего бы не изменил).
Письмо по заявке из кабинета несёт компанию заявки в `links.erp_company_id`. Повтор события — та же строка (ключ — id
в EDS). Уже сохранённые строки перепроверяет команда `portal_letters_recheck`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional

import httpx
from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone
from parties.models import Company
from portal.models import LetterDirection, LetterState, PortalLetter
from sales.models import Deal

logger = logging.getLogger(__name__)


@dataclass
class Outcome:
    applied: bool
    reason: str = ""


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def party_company(company_id: Optional[int], inn: Optional[str]) -> Optional[Company]:
    """Компания стороны письма: по ссылке на компанию ERP, иначе по точному ИНН; по названию и по сделке — никогда."""
    linked = Company.objects.filter(pk=company_id).first() if company_id else None
    if linked is not None:
        return linked
    if inn:
        return Company.objects.filter(inn=inn).first()
    return None


def _deal_of(deal_id: Optional[int], company: Company) -> Optional[Deal]:
    """Сделка письма, только если это сделка той же компании."""
    return Deal.objects.filter(pk=deal_id, company=company).first() if deal_id else None


def sync_answer(incoming_eds_id: object) -> None:
    """«Отвечено» у входящего — только пока в кабинете той же компании есть наш ответ на него."""
    received = PortalLetter.objects.filter(eds_id=incoming_eds_id, direction=LetterDirection.IN).first()
    if received is None:
        return
    reply = (
        PortalLetter.objects.filter(
            direction=LetterDirection.OUT, in_reply_to_eds_id=received.eds_id, company_id=received.company_id
        )
        .order_by("-registered_at", "-id")
        .first()
    )
    state = LetterState.ANSWERED if reply else LetterState.REGISTERED
    number = reply.number if reply else ""
    if (received.state, received.reply_number) != (state, number):
        PortalLetter.objects.filter(pk=received.pk).update(state=state, reply_number=number, updated_at=timezone.now())


def drop_row(row: PortalLetter) -> None:
    """Убрать письмо из кабинета; если это был ответ — входящее снова ждёт ответа."""
    answered = row.in_reply_to_eds_id if row.direction == LetterDirection.OUT else None
    row.delete()
    if answered:
        sync_answer(answered)


def _no_party(eds_id: str) -> Outcome:
    stale = PortalLetter.objects.select_for_update().filter(eds_id=eds_id).first()
    if stale is not None:
        drop_row(stale)
    return Outcome(False, "no_company")


@transaction.atomic
def apply_letter_registered(data: dict[str, Any]) -> Outcome:
    """Входящее письмо компании зарегистрировано в EDS — квитанция в кабинете компании-отправителя."""
    letter = data.get("letter") or {}
    links = data.get("links") or {}
    sender = letter.get("sender") or {}
    company = party_company(links.get("erp_company_id"), sender.get("inn"))
    if company is None:
        logger.info("eds.letter.registered %s: отправитель не определён — не в кабинет", letter.get("number"))
        return _no_party(letter["eds_letter_id"])
    previous = PortalLetter.objects.select_for_update().filter(eds_id=letter["eds_letter_id"]).first()
    moved = previous is not None and previous.company_id != company.pk
    values = {
        "company": company,
        "deal": _deal_of(links.get("erp_deal_id") or links.get("erp_request_id"), company),
        "direction": LetterDirection.IN,
        "number": letter["number"],
        "subject": letter["subject"],
        "date": date.fromisoformat(letter["received_at"]),
        "registered_at": _when(letter["registered_at"]),
    }
    _, created = PortalLetter.objects.update_or_create(
        eds_id=letter["eds_letter_id"],
        defaults=values,
        create_defaults={**values, "state": LetterState.REGISTERED},
    )
    if created or moved:
        sync_answer(letter["eds_letter_id"])
    return Outcome(True, "created" if created else "updated")


@transaction.atomic
def apply_document_registered(data: dict[str, Any]) -> Outcome:
    """Исходящее письмо отправлено (ИСХ) — в кабинет компании-адресата; ответ закрывает входящее «Отвечено»."""
    document = data.get("document") or {}
    block = document.get("letter")
    if document.get("kind") != "letter_out" or block is None:
        return Outcome(False, "not_letter_out")
    recipient = block.get("recipient") or {}
    company = party_company(recipient.get("erp_company_id"), recipient.get("inn"))
    if company is None:
        logger.info("eds.document.registered %s: адресат не определён — не в кабинет", document.get("number"))
        return _no_party(document["eds_document_id"])
    previous = PortalLetter.objects.select_for_update().filter(eds_id=document["eds_document_id"]).first()
    previous_reply = previous.in_reply_to_eds_id if previous else None
    registered_at = _when(document["registered_at"])
    reply_to = block.get("in_reply_to") or {}
    values = {
        "company": company,
        "deal": _deal_of(document.get("erp_deal_id"), company),
        "direction": LetterDirection.OUT,
        "state": LetterState.SENT,
        "number": document["number"],
        "subject": document["subject"],
        "date": timezone.localtime(registered_at).date() if timezone.is_aware(registered_at) else registered_at.date(),
        "registered_at": registered_at,
        "reply_number": reply_to.get("number") or "",
        "in_reply_to_eds_id": reply_to.get("eds_letter_id"),
    }
    if "has_file" in block:  # старее поля — не трогаем: что узнали при скачивании, не затираем догадкой
        values["has_file"] = bool(block["has_file"])
    _, created = PortalLetter.objects.update_or_create(eds_id=document["eds_document_id"], defaults=values)
    # Ответ закрывает входящее только той же компании; прежнее входящее переехавшего ответа перепроверяется тоже.
    for incoming_id in {str(i) for i in (previous_reply, reply_to.get("eds_letter_id")) if i}:
        sync_answer(incoming_id)
    return Outcome(True, "created" if created else "updated")


# ── Чтение для кабинета (портал, модуль `letters`) ─────────────────────────────────────────────────────────────────

#: Сколько ждём PDF у EDS: письмо — несколько страниц, EDS во внутренней сети.
EDS_TIMEOUT_SECONDS = 15


class LetterFileUnavailable(Exception):
    """EDS не отдал файл (нет токена, сеть, 5xx): кабинет получает 503 и повторяет позже."""


class LetterFileFailed(Exception):
    """EDS не смог построить PDF ни с одной попытки: «позже» получателю не обещаем."""


def _reason(response: httpx.Response) -> str:
    """`details.reason` тела ошибки EDS; тело не разобрать — пусто."""
    try:
        return str(response.json()["details"]["reason"])
    except (ValueError, KeyError, TypeError):
        return ""


class LetterPartyRouteMissing(Exception):
    """У EDS нет пути стороны письма (старая версия или не тот адрес): перепроверять не по чему."""


def _cabinet_letters(company: Company) -> QuerySet[PortalLetter]:
    """Строки кабинета компании. `reply_in_cabinet`: входящее, на которое отвечает письмо, — в кабинете той же компании;
    только тогда кабинет называет его номер."""
    answered = PortalLetter.objects.filter(
        eds_id=OuterRef("in_reply_to_eds_id"), company_id=OuterRef("company_id"), direction=LetterDirection.IN
    )
    return (
        PortalLetter.objects.filter(company=company).select_related("deal").annotate(reply_in_cabinet=Exists(answered))
    )


def company_letters(
    company: Company,
    *,
    direction: Optional[str] = None,
    deal_id: Optional[int] = None,
    q: str = "",
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
) -> QuerySet[PortalLetter]:
    """Письма компании сессии, новые сверху; фильтры — по контракту `GET /letters`."""
    letters = _cabinet_letters(company)
    if direction:
        letters = letters.filter(direction=direction)
    if deal_id is not None:
        letters = letters.filter(deal_id=deal_id)
    if q:
        letters = letters.filter(Q(number__icontains=q) | Q(subject__icontains=q))
    if date_from:
        letters = letters.filter(date__gte=date_from)
    if date_to:
        letters = letters.filter(date__lte=date_to)
    return letters


def find_company_letter(company: Company, pk: int) -> Optional[PortalLetter]:
    """Письмо только своей компании: чужое — как несуществующее (404 без утечки)."""
    return _cabinet_letters(company).filter(pk=pk).first()


def letter_party(letter: PortalLetter) -> Optional[tuple[Optional[int], Optional[str]]]:
    """Сторона письма по данным EDS: (компания ERP, ИНН). `None` — EDS такой записи не знает (`found = false`);
    404 — пути у EDS нет."""
    token = settings.SERVICE_TOKEN_ERP_TO_EDS
    if not token:
        raise LetterFileUnavailable("SERVICE_TOKEN_ERP_TO_EDS is not set")
    url = f"{settings.EDS_INTERNAL_URL}/api/v1/service/letters/{letter.eds_id}/party"
    try:
        response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=EDS_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        raise LetterFileUnavailable(str(exc)) from exc
    if response.status_code == 404:
        raise LetterPartyRouteMissing
    if response.status_code != 200:
        raise LetterFileUnavailable(f"HTTP {response.status_code}")
    try:
        body = response.json()
        return (body["erp_company_id"], body["inn"]) if body["found"] else None
    except (ValueError, KeyError, TypeError) as exc:
        raise LetterFileUnavailable("unreadable answer") from exc


def letter_pdf(letter: PortalLetter) -> Optional[bytes]:
    """PDF нашего исходящего у EDS по сервисному токену (ADR-0026 п. 4). `None` — у письма файла нет и не будет (404:
    внесено без текста и без PDF), это запоминается в `has_file`. EDS ещё строит PDF из текста (409) — как недоступность;
    409 `pdf_failed` — построить не удалось (`LetterFileFailed`).
    """
    token = settings.SERVICE_TOKEN_ERP_TO_EDS
    if not token:
        raise LetterFileUnavailable("SERVICE_TOKEN_ERP_TO_EDS is not set")
    url = f"{settings.EDS_INTERNAL_URL}/api/v1/service/letters/{letter.eds_id}/pdf"
    try:
        response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=EDS_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        raise LetterFileUnavailable(str(exc)) from exc
    if response.status_code == 404:
        if letter.has_file:
            PortalLetter.objects.filter(pk=letter.pk).update(has_file=False)
        return None
    if response.status_code == 409 and _reason(response) == "pdf_failed":
        logger.error("eds letter pdf %s: cannot be built", letter.eds_id)
        raise LetterFileFailed(letter.eds_id)
    if response.status_code != 200:
        logger.warning("eds letter pdf %s: HTTP %s", letter.eds_id, response.status_code)
        raise LetterFileUnavailable(f"HTTP {response.status_code}")
    return response.content
