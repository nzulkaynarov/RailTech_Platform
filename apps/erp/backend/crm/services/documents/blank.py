"""КП «фирменный бланк» — сопроводительный текст, структурные условия, имя файла (spec-kp-blank).

ONE builder per block, shared by the real PDF render, its public HTML twin and the settings
preview — that is what keeps the three surfaces from drifting.
"""

import re

from django.utils.translation import gettext

from .totals import quote_document_totals


def _tidy_empty_substitutions(text: str) -> str:
    """Clean the punctuation residue an EMPTY token leaves behind.

    A flat substitution of «…за интерес, {{buyer}}.» with no buyer yields «…за интерес, .».
    Collapse the artifacts (empty brackets/quotes, space-before-punctuation, doubled
    punctuation, runs of spaces) so a missing counterparty never prints a dangling comma.
    Only runs when a token actually resolved to «» — normal seller text is left untouched.
    """
    text = re.sub(r"«\s*»|\(\s*\)|\"\s*\"", "", text)  # empty brackets/quotes
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)  # space before punctuation
    text = re.sub(r"([,;:])\s*([.,;:])", r"\2", text)  # doubled punctuation → keep the last
    text = re.sub(r"[ \t]{2,}", " ", text)  # collapse space runs
    text = re.sub(r"[ \t]+\n", "\n", text)  # trailing spaces per line
    return text.strip()


def substitute_tokens(text: str, **tokens) -> str:
    """Плоская подстановка `{{имя}}` → значение, с уборкой пунктуации после пустых токенов.

    Выделено из сопроводительного текста КП, потому что тем же способом подставляются формулировки
    договора и акта (`crm.document_wording`): один механизм — одно место, где он может сломаться.
    Текст НЕ рендерится как Django-шаблон: подстановка строковая (нет SSTI), а вывод экранирует
    вызывающий шаблон через `|linebreaks` (нет XSS).
    """
    if not text:
        return ""
    values = {f"{{{{{name}}}}}": ("" if value is None else str(value)) for name, value in tokens.items()}
    had_empty = any(token in text and not value for token, value in values.items())
    for token, value in values.items():
        text = text.replace(token, value)
    return _tidy_empty_substitutions(text) if had_empty else text


def basis_text(incoterm: str | None, place: str | None, lang: str = "ru") -> str:
    """Базис поставки одной строкой: «DDP Ташкент, Incoterms 2020» — код, место и редакция правил. Печатается только то, что
    записано: нет кода — только место, как записано (редакция правил без кода ничего не значит); нет места — «DDP, Incoterms 2020».
    """
    from rt_docs.labels import quote_label

    code = (incoterm or "").strip()
    if not code:
        return (place or "").strip()
    head = f"{code} {(place or '').strip()}".strip()
    return f"{head}, {quote_label('incoterms_rules', lang)}"


_CITY_MARK = re.compile(r"^(?:г\.\s*|г\s+|город\s+|shahar\s+|shahri\s+|city\s+|town\s+)", re.IGNORECASE)


def city_of(address: str | None) -> str:
    """Город из адреса карточки контрагента: первая часть адреса с пометкой «г.» / «город» / «shahar» / «city» — без пометки.
    Пометки нет — пусто: город не угадывается по порядку частей (место записано только там, где оно записано)."""
    for part in (address or "").replace("\n", ",").split(","):
        part = part.strip()
        if _CITY_MARK.match(part) and _CITY_MARK.sub("", part).strip():
            return _CITY_MARK.sub("", part).strip()
    return ""


def place_line(seller, profile=None, lang: str = "ru") -> str:
    """Место заключения договора: город продавца из его карточки («г. Самарканд»); не записан — пусто, и в преамбуле печатается
    только дата. Города по умолчанию нет."""
    city = city_of(getattr(profile, "legal_address", "") or getattr(seller, "legal_address", ""))
    return f"г. {city}" if city and lang == "ru" else city


def quote_place(quote, buyer) -> str:
    """Место поставки КП: записанное у КП, а пока такого поля нет — город из карточки клиента (покупатель принимает поставку у
    себя). Нет ни того, ни другого — пусто."""
    return quote_delivery_place(quote) or city_of(getattr(buyer, "legal_address", ""))


def quote_condition_pairs(data: dict, lang: str = "ru", *, lead_in_column: bool = False) -> list[tuple[str, str]]:
    """«Условия поставки» КП парами (метка, значение) на языке документа; пустое не печатается. ОДИН источник для листа КП
    (PDF) и онлайн-страницы (стандарт §6 п. 4): оплата; базис («DDP Ташкент, Incoterms 2020» — код, место, редакция правил);
    срок поставки одной формулировкой (если у позиций есть своя колонка срока — здесь только пометка поставки); срок
    действия; гарантия."""
    from rt_docs import format_date
    from rt_docs.labels import quote_label

    basis = basis_text(data.get("incoterm"), data.get("place"), lang)
    lead_days = data.get("lead_days")
    lead_parts = [
        quote_label("lead_days", lang).format(n=lead_days) if lead_days and not lead_in_column else "",
        (data.get("delivery_note") or "").strip(),
    ]
    warranty = data.get("warranty_months")
    valid_until = data.get("valid_until")
    return [
        (quote_label("payment", lang), (data.get("payment") or "").strip()),
        (quote_label("basis", lang), basis),
        (quote_label("lead", lang), " · ".join(part for part in lead_parts if part)),
        (quote_label("valid", lang), format_date(valid_until, lang, long=False) if valid_until else ""),
        (quote_label("warranty", lang), quote_label("warranty_months", lang).format(n=warranty) if warranty else ""),
    ]


def build_quote_terms(data: dict, lang: str = "ru") -> list:
    """Строки «Условий поставки» для онлайн-страницы, Django-шаблона и образца: те же пары, что на листе КП."""
    return [{"label": label, "value": value} for label, value in quote_condition_pairs(data, lang) if value]


def quote_cover_text(
    *,
    edited: dict | None,
    template,
    lang: str,
    seller_name: str,
    buyer_name: str,
    deal_ref: str = "",
    request_text: str = "",
) -> str:
    """Вводный текст КП (стандарт §4 зона 6) — один для листа и онлайн-страницы.

    Текст этого КП (`Quote.cover_text`: правка сотрудника до отправки или закреплённый при отправке, в том числе пустой)
    на языке документа важнее всего и печатается как есть. Иначе — текст вида «КП» (`quote_kind`): шаблон компании или образец платформы на
    этом языке; выключенный параметр «Печатать сопроводительный текст» и пустой текст дают пустую строку. Подстановки —
    {{seller}}, {{buyer}}, {{deal}}, {{request}}."""
    from . import quote_kind
    from .defaults import COVER_REQUEST_FORMAT

    if lang in (edited or {}):
        # Язык закреплён при отправке: пустой текст — тоже закреплённое состояние («выключено» на момент отправки), позже
        # включённый шаблон отправленному КП текст не добавляет. В черновике пустых значений нет (правка пустым стирает язык).
        return ((edited or {}).get(lang) or "").strip()
    if not quote_kind.params_of(template)["show_cover"]:
        return ""
    text = quote_kind.template_text(template, lang)
    if not text:  # на этом языке у шаблона компании текста нет — берётся образец платформы
        text = quote_kind.template_text(quote_kind.sample_template(), lang)
    if not text:
        return ""
    request = COVER_REQUEST_FORMAT[lang].format(date=request_text) if request_text else ""
    return substitute_tokens(text, seller=seller_name, buyer=buyer_name, deal=deal_ref, request=request)


_FORBIDDEN_IN_FILE_NAME = re.compile(r'[\\/:*?"<>|]+')
MAX_FILE_NAME = 120


def quote_pdf_filename(quote, lang: str | None = None) -> str:
    """Имя файла КП по стандарту документов §13 (решение владельца 2026-11-19): `<Название вида> <Номер> v<версия>.pdf`,
    у черновика без номера — `<Название вида> (черновик) — <тема>.pdf`; «/» в номере — «-», знаки, запрещённые в именах
    файлов, выбрасываются, длина до 120. Название вида — на языке получателя (`lang`), без языка — на текущем.
    Одно имя везде: вложение письма, сохранённый PDF, скачивание из Кабинета."""
    from django.utils import translation

    with translation.override(lang) if lang else translation.override(translation.get_language()):
        kind = str(gettext("Коммерческое предложение"))
        draft = str(gettext("черновик"))
    number = (quote.number or "").strip().replace("/", "-")
    if number:
        stem = f"{kind} {number} v{quote.version}"
    else:
        topic = (getattr(getattr(quote, "deal", None), "title", "") or "").strip()
        stem = f"{kind} ({draft})" + (f" — {topic}" if topic else "")
    stem = " ".join(_FORBIDDEN_IN_FILE_NAME.sub("", stem).split())
    return f"{stem[: MAX_FILE_NAME - 4].rstrip()}.pdf"


def quote_document_extras(quote, seller_company, *, profile_row=None, lang: str = "ru", template=None) -> dict:
    """The «фирменный бланк» extras shared by the КП PDF *and* its online twin (D1c): the cover text, the structured
    «Условия поставки», the numbered notes and the unified 3-line VAT totals. ONE builder so the PDF and the public page —
    the «оригинал» a client reaches by scanning the QR — can never diverge. Read-only (never creates a profile/settings
    row). `profile_row` — an in-memory profile with unsaved blank settings (sample document); without it the saved
    profile is read. `template` — шаблон вида «КП» (образец с несохранённым текстом редактора); без него — действующий.
    """
    from accounts.models import CompanyDocumentProfile, CompanySettings
    from crm.services.document_blocks import format_document_date

    from . import quote_kind

    doc_profile = profile_row
    if doc_profile is None and seller_company:
        doc_profile = CompanyDocumentProfile.objects.filter(company=seller_company).first()
    seller_settings = CompanySettings.objects.filter(company=seller_company).first() if seller_company else None
    buyer = quote.deal.company
    deal_created = getattr(quote.deal, "created_at", None)
    request_date = getattr(quote.deal, "requested_on", None)
    seller_name = getattr(doc_profile, "legal_name", "") or getattr(seller_company, "name", "") or ""
    terms_data = quote_terms_data(quote, seller_settings)
    quote_template = template if template is not None else quote_kind.template_for(seller_company)
    return {
        "cover_text": quote_cover_text(
            edited=getattr(quote, "cover_text", None),
            template=quote_template,
            lang=lang,
            seller_name=seller_name,
            buyer_name=getattr(buyer, "name", "") or "",
            deal_ref=format_document_date(deal_created),
            request_text=format_document_date(request_date) if request_date else "",
        ),
        "quote_template": quote_template,
        "quote_params": quote_kind.params_of(quote_template),
        "quote_terms": build_quote_terms(terms_data, lang),
        "quote_notes": terms_data["notes"],
        "totals": quote_document_totals(quote),
        "terms_data": terms_data,
    }


def quote_cover_view(quote, *, template_only: bool = False) -> dict:
    """Сопроводительный текст КП на трёх языках для экрана расчёта: `texts` — что напечатается (правка сотрудника или
    текст вида «КП» с подставленными именами), `edited` — языки, где текст правили (или он закреплён при отправке).
    `template_only` — что дал бы шаблон вида без правок и закрепления этого КП."""
    from accounts.models import Company, CompanyDocumentProfile
    from crm.services.document_blocks import format_document_date

    from . import quote_kind

    company = Company.objects.filter(pk=quote.seller_company_id).first() if quote.seller_company_id else None
    profile = CompanyDocumentProfile.objects.filter(company=company).first() if company else None
    template = quote_kind.template_for(company)
    buyer = quote.deal.company
    request_date = getattr(quote.deal, "requested_on", None)
    seller_name = getattr(profile, "legal_name", "") or getattr(company, "name", "") or ""
    texts = {
        lang: quote_cover_text(
            edited=None if template_only else quote.cover_text,
            template=template,
            lang=lang,
            seller_name=seller_name,
            buyer_name=getattr(buyer, "name", "") or "",
            deal_ref=format_document_date(getattr(quote.deal, "created_at", None)),
            request_text=format_document_date(request_date) if request_date else "",
        )
        for lang in quote_kind.LANGUAGES
    }
    edited = [lang for lang in quote_kind.LANGUAGES if ((quote.cover_text or {}).get(lang) or "").strip()]
    return {"texts": texts, "edited": edited}


def freeze_quote_cover(quote) -> list[str]:
    """Закрепить сопроводительный текст КП при отправке: каждый язык, где текст не правили, получает то, что печатается на
    этот момент, — текст шаблона вида или пустую строку, если печать текста выключена. Отправленное КП не меняется, что бы
    ни сделали с шаблоном потом (в том числе не получает текст, если его включили позже). Возвращает закреплённые языки.
    """
    from . import quote_kind

    view = quote_cover_view(quote)
    frozen = dict(quote.cover_text or {})
    added = [lang for lang in quote_kind.LANGUAGES if lang not in frozen]
    for lang in added:
        frozen[lang] = view["texts"][lang]
    if added:
        quote.cover_text = frozen
        quote.save(update_fields=["cover_text", "updated_at"])
    return added


def carried_cover_text(source) -> dict:
    """Текст для новой версии КП («исправить»): только настоящие правки — тексты, которые отличаются от того, что даёт
    шаблон вида сейчас. Закреплённое при отправке без правки в новую версию не уходит: она следует шаблону."""
    from . import quote_kind

    template_texts = quote_cover_view(source, template_only=True)["texts"]
    return {
        lang: text
        for lang in quote_kind.LANGUAGES
        if (text := ((source.cover_text or {}).get(lang) or "").strip()) and text != template_texts[lang]
    }


def quote_delivery_place(quote) -> str:
    """Место поставки по базису КП («DDP, г. Ташкент»). Явного поля у КП пока нет (появится со следующей миграцией ERP),
    поэтому источник пуст: место не выводится из города продавца и не разбирается из примечаний — оно у покупателя."""
    return ""


def quote_terms_data(quote, seller_settings) -> dict:
    """Условия КП как данные (не строки): подписи и порядок собирает печать на языке документа. Примечания — по строке на
    пункт из `Quote.notes`; пусто — списка нет."""
    notes = [line.strip() for line in (quote.notes or "").splitlines() if line.strip()]
    return {
        "payment": (quote.payment_terms or getattr(seller_settings, "default_payment_terms", "") or "").strip(),
        "incoterm": quote.delivery_basis.code if quote.delivery_basis else "",
        "place": quote_place(quote, getattr(getattr(quote, "deal", None), "company", None)),
        "lead_days": quote.effective_delivery_lead_time_days,
        "delivery_note": (quote.delivery_note or "").strip(),
        "warranty_months": getattr(seller_settings, "default_warranty_months", None),
        "valid_until": quote.valid_until,
        "notes": notes,
    }
