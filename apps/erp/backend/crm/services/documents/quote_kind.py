"""Вид шаблона «КП» (TEMPLATES-QUOTE-KIND, решение владельца 2026-12-14): сопроводительный текст на трёх языках и
включения листа — данные шаблона в центральной службе, а не код и не настройка профиля.

Шаблон вида берётся тем же способом, что у договора, счёта и акта (`document_blocks.company_template_for`): свой активный
шаблон компании, иначе платформенный образец. Текст языка шаблона хранится в `body_html` (ru), `body_html_uz`,
`body_html_en`; пустой язык берёт текст образца того же языка. Параметры вида — `DocumentTemplate.params`.

Текст КП, который сотрудник правил или который закреплён при отправке, лежит в `Quote.cover_text` по языкам и важнее
шаблона: отправленное КП не меняется, что бы ни сделали с шаблоном потом.
"""

from __future__ import annotations

import html
import re
from typing import Any

KIND_CODE = "QUOTE"
LANGUAGES = ("ru", "uz", "en")

#: Подстановки текста КП (поля шаблона договоров к нему не относятся).
COVER_TOKENS = frozenset({"seller", "buyer", "deal", "request"})

#: Значения параметров вида, пока шаблон их не задал. Это не тексты, а включения листа.
PARAM_DEFAULTS: dict[str, bool] = {
    "show_cover": True,  # печатать сопроводительный текст
    "print_own_article": False,  # внутренний артикул компании в стопке позиции (Б2)
    "sign_place": False,  # место подписи и печати: КП законченный документ без пустого места (владелец 2026-12-15)
}

_BLOCK_END = re.compile(r"</(?:p|div|li|h[1-6])\s*>|<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")


def html_to_text(body: str) -> str:
    """Тело шаблона (HTML после санитайзера) → строки текста: абзац — строка; разметка не печатается."""
    text = _BLOCK_END.sub("\n", body or "")
    text = html.unescape(_TAG.sub("", text))
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def template_for(company):
    """Действующий шаблон вида «КП»: свой компании, иначе образец платформы (None — образец не заведён)."""
    from crm.services.document_blocks import company_template_for

    return company_template_for(company, KIND_CODE)


def params_of(template) -> dict[str, bool]:
    """Параметры вида: значения шаблона поверх умолчаний; чужие ключи и не-булевы значения отбрасываются."""
    stored = getattr(template, "params", None) or {}
    return {
        key: (stored[key] if isinstance(stored.get(key), bool) else default) for key, default in PARAM_DEFAULTS.items()
    }


def clean_params(raw: Any) -> dict[str, bool]:
    """Параметры из запроса: только известные ключи, только булевы значения; иначе `TEMPLATE_PARAMS_INVALID`."""
    from django.core.exceptions import ValidationError

    if not isinstance(raw, dict) or any(
        key not in PARAM_DEFAULTS or not isinstance(value, bool) for key, value in raw.items()
    ):
        raise ValidationError("TEMPLATE_PARAMS_INVALID")
    return dict(raw)


def _body(template, lang: str) -> str:
    if template is None:
        return ""
    return {"uz": getattr(template, "body_html_uz", ""), "en": getattr(template, "body_html_en", "")}.get(
        lang, getattr(template, "body_html", "")
    ) or ""


def template_text(template, lang: str, *, fallback=None) -> str:
    """Текст сопроводительного абзаца шаблона на языке документа: свой язык, иначе тот же язык образца; без токенов не
    подставляется (подстановку делает `substitute_tokens`)."""
    text = html_to_text(_body(template, lang))
    if not text and fallback is not None:
        text = html_to_text(_body(fallback, lang))
    return text


def sample_template():
    """Платформенный образец вида (общий для всех компаний): источник текстов, пока компания не завела свой шаблон."""
    from crm.models import DocumentTemplate

    return DocumentTemplate.objects.filter(company__isnull=True, is_sample=True, kind__code=KIND_CODE).first()
