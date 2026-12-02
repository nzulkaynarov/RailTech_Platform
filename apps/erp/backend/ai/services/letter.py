"""Шапка входящего письма в единой службе распознавания (ADR-0034 §1; ЗАЯВКА-ПИСЬМО L1).

Код читает то, что читается кодом: налоговый номер организации (ИНН/STIR) и адреса почты из текста письма. Модель (функция
`letter`, тот же шлюз) предлагает остальное: организацию-отправителя, исходящий номер и дату, тему, суть, вид, срок ответа —
каждое поле с отметкой происхождения (`document` — прочитано кодом, `proposed` — предложено моделью). Контрагента по
подсказкам выбирает сопоставитель (`party_matcher`): идентификатор компании приходит только из базы, не от модели.

Нет модели (выключена, бюджет, «Строгая» политика у скана) — шапка из того, что прочитал код, без поддельных предложений.
Данные письма не пишутся никуда: итог — `Recognition.header`, запись результата — дело владельца результата
(«кому принадлежит результат, тот его и записывает»).
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any, Final

from django.conf import settings
from django.utils import timezone

from .gateway import JsonCall, call_json, text_block
from .party_matcher import PartyClues, domain_of, emails_in, match_party, public_or_empty
from .prompts import load_prompt

logger = logging.getLogger(__name__)

ORIGIN_DOCUMENT: Final = "document"
ORIGIN_PROPOSED: Final = "proposed"

KINDS: Final = ("request", "claim", "offer", "notice", "reply", "other")
LIMITS: Final = {"sender_name": 255, "sender_ref_number": 64, "subject": 300, "summary": 2000}
DUE_PAST: Final = timedelta(days=365)  # срок не старше года и не дальше двух лет — иначе это ошибка чтения, не срок
DUE_AHEAD: Final = timedelta(days=730)
MAX_TEXT: Final = 12_000  # начало письма: суть, реквизиты, срок
MAX_TOKENS: Final = 1200
MAX_EMAILS: Final = 10

# ИНН организации РУз — 9 цифр рядом со словом ИНН/STIR/INN/TIN; 14 цифр (ПИНФЛ) — личные данные, их не берём.
_TAX: Final = re.compile(r"(?i)(?:\bИНН|\bSTIR|\bINN|\bTIN)\b\D{0,12}?(\d{9})(?!\d)")

_NULLABLE = {"type": ["string", "null"]}
SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sender_name", "sender_ref_number", "sender_ref_date", "subject", "summary", "kind", "document_due"],
    "properties": {
        "sender_name": _NULLABLE,
        "sender_ref_number": _NULLABLE,
        "sender_ref_date": _NULLABLE,
        "subject": _NULLABLE,
        "summary": _NULLABLE,
        "kind": _NULLABLE,
        "document_due": _NULLABLE,
    },
}


def tax_ids_in(text: str) -> list[str]:
    """Налоговые номера организаций из текста, в порядке появления, без повторов."""
    return list(dict.fromkeys(_TAX.findall(text or "")))


def _iso(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def clean_fields(data: dict | None, today: date) -> dict[str, str]:
    """Ответ модели → чистые поля: длины, вид из списка, даты ISO и правдоподобные; пустое отброшено."""
    result: dict[str, str] = {}
    for key, limit in LIMITS.items():
        value = str((data or {}).get(key) or "").strip()
        if value:
            result[key] = value[:limit]
    kind = str((data or {}).get("kind") or "").strip().lower()
    if kind in KINDS:
        result["kind"] = kind
    ref_date = _iso((data or {}).get("sender_ref_date"))
    if ref_date and ref_date <= today + timedelta(days=1):
        result["sender_ref_date"] = ref_date.isoformat()
    due = _iso((data or {}).get("document_due"))
    if due and today - DUE_PAST <= due <= today + DUE_AHEAD:
        result["document_due"] = due.isoformat()
    return result


def read_header(
    text: str | None, *, use_model: bool, vision_block: dict | None = None, today: date | None = None
) -> tuple[dict, str | None]:
    """Текст письма (или блок скана) → (шапка, причина без модели).

    Причина — код, почему предложений модели нет (`ai_budget_exhausted`, `ai_unavailable`), либо None. Исключения
    `AIBudgetExceeded` здесь нет: бюджет — результат кода, чтение кодом продолжается.
    """
    from .errors import AIBudgetExceeded

    today = today or timezone.localdate()
    text = text or ""
    fields: dict[str, dict] = {}
    tax_ids = tax_ids_in(text)
    emails = emails_in(text)[:MAX_EMAILS]
    if tax_ids:
        fields["tax_id"] = {"value": tax_ids[0], "origin": ORIGIN_DOCUMENT}
    reason: str | None = None
    proposed: dict[str, str] = {}
    if use_model and (text.strip() or vision_block is not None):
        try:
            proposed = _ask_model(text, vision_block, today)
        except AIBudgetExceeded:
            reason = "ai_budget_exhausted"
        except RuntimeError as exc:
            logger.warning("letter recognition: model path unavailable: %s", str(exc)[:200])
            reason = "ai_unavailable"
    for key, value in proposed.items():
        fields[key] = {"value": value, "origin": ORIGIN_PROPOSED}

    # Несколько разных налоговых номеров — неоднозначно: сопоставление по номеру не угадываем, номера остаются в шапке.
    clues = PartyClues(
        tax_id=tax_ids[0] if len(tax_ids) == 1 else "",
        emails=tuple(emails),
        name=proposed.get("sender_name", ""),
    )
    header: dict[str, Any] = {
        "fields": fields,
        "emails": emails,
        "tax_ids": tax_ids,
        "domains": sorted({d for d in map(domain_of, emails) if not public_or_empty(d)}),
        "party": match_party(clues).as_dict(),
    }
    return header, reason


def _ask_model(text: str, vision_block: dict | None, today: date) -> dict[str, str]:
    prompt = load_prompt("letter")
    retries = getattr(settings, "AI_MAX_RETRIES", 0)
    content = (
        [vision_block, text_block("Прочитай шапку этого письма.")]
        if vision_block is not None
        else [text_block(f"Текст письма:\n\n{text[:MAX_TEXT]}")]
    )
    result = call_json(
        JsonCall(
            feature="letter",
            prompt=prompt,
            system=prompt.render(),
            user_content=content,
            schema=SCHEMA,
            max_tokens=MAX_TOKENS,
            retries=retries,
            mask_input=True,  # содержимое письма в Langfuse не копируется (ADR-0034 §8)
        )
    )
    if result.status in ("error", "disabled"):
        raise RuntimeError("AI_GATEWAY_UNAVAILABLE")
    return clean_fields(result.data if result.ok else None, today)
