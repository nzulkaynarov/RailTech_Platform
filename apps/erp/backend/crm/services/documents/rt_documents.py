"""Документы ERP на общем генераторе rt_docs (план 2026-11-12 п. 2.6; ADR-0020; `docs/architecture/rt-docs.md` §7).

Один генератор для писем EDS и документов ERP: бланк — те же реквизиты «Компании и бланка», что уходят в EDS событием,
коммерческий макет (`Layout.COMMERCIAL`: шапка с номером и датой, подвал на каждой странице), таблица позиций, итоги с НДС
и прописью, платёжные реквизиты — блоками `rt_docs.commercial`. Проект (SIGN-1) — знаком «ПРОЕКТ» самого генератора.

Какие виды уже идут здесь, задаёт `settings.RT_DOCS_DOCUMENTS` (по умолчанию — счёт): переключение по видам и откат одной
переменной окружения, пока виды переносятся по одному. Рендер — только в воркере Celery (B-094): жёсткий тайм-аут rt_docs
работает в главном потоке процесса задачи.
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)


def enabled(kind: str) -> bool:
    """Вид документа рендерится rt_docs (иначе — прежний шаблон Django)."""
    return kind in set(getattr(settings, "RT_DOCS_DOCUMENTS", ()))


def _lines(text: str | None) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def grid_enabled() -> bool:
    """Сетка документа (стандарт документов §4, план ДОК-4). Откат без выпуска кода — `RT_DOCS_GRID=0`."""
    return bool(getattr(settings, "RT_DOCS_GRID", True))


def _seller_name(seller, profile) -> str:
    return (getattr(profile, "legal_name", "") or getattr(seller, "name", "") or "").strip() or "—"


def _default_bank(seller):
    if hasattr(seller, "frozen_footer_account"):
        return seller.frozen_footer_account
    accounts = getattr(seller, "bank_accounts", None)
    if accounts is None:
        return None
    active = (
        accounts.filter(is_active=True)
        .select_related("currency", "bank_country")
        .order_by("-is_default", "order", "id")
    )
    return active.filter(currency__code="UZS").first() or active.first()


def _site(value: str) -> str:
    return re.sub(r"^https?://", "", (value or "").strip()).rstrip("/")


def _profile_text(profile, field: str, lang: str) -> str:
    """Значение поля бланка на языке документа: вариант из `translations` (TPL-3), пусто — русское (как записано)."""
    if lang != "ru":
        variant = ((getattr(profile, "translations", None) or {}).get(lang) or {}).get(field)
        if isinstance(variant, str) and variant.strip():
            return variant.strip()
    return (getattr(profile, field, "") or "").strip()


def footer_columns(seller, profile, lang: str = "ru") -> tuple:
    """Подвал сетки из настроек компании (стандарт §4): компания и адрес; руководство и регистрация; контакты; банк;
    налоговые номера. Пустая колонка не печатается. Подписи — на языке документа; должность руководителя печатается, только
    если она записана (слов по умолчанию нет)."""
    from rt_docs import FooterColumn, format_phone
    from rt_docs.labels import GRID_LABELS, footer_label

    name = _seller_name(seller, profile)
    columns = [
        FooterColumn(
            title=name,
            lines=tuple(_lines(getattr(profile, "legal_address", "") or getattr(seller, "legal_address", ""))[:3]),
        )
    ]
    management = []
    signer = (getattr(profile, "signatory_name", "") or "").strip()
    if signer:
        position = _profile_text(profile, "signatory_position", lang)
        management += [position, signer] if position else [signer]
    registration = (getattr(seller, "registration_number", "") or "").strip()
    if registration:
        management.append(f"{footer_label('registration', lang)} {registration}")
    if management:
        columns.append(FooterColumn(title=GRID_LABELS["management"][lang], lines=tuple(management)))
    contacts = [
        f"{footer_label('phone', lang)} {format_phone(seller.phone)}" if getattr(seller, "phone", "") else "",
        getattr(seller, "email", "") or "",
        _site(getattr(seller, "website", "")),
    ]
    if any(contacts):
        columns.append(FooterColumn(lines=tuple(line for line in contacts if line)))
    bank = _default_bank(seller)
    if bank is not None:
        from parties.banking import UZ, grouped, uses_iban

        country = getattr(bank.bank_country, "code", "") or UZ
        if country == UZ:
            bank_lines = [
                f"{footer_label('mfo', lang)} {bank.mfo}" if bank.mfo else "",
                f"{footer_label('account', lang)} {grouped(bank.account)}",
            ]
        else:
            number = "IBAN" if uses_iban(country) else footer_label("account_foreign", lang)
            bank_lines = [
                f"{number} {grouped(bank.account)}",
                f"SWIFT {bank.swift}" if bank.swift else "",
            ]
        columns.append(
            FooterColumn(
                title=bank.bank_name or None,
                lines=tuple(line for line in bank_lines if line),
            )
        )
    inn = (getattr(profile, "inn", "") or getattr(seller, "inn", "") or "").strip()
    if inn:
        columns.append(FooterColumn(lines=(f"{footer_label('inn', lang)} {inn}",)))
    return tuple(columns[:5])


def return_address(seller, profile) -> str:
    """Строка обратного адреса над окном конверта: название и первая строка адреса."""
    address = _lines(getattr(profile, "legal_address", "") or getattr(seller, "legal_address", ""))
    return " · ".join([_seller_name(seller, profile), *address[:2]])


def letterhead_of(seller, profile, lang: str = "ru"):
    """Бланк продавца для rt_docs: название, адрес, ИНН и банк строками, подвал, логотип и цвет профиля."""
    from rt_docs import Letterhead, Logo

    from accounts.services.letterhead_event import _logo

    name = (getattr(profile, "legal_name", "") or getattr(seller, "name", "") or "").strip()
    requisites = _lines(getattr(profile, "legal_address", "") or getattr(seller, "legal_address", ""))
    inn = (getattr(profile, "inn", "") or getattr(seller, "inn", "") or "").strip()
    if inn:
        from rt_docs.labels import footer_label

        requisites.append(f"{footer_label('inn', lang)} {inn}")
    requisites += _bank_lines(seller, profile)
    logo = None
    if profile is not None:
        payload, _omitted = _logo(profile)
        if payload:
            logo = Logo(base64.b64decode(payload["data_base64"]), payload["content_type"])
    accent = (getattr(profile, "accent_color", "") or "").strip()
    return Letterhead(
        company_name=name or "—",
        requisites=tuple(requisites),
        footer=tuple(_lines(getattr(profile, "footer_text", ""))),
        logo=logo,
        **({"accent": accent} if len(accent) == 7 and accent.startswith("#") else {}),
        footer_columns=footer_columns(seller, profile, lang) if grid_enabled() and seller is not None else (),
        return_address=return_address(seller, profile) if grid_enabled() and seller is not None else None,
    )


def _bank_lines(seller, profile, currency: str | None = None, *, english: bool = False) -> list[str]:
    """Реквизиты основного счёта валюты документа (без него — в сумах), строками «подпись: значение» (ADR-0029 п. 5).

    Текст реквизитов из карточки компании и профиля документов не печатается: счета — один источник (ADR-0028 п. 3).
    """
    from parties.banking import print_rows
    from parties.models import Company

    from accounts.services.bank_accounts import default_account

    account = default_account(seller, currency) if isinstance(seller, Company) else None
    if account is None:
        return []
    rows = print_rows(account, english=english, with_party=False)
    return [f"{label}: {value}" if english else f"{_(label)}: {value}" for label, value in rows]


def _recipient_of(seller, currency: str, fallback: str) -> str:
    """Получатель платежа — владелец основного счёта валюты (латиницей для счёта за рубежом), иначе название продавца."""
    from parties.banking import UZ
    from parties.models import Company

    from accounts.services.bank_accounts import default_account

    account = default_account(seller, currency) if isinstance(seller, Company) else None
    if account is None:
        return fallback
    foreign = (getattr(account.bank_country, "code", "") or UZ) != UZ
    return (account.holder_name_latin if foreign else "") or account.holder_name or fallback


def _text(value: str, *, bold: bool = False) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": value}
    if bold:
        node["marks"] = [{"type": "bold"}]
    return node


def _para(*parts: Any) -> dict[str, Any]:
    nodes = [_text(p) if isinstance(p, str) else p for p in parts if p not in ("", None)]
    # Пустой текстовый узел контракт тела не допускает (подписант не указан и т. п.).
    content = [n for n in nodes if n.get("type") != "text" or n.get("text")]
    return {"type": "paragraph", "content": content} if content else {"type": "paragraph"}


def _party(title: str, name: str, lines: list[str]) -> list[dict[str, Any]]:
    return [_para(_text(title, bold=True)), _para(_text(name or "—", bold=True)), *[_para(line) for line in lines]]


def _parties(seller, profile, buyer, buyer_title: str | None = None, seller_title: str | None = None) -> dict[str, Any]:
    """Две колонки без линий: «Поставщик» и «Плательщик» (у акта — «Покупатель») — как в прежних счёте и акте."""
    seller_name = (getattr(profile, "legal_name", "") or getattr(seller, "name", "") or "").strip()
    seller_inn = (getattr(profile, "inn", "") or getattr(seller, "inn", "") or "").strip()
    seller_lines = ([f"{_('ИНН:')} {seller_inn}"] if seller_inn else []) + _lines(
        getattr(profile, "legal_address", "") or getattr(seller, "legal_address", "")
    )
    buyer_lines: list[str] = []
    if getattr(buyer, "inn", ""):
        buyer_lines.append(f"{_('ИНН:')} {buyer.inn}")
    elif getattr(buyer, "registration_number", ""):
        country = getattr(getattr(buyer, "country", None), "name", "")
        buyer_lines.append(f"{_('Рег. номер:')} {buyer.registration_number}" + (f" ({country})" if country else ""))
    buyer_lines += _lines(getattr(buyer, "legal_address", ""))
    return {
        "type": "table",
        "attrs": {"columnWidths": [50, 50], "variant": "plain"},
        "content": [
            {
                "type": "tableRow",
                "content": [
                    {"type": "tableCell", "content": _party(seller_title or _("Поставщик"), seller_name, seller_lines)},
                    {
                        "type": "tableCell",
                        "content": _party(buyer_title or _("Плательщик"), getattr(buyer, "name", ""), buyer_lines),
                    },
                ],
            }
        ],
    }


def _addressee_person(company, contact):
    """Человек-адресат: получатель сделки, иначе контакт компании с отметкой «главный» (`is_primary`). Первого попавшегося
    контакта по алфавиту не берём — без отметки адресат только организация. Контакт сделки в архиве — как его отсутствие.
    """
    if contact is not None and contact.archived_at is None:
        return contact  # удалённый (архивный) контакт сделки не печатается: как «контакта нет»
    from parties.models import Company, Contact
    from parties.models.contacts import active_contact_q

    if isinstance(company, Company) and company.pk is not None:
        return Contact.objects.filter(active_contact_q(), company=company, is_primary=True).order_by("pk").first()
    return None


def window_of(company, contact=None, *, lang: str = "ru", subdivision: str = "") -> tuple[tuple[str, ...], int | None]:
    """Адресат в окне конверта (стандарт §4 зона 4, Б1): организация полужирным, [подразделение], должность и имя человека
    из записи контрагента, адрес, ИНН; строка без значения не печатается. Человек — только получатель сделки или контакт с
    отметкой «главный»; нет такого — одна организация. Подразделение — параметр: сущности «подразделение» пока нет,
    источник пуст (следующая задача)."""
    from parties.models import Company
    from rt_docs.labels import footer_label

    if company is not None:
        person = _addressee_person(company, contact)
        position = (getattr(person, "position", "") or "").strip()
        name = (getattr(person, "name", "") or "").strip()
        if not name and not isinstance(company, Company):  # образец предпросмотра: текстовое поле «контактное лицо»
            name = (getattr(company, "contact_person", "") or "").strip()
        lines = [company.name or "—", (subdivision or "").strip(), position, name]
        lines += _lines(getattr(company, "legal_address", ""))[:2]
        if getattr(company, "inn", ""):
            lines.append(f"{footer_label('inn', lang)} {company.inn}")
        return tuple(line for line in lines if line), 0
    if contact is not None and getattr(contact, "archived_at", None) is None:  # удалённый человек не печатается
        lines = [getattr(contact, "position", "") or "", contact.name or "—"]
        lines = [line for line in lines if line]
        return tuple(lines), len(lines) - 1
    return (), None


def _article_of(item) -> str:
    """Внутренний артикул компании строки: карточка каталога (ADR-0027) — её артикул."""
    product = getattr(getattr(item, "source_quote_item", None), "product", None) or getattr(item, "product", None)
    return (getattr(product, "sku", "") or "").strip()


def _designation_of(item, own_article: bool = False) -> str:
    """Первая строка позиции стопкой (Б2): обозначение изготовителя — артикул изготовителя и чертёжный номер, как записаны
    в строке документа, исходной строке КП или карточке каталога. Внутренний артикул компании печатается только если его
    включил вид документа (параметр `print_own_article` шаблона вида: у КП — вид «КП», у остальных документов — нет)."""
    source = getattr(item, "source_quote_item", None)
    product = getattr(source, "product", None) or getattr(item, "product", None)

    def first(field: str, *holders) -> str:
        for holder in holders:
            value = (getattr(holder, field, "") or "").strip()
            if value:
                return value
        return ""

    parts = [
        first("mpn", item, source) or first("manufacturer_part_number", product),
        first("gost_drawing", item, source, product),
        _article_of(item) if own_article else "",
    ]
    return " · ".join(dict.fromkeys(part for part in parts if part))


def _unit_of(item) -> str:
    return (getattr(getattr(item, "source_quote_item", None), "unit", "") or getattr(item, "unit", "") or "").strip()


def _local_date(value):
    """Дата документа по часовому поясу компании (Ташкент), а не UTC: счёт от 15.11 не печатается «от 14.11»."""
    from datetime import datetime

    from django.utils import timezone

    if isinstance(value, datetime):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    return value


def _date_text(value) -> str:
    day = _local_date(value)
    return day.strftime("%d.%m.%Y") if day else ""


def _quote_issue_moment(quote):
    """Дата выдачи КП — момент решения директора (иначе отправки); у проекта выдачи ещё не было — печатается сегодняшняя,
    а не дата создания черновика."""
    from django.utils import timezone

    return getattr(quote, "director_decided_at", None) or getattr(quote, "frozen_at", None) or timezone.now()


def _quote_manager(quote):
    """Менеджер КП для клиента — менеджер сделки (продавец), а не сотрудник, считавший себестоимость (`prepared_by`).
    Сделка без менеджера — ответственный, взявший заявку; нет и его — строки менеджера в КП нет."""
    from crm.services.request_executor import shown_executor

    return shown_executor(quote.deal)


def _executor_phone(executor) -> str:
    """Телефон исполнителя в документе — только его собственный; своего нет — строки нет (телефон компании не подставляется)."""
    return (getattr(executor, "phone", "") or "").strip()


def _executor_rows(person, lang: str = "ru", *, group: int = 2) -> list:
    """Строки «Исполнитель», «Телефон», «Почта» инфоблока — одно слово и один вид во всех документах (стандарт §4 зона 3);
    в отдельной группе. Нет исполнителя — строк нет; телефон — только его собственный."""
    from rt_docs import InfoRow, format_phone
    from rt_docs.labels import grid_label

    if person is None or not getattr(person, "is_active", True):
        return (
            []
        )  # то же правило, что у `request_executor.signature_by`: отключённый сотрудник исполнителем не печатается
    rows = [InfoRow(grid_label("executor", lang), person.get_full_name() or person.email, group=group)]
    phone = format_phone(_executor_phone(person))
    if phone:
        rows.append(InfoRow(grid_label("phone", lang), phone, group=group))
    if getattr(person, "email", ""):
        rows.append(InfoRow(grid_label("email", lang), person.email, group=group))
    return rows


def _deal_executor(deal):
    from crm.services.request_executor import shown_executor

    return shown_executor(deal)


def _item_lines(items) -> list:
    """Позиции счёта (и акта, который его зеркалит) — строками таблицы: цена и сумма без НДС."""
    from rt_docs.commercial import Line

    return [
        Line(
            name=it.description,
            quantity=Decimal(it.quantity),
            price=Decimal(it.unit_price_excl_vat),
            amount=Decimal(it.line_total_excl_vat),
        )
        for it in items
    ]


def _sums(totals: dict[str, Any]):
    """Итоги `document_totals` → `rt_docs.commercial.Totals`."""
    from rt_docs.commercial import Totals

    return Totals(
        subtotal=Decimal(totals["subtotal"] or 0),
        vat_amount=Decimal(totals["vat_amount"] or 0),
        total=Decimal(totals["total"] or 0),
        vat_rate=Decimal(totals["vat_rate"]) if totals.get("vat_rate") else None,
        paid=Decimal(totals["amount_paid"]) if totals.get("amount_paid") else None,
        balance=Decimal(totals["balance_due"]) if totals.get("balance_due") is not None else None,
    )


_PLACE_DATE_RE = re.compile(r"<p>([^<]*\S)\s*<span>([^<]+)</span></p>")


def _template_body(body_html: str, *, scalars: dict[str, Any], blocks: dict[str, Any], lang: str) -> dict[str, Any]:
    """Шаблон ERP (санитизированный `body_html`) → тело rt_docs: скаляры — текстом (экранированы), `{{doc.*}}` блоков —
    узлами-блоками `html_to_body`, данные которых передаются в рендер. Неизвестный код остаётся текстом, как и раньше.
    """
    from django.utils.html import escape
    from rt_docs import html_to_body, load_catalog

    from crm.services.document_placeholders import PLACEHOLDER_RE

    def sub(match) -> str:
        code = match.group(1).strip()
        if code in blocks:
            return "{{" + code + "}}"
        if code in scalars:
            return escape("" if scalars[code] is None else str(scalars[code]))
        return match.group(0)

    filled = PLACEHOLDER_RE.sub(sub, body_html or "")
    # «Место<span>дата</span>»: прежняя вёрстка разносила место и дату по краям строки, в теле rt_docs такого выравнивания
    # нет — печатаем через запятую; места нет — только дата (шаблон ничего не подставляет по умолчанию).
    filled = _PLACE_DATE_RE.sub(r"<p>\1, \2</p>", filled)
    return html_to_body(filled, lang=lang, catalog=load_catalog()).body


def _pdf_bytes(result, kind: str, number: str | None) -> bytes:
    """PDF результата рендера; предупреждения генератора (подвал не поместился и т.п.) — в лог с видом и номером
    документа, без названий и реквизитов: иначе их не увидит никто."""
    warnings = getattr(result, "warnings", ())
    if warnings:
        logger.warning("rt_docs render warnings: kind=%s number=%s count=%d", kind, number or "-", len(warnings))
    return result.pdf


def invoice_pdf(invoice, items, totals: dict[str, Any], brand: dict[str, Any], *, draft: bool, body_html: str) -> bytes:
    """Счёт на rt_docs: рамка прежнего счёта (оплата до, договор, «Поставщик» и «Плательщик») и тело по шаблону
    компании, замороженной редакции или образцу платформы; блоки — позиции, итоги с НДС и прописью, платёжные
    реквизиты с назначением, примечание, подписи руководителя и главного бухгалтера."""
    from rt_docs import DocumentMeta, Layout, Money, format_money
    from rt_docs.commercial import items_table, payment_requisites, totals_block
    from rt_docs.pdf import render_pdf

    from crm.services.document_blocks import _draft_scalars, format_document_date

    lang = "ru"
    seller, profile = brand.get("seller"), brand.get("seller_profile")
    ccy = totals.get("ccy") or "UZS"
    issued = invoice.issued_at or invoice.created_at
    lines = _item_lines(items)
    sums = _sums(totals)
    if draft:
        purpose = _("Оплата по счёту")
    else:
        purpose = _("Оплата по счёту № %(number)s от %(doc_date)s") % {
            "number": invoice.number,
            "doc_date": _date_text(issued),
        }
    if invoice.contract_id:
        purpose += _(", договор № %(contract_number)s") % {"contract_number": invoice.contract.number}
    purpose += _(", в т.ч. НДС %(vat_amount)s.") % {
        "vat_amount": format_money(Money(Decimal(invoice.vat_amount or 0), ccy), lang)
    }
    recipient = (getattr(profile, "legal_name", "") or getattr(seller, "name", "") or "—").strip()
    inn = (getattr(profile, "inn", "") or getattr(seller, "inn", "") or "").strip()
    signer = (getattr(profile, "signatory_name", "") or "").strip()
    grid = grid_enabled()
    if grid:
        from rt_docs.commercial import grid_totals_block, stacked_items_table

        lines = [
            replace(line, designation=_designation_of(item), unit=_unit_of(item))
            for line, item in zip(lines, items, strict=True)
        ]
    blocks: dict[str, Any] = {
        "doc.items_table": (
            stacked_items_table(lines, ccy, lang) if grid else items_table(lines, ccy, lang, with_unit=False)
        ),
        "doc.totals": (grid_totals_block(sums, ccy, lang) if grid else totals_block(sums, ccy, lang)),
        "doc.payment_requisites": payment_requisites(
            lang,
            recipient=_recipient_of(seller, ccy, recipient),
            inn=inn,
            bank_lines=_bank_lines(seller, profile, ccy, english=lang == "en"),
            purpose=purpose,
            due=format_money(Money(Decimal(invoice.total_incl_vat or 0), ccy), lang),
        ),
        "doc.notes": (
            [_para(_text(_("Примечание:"), bold=True)), *[_para(line) for line in _lines(invoice.notes)]]
            if (invoice.notes or "").strip()
            else [_para()]
        ),
        "doc.signatures": [
            {
                "type": "signature",
                "attrs": {
                    "parties": [
                        {"role": _("Руководитель:"), **({"name": signer} if signer else {})},
                        {"role": _("Главный бухгалтер:")},
                    ],
                    "stamp": True,
                },
            }
        ],
    }
    scalars = _draft_scalars(
        {
            "doc.number": invoice.number,
            "doc.date": format_document_date(issued),
            "doc.total": format_money(Money(Decimal(invoice.total_incl_vat or 0), ccy), lang),
            "doc.currency": ccy,
        },
        draft,
    )
    body = _template_body(body_html, scalars=scalars, blocks=blocks, lang=lang)
    refs: list[str] = []
    if invoice.due_date:
        refs.append(_("оплата до %(due)s") % {"due": _date_text(invoice.due_date)})
    if invoice.contract_id:
        refs.append(_("по договору № %(contract_number)s") % {"contract_number": invoice.contract.number})
    code = "" if draft else (getattr(invoice, "verification_code", "") or "")
    cabinet = (getattr(settings, "CABINET_URL", "") or "").rstrip("/")
    verification = {
        "verification_code": code or None,
        "verification_url": f"{cabinet}/v/{code}" if code and cabinet else None,
    }
    if grid:
        meta = _invoice_grid_meta(invoice, issued, draft=draft, **verification)
    else:
        head = ([_para("; ".join(refs))] if refs else []) + [_parties(seller, profile, invoice.deal.company)]
        body["doc"]["content"] = head + body["doc"]["content"]
        meta = DocumentMeta(title=_("Счёт на оплату"), number=invoice.number, date=_local_date(issued), **verification)
    result = render_pdf(
        body,
        letterhead=letterhead_of(seller, profile),
        layout=Layout.COMMERCIAL,
        meta=meta,
        blocks=blocks,
        draft=draft,
        highlight_missing=False,
    )
    return _pdf_bytes(result, "invoice", invoice.number)


def _invoice_grid_meta(invoice, issued, *, draft: bool = False, verification_code=None, verification_url=None):
    """Счёт в сетке: инфоблок (номер, дата, оплатить до, договор, проект), плательщик в окне конверта."""
    from rt_docs import DocumentMeta, InfoRow

    deal = invoice.deal
    info = [
        InfoRow(_("Счёт №"), invoice.number or "—", code=True, role="number"),
        InfoRow(_("Дата"), _date_text(issued), role="date"),
    ]
    if invoice.due_date:
        info.append(InfoRow(_("Оплатить до"), _date_text(invoice.due_date)))
    if invoice.contract_id:
        info.append(InfoRow(_("Договор"), f"№ {invoice.contract.number}" + _dated(invoice.contract.created_at)))
    if getattr(deal, "number", ""):
        info.append(InfoRow(_("Проект"), deal.number, code=True))
    info += _executor_rows(_deal_executor(deal))
    addressee, strong = window_of(deal.company, getattr(deal, "contact", None))
    return DocumentMeta(
        title=_("Счёт № %(number)s") % {"number": _("без номера") if draft else (invoice.number or "—")},
        kind_label=_("Счёт на оплату"),
        number=invoice.number,
        date=_local_date(issued),
        addressee=addressee,
        addressee_strong=strong,
        info=tuple(info),
        verification_code=verification_code,
        verification_url=verification_url,
    )


def _moment(value) -> str:
    from django.utils import timezone

    return timezone.localtime(value).strftime("%d.%m.%Y %H:%M") if value else ""


def _dated(value) -> str:
    return " " + _("от %(issued)s") % {"issued": _date_text(value)} if value else ""


def _act_refs(act, invoice) -> list[dict[str, Any]]:
    """Блок `{{doc.refs}}`: проект, договор и счёт — как в прежнем акте (номер проекта, не внутренний id)."""
    parts = [f"{_('Проект:')} {act.deal.number}"] if act.deal.number else []
    if act.contract_id:
        parts.append(f"{_('Договор:')} {act.contract.number}" + _dated(act.contract.created_at))
    if invoice is not None:
        parts.append(f"{_('Счёт:')} {invoice.number}" + _dated(invoice.issued_at))
    return [_para(" · ".join(parts))]


def _signing_party(role: str, *, position: str = "", name: str = "") -> dict[str, Any]:
    return {"role": role, **({"position": position} if position else {}), **({"name": name} if name else {})}


def _signatures(parties: list[dict[str, Any]], details: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Подписи сторон одним видом во всех документах (стандарт §6 п. 7): роль, линия, «подпись · имя», «М. П.» — узлом `signature`;
    сведения об электронной подписи (кто, когда, на каком основании) — двумя колонками под линией. Кода проверки здесь
    нет: он печатается один раз, в подвале."""
    nodes: list[dict[str, Any]] = [{"type": "signature", "attrs": {"parties": parties, "stamp": True}}]
    if any(details):
        nodes.append(_two_columns(details[0] or [_para()], details[1] or [_para()]))
    return nodes


def _act_signatures(act, seller, profile) -> list[dict[str, Any]]:
    """Подписи акта: поставщик и покупатель одним видом (`_signatures`); официальная подпись — подписант, должность и основание,
    ПЭП — отметка и идентификация под линией. QR и код проверки печатает сам rt_docs по `DocumentMeta` один раз, в подвале.
    """
    seller_name = (getattr(profile, "legal_name", "") or getattr(seller, "name", "") or "—").strip()
    seller_details: list[dict[str, Any]] = []
    signer = ""
    if act.verification_code:
        signer = act.signatory_name
        position = act.signatory_position + (f" · {act.signatory_basis_text}" if act.signatory_basis_text else "")
        seller_details = [
            _para(f"{_('Официальная подпись')} · {_moment(act.issuer_signed_at)}"),
            *([_para(position)] if position.strip() else []),
        ]
    elif act.issuer_signer_id:
        seller_details = _pep(act.issuer_signer, act.issuer_signed_at, staff=True)
    elif (getattr(profile, "signatory_name", "") or "").strip():
        position = (getattr(profile, "signatory_position", "") or "").strip()
        signer = profile.signatory_name
        seller_details = [_para(position)] if position else []

    company, contact = act.deal.company, getattr(act.deal, "contact", None)
    buyer = company.name if company else (getattr(contact, "name", "") or "—")
    buyer_details: list[dict[str, Any]] = []
    if act.acceptor_signer_id:
        buyer_details = _pep(act.acceptor_signer, act.acceptor_signed_at, staff=False)
    return _signatures(
        [
            _signing_party(_("От Поставщика:"), position=seller_name, name=signer),
            _signing_party(_("От Покупателя:"), position=buyer),
        ],
        [seller_details, buyer_details],
    )


def act_pdf(act, totals: dict[str, Any], brand: dict[str, Any], *, draft: bool, body_html: str) -> bytes:
    """Акт на rt_docs: тело по шаблону компании, замороженной редакции или образцу платформы; блоки — ссылки на
    сделку, договор и счёт, позиции счёта (акт его зеркалит), итоги с НДС и прописью, оговорка о приёмке, подписи
    сторон. Подписанный акт печатает код и QR проверки (ADR-0024 п. 5), проект — знак «ПРОЕКТ»."""
    from django.conf import settings as django_settings
    from rt_docs import DocumentMeta, Layout, Money, format_money
    from rt_docs.commercial import items_table, totals_block
    from rt_docs.pdf import render_pdf

    from crm.document_wording import resolve_wording_selected
    from crm.services.document_blocks import _draft_scalars

    lang = "ru"
    seller, profile = brand.get("seller"), brand.get("seller_profile")
    ccy = totals.get("ccy") or "UZS"
    invoice = act.invoice
    closing = resolve_wording_selected(getattr(act, "wording_selections", None), profile, "act_closing_text")
    grid = grid_enabled()
    act_items = list(invoice.items.select_related("source_quote_item__product")) if invoice is not None else []
    if grid:
        from rt_docs.commercial import grid_totals_block, stacked_items_table

        act_lines = [
            replace(line, designation=_designation_of(item), unit=_unit_of(item))
            for line, item in zip(_item_lines(act_items), act_items, strict=True)
        ]
        items_block = stacked_items_table(act_lines, ccy, lang)
        totals_nodes = grid_totals_block(_sums(totals), ccy, lang)
    else:
        items_block = items_table(_item_lines(act_items), ccy, lang, with_unit=False)
        totals_nodes = totals_block(_sums(totals), ccy, lang)
    blocks: dict[str, Any] = {
        # В сетке сделка, договор и счёт — в инфоблоке: строка ссылок не печатается.
        "doc.refs": [_para()] if grid else _act_refs(act, invoice),
        "doc.items_table": items_block,
        "doc.totals": totals_nodes,
        "doc.act_closing": [_para(line) for line in _lines(closing)] or [_para()],
        "doc.signatures": _act_signatures(act, seller, profile),
    }
    scalars = _draft_scalars(
        {
            "doc.number": act.number,
            "doc.date": _date_text(act.issued_at),
            "doc.total": format_money(Money(Decimal(act.total_amount or 0), ccy), lang),
        },
        draft,
    )
    body = _template_body(body_html, scalars=scalars, blocks=blocks, lang=lang)
    company, contact = act.deal.company, getattr(act.deal, "contact", None)
    code = "" if draft else (act.verification_code or "")
    cabinet = (getattr(django_settings, "CABINET_URL", "") or "").rstrip("/")
    verification = {
        "verification_code": code or None,
        "verification_url": f"{cabinet}/v/{code}" if code and cabinet else None,
    }
    if grid:
        meta = _act_grid_meta(act, invoice, draft=draft, **verification)
    else:
        body["doc"]["content"] = [_parties(seller, profile, company or contact, _("Покупатель"))] + body["doc"][
            "content"
        ]
        meta = DocumentMeta(
            title=_("Акт приёма-передачи"),
            number=act.number,
            date=_local_date(act.issued_at or act.created_at),
            **verification,
        )
    result = render_pdf(
        body,
        letterhead=letterhead_of(seller, profile),
        layout=Layout.COMMERCIAL,
        meta=meta,
        blocks=blocks,
        draft=draft,
        highlight_missing=False,
    )
    return _pdf_bytes(result, "act", act.number)


def _act_grid_meta(act, invoice, *, draft: bool, verification_code, verification_url):
    """Акт в сетке: инфоблок (номер, дата, договор, счёт, проект), покупатель в окне конверта."""
    from rt_docs import DocumentMeta, InfoRow

    deal = act.deal
    issued = act.issued_at or act.created_at
    info = [
        InfoRow(_("Акт №"), act.number or "—", code=True, role="number"),
        InfoRow(_("Дата"), _date_text(issued), role="date"),
    ]
    if act.contract_id:
        info.append(InfoRow(_("Договор"), f"№ {act.contract.number}" + _dated(act.contract.created_at)))
    if invoice is not None:
        info.append(InfoRow(_("Счёт"), invoice.number or "—", code=True))
    if getattr(deal, "number", ""):
        info.append(InfoRow(_("Проект"), deal.number, code=True))
    info += _executor_rows(_deal_executor(deal))
    addressee, strong = window_of(deal.company, getattr(deal, "contact", None))
    return DocumentMeta(
        title=_("Акт № %(number)s") % {"number": _("без номера") if draft else (act.number or "—")},
        kind_label=_("Акт приёма-передачи"),
        number=act.number,
        date=_local_date(issued),
        addressee=addressee,
        addressee_strong=strong,
        info=tuple(info),
        verification_code=verification_code,
        verification_url=verification_url,
    )


def _two_columns(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "table",
        "attrs": {"columnWidths": [50, 50], "variant": "plain"},
        "content": [
            {
                "type": "tableRow",
                "content": [{"type": "tableCell", "content": left}, {"type": "tableCell", "content": right}],
            }
        ],
    }


def _requisites(title: str, name: str, org, profile=None) -> list[dict[str, Any]]:
    """Полные реквизиты стороны договора: ИНН (или рег. номер), адрес, банк, телефон — как в прежнем блоке."""
    lines: list[str] = []
    inn = (getattr(profile, "inn", "") or getattr(org, "inn", "") or "").strip()
    if inn:
        lines.append(f"{_('ИНН:')} {inn}")
    elif getattr(org, "registration_number", ""):
        country = getattr(getattr(org, "country", None), "name", "")
        lines.append(f"{_('Рег. номер:')} {org.registration_number}" + (f" ({country})" if country else ""))
    address = (getattr(profile, "legal_address", "") or getattr(org, "legal_address", "") or "").strip()
    if address:
        lines.append(f"{_('Адрес:')} {address}")
    lines += _bank_lines(org, profile)
    if getattr(org, "phone", ""):
        from rt_docs import format_phone

        lines.append(f"{_('Тел.:')} {format_phone(org.phone)}")
    signer = (getattr(profile, "signatory_name", "") or "").strip()
    if signer:
        position = (getattr(profile, "signatory_position", "") or "").strip()
        lines.append(f"{position}: {signer}" if position else signer)
    return [_para(_text(title, bold=True)), _para(_text(name or "—", bold=True)), *[_para(line) for line in lines]]


def _pep(signer, signed_at, *, staff: bool) -> list[dict[str, Any]]:
    """Простая электронная подпись: «Имя, должность» из записи человека и отметка времени; без логина и почты."""
    from accounts.services.staff_position import signature_line

    who = signature_line(signer, staff=staff)
    return [
        *([_para(who)] if who else []),
        _para(f"{_('Простая электронная подпись')} · {_moment(signed_at)}"),
    ]


def _contract_tail(contract, sheet, article_no: str, frame=None) -> list[dict[str, Any]]:
    """Блок `{{doc.requisites_and_signatures}}`: статья «Реквизиты и подписи Сторон», реквизиты обеих сторон, подписи
    (официальная — с кодом проверки, ПЭП — с идентификацией) и оговорка о ПЭП."""
    from .contract_frame import supply_frame

    frame = frame or supply_frame()
    company, seller, profile = sheet.company, sheet.seller, sheet.profile
    seller_name = (getattr(profile, "legal_name", "") or getattr(seller, "name", "") or frame.first_party).strip()
    seller_details: list[dict[str, Any]] = []
    ours, theirs = sheet.ours, sheet.theirs
    if contract.verification_code:
        position = contract.signatory_position + (
            f" · {contract.signatory_basis_text}" if contract.signatory_basis_text else ""
        )
        seller_details = [
            _para(f"{_('Официальная подпись')} · {_moment(contract.signed_at)}"),
            *([_para(position)] if position.strip() else []),
            *([_para(_("Подписал: %(name)s") % {"name": ours.signed_by})] if ours.signed_by else []),
        ]
    elif contract.manager_signer_id:
        seller_details = _pep(contract.manager_signer, contract.manager_signed_at, staff=True)
    elif ours.signed_by:  # signed by a person without an account
        seller_details = [_para(_("Подписал: %(name)s") % {"name": ours.signed_by})]
    buyer_details = (
        _pep(contract.client_signer, contract.client_signed_at, staff=False) if contract.client_signer_id else []
    )
    if theirs.accepted_by:
        buyer_details = [*buyer_details, _para(_("Согласовано в кабинете: %(name)s") % {"name": theirs.accepted_by})]
    signatures = _signatures(
        [
            _signing_party(
                frame.first_sign,
                position=ours.position if not seller_details or ours.signed_by else "",
                name=ours.name,
            ),
            _signing_party(frame.second_sign, position=theirs.position, name=theirs.name),
        ],
        [seller_details, buyer_details],
    )
    nodes = [
        {
            "type": "heading",
            "attrs": {"level": 2},
            "content": [_text(_("%(no)s. Реквизиты и подписи Сторон") % {"no": article_no})],
        },
        _two_columns(
            _requisites(frame.first_party, seller_name, seller, profile),
            _requisites(frame.second_party, getattr(company, "name", "") or frame.second_party, company),
        ),
        *signatures,
    ]
    if contract.manager_signer_id or contract.client_signer_id:
        nodes.append(
            _para(
                _(
                    "Документ подписан простой электронной подписью (ПЭП) в соответствии с соглашением сторон об "
                    "электронном документообороте. Подписант идентифицирован по учётной записи платформы; дата и "
                    "время подписания зафиксированы системой."
                )
            )
        )
    return nodes


def contract_pdf(
    contract,
    items,
    totals: dict[str, Any],
    brand: dict[str, Any],
    *,
    draft: bool,
    body_html: str,
    template=None,
    signing: bool = False,
) -> bytes:
    """Договор поставки на rt_docs: стороны в шапке, статьи по шаблону компании, замороженной редакции или образцу;
    блоки — спецификация (Приложение № 1), итоги, формулировки приёмки и ответственности, особые условия, примечание,
    реквизиты и подписи сторон. Подписанный — с кодом и QR проверки, проект — знаком «ПРОЕКТ»."""
    from django.conf import settings as django_settings
    from rt_docs import Layout, Money, format_money
    from rt_docs.commercial import Line, items_table, totals_block
    from rt_docs.labels import quote_label
    from rt_docs.pdf import render_pdf

    from crm.document_wording import resolve_wording_selected
    from crm.services.document_blocks import BLANK, _draft_scalars, format_document_date, without_dateline
    from crm.services.document_placeholders import extract_placeholders

    from .blank import city_of, place_line
    from .contract_frame import frame_of
    from .contract_sheet import sheet_of

    lang = "ru"
    frame = frame_of(template if template is not None else getattr(contract, "template", None))
    sheet = sheet_of(contract, items, seller=brand.get("seller"), seller_profile=brand.get("seller_profile"))
    seller, profile, items = sheet.seller, sheet.profile, sheet.items
    if sheet.body and not contract.frozen_template_body:
        body_html = sheet.body
    from crm.services.document_blocks import with_terms_place

    body_html = with_terms_place(contract, body_html)
    ccy = totals.get("ccy") or "UZS"
    quote = contract.quote if contract.quote_id else None
    selections = getattr(contract, "wording_selections", None)

    def wording(field: str) -> list[dict[str, Any]]:
        return [_para(line) for line in _lines(resolve_wording_selected(selections, profile, field))] or [_para()]

    extra_terms = resolve_wording_selected(selections, profile, "contract_extra_terms_text").strip()
    lines = [
        Line(
            name=it.printed_name or "—",
            quantity=Decimal(it.quantity),
            price=Decimal(it.final_price_excl_vat or 0),
            amount=Decimal(it.line_total or 0),
            unit=it.printed_unit,
        )
        for it in items
    ]
    grid = grid_enabled()
    if grid:
        from rt_docs.commercial import grid_totals_block, stacked_items_table

        lines = [replace(line, designation=it.printed_designation) for line, it in zip(lines, items, strict=True)]
        # «/ 1 шт» is printed under every price or under none
        per_unit = sheet.legacy or all(line.unit for line in lines)
        spec = stacked_items_table(lines, ccy, lang, per_unit=per_unit)
        totals_nodes = grid_totals_block(_sums(totals), ccy, lang)
    else:
        spec = items_table(lines, ccy, lang, with_unit=True)
        totals_nodes = totals_block(_sums(totals), ccy, lang)
    payment = sheet.payment_terms
    if payment and "doc.payment_terms" not in extract_placeholders(body_html):
        totals_nodes = [*totals_nodes, _para(f"{quote_label('payment', lang)}: {payment}")]
    blocks: dict[str, Any] = {
        "doc.spec_table": [_para(_text(_("Приложение № 1. Спецификация"), bold=True)), *spec],
        "doc.totals": totals_nodes,
        "doc.contract_acceptance": wording("contract_acceptance_text"),
        "doc.contract_liability": wording("contract_liability_text"),
        "doc.extra_terms_article": (
            [
                {"type": "heading", "attrs": {"level": 2}, "content": [_text(_("10. Особые условия"))]},
                *[_para(line) for line in _lines(extra_terms)],
            ]
            if extra_terms
            else [_para()]
        ),
        "doc.notes": (
            [
                _para(_text(_("Дополнительные условия:"), bold=True)),
                *[_para(line) for line in _lines(contract.notes)],
            ]
            if (contract.notes or "").strip()
            else [_para()]
        ),
        "doc.requisites_and_signatures": _contract_tail(contract, sheet, "11" if extra_terms else "10", frame),
    }
    vat_rate = getattr(quote, "vat_rate", None) if quote is not None else None
    scalars = _draft_scalars(
        {
            "doc.number": contract.number,
            "doc.date": format_document_date(contract.created_at),
            "doc.place": place_line(seller, profile, lang),
            "doc.total": format_money(Money(Decimal(contract.total_amount or 0), ccy), lang),
            "doc.currency": ccy,
            "doc.vat_rate": f"{int(round(float(vat_rate)))}" if vat_rate is not None else "",
            "doc.delivery_terms": sheet.delivery_terms,
            **({} if sheet.legacy else {"doc.payment_terms": payment or BLANK}),
            "doc.valid_from": (
                _("с %(day)s") % {"day": _date_text(contract.valid_from)}
                if contract.valid_from
                else _("с даты его подписания обеими Сторонами")
            ),
            "doc.valid_until": (
                _("до %(day)s") % {"day": _date_text(contract.valid_until)}
                if contract.valid_until
                else _("до полного исполнения Сторонами своих обязательств")
            ),
        },
        draft,
    )
    # The sheet header already carries the date and the city: the template's own date line is not printed twice.
    if grid and sheet.supply and not sheet.legacy:
        city = city_of(getattr(profile, "legal_address", "") or getattr(seller, "legal_address", ""))
        body_html = without_dateline(body_html, city)
    body = _template_body(body_html, scalars=scalars, blocks=blocks, lang=lang)
    body["doc"]["content"] = [_parties(seller, profile, sheet.company, frame.second_party, frame.first_party)] + body[
        "doc"
    ]["content"]
    code = "" if draft else (contract.verification_code or "")
    cabinet = (getattr(django_settings, "CABINET_URL", "") or "").rstrip("/")
    result = render_pdf(
        body,
        letterhead=letterhead_of(seller, profile),
        layout=Layout.COMMERCIAL,
        meta=_contract_meta(
            contract,
            quote,
            draft=draft,
            grid=grid,
            code=code,
            cabinet=cabinet,
            frame=frame,
            executor=sheet.executor,
            place=city_of(getattr(profile, "legal_address", "") or getattr(seller, "legal_address", "")),
        ),
        blocks=blocks,
        draft=draft,
        signing=signing,
        highlight_missing=False,
    )
    return _pdf_bytes(result, "contract", contract.number)


def _contract_meta(
    contract, quote, *, draft: bool, grid: bool, code: str, cabinet: str, frame, executor=None, place: str = ""
):
    """Договор: в сетке — вид и инфоблок (номер, дата, место, основание, проект) без окна конверта; стороны — в теле."""
    from rt_docs import DocumentMeta, InfoRow

    verification = {
        "verification_code": code or None,
        "verification_url": f"{cabinet}/v/{code}" if code and cabinet else None,
    }
    if not grid:
        return DocumentMeta(
            title=frame.title, number=contract.number, date=_local_date(contract.created_at), **verification
        )
    info = [
        InfoRow(_("Договор №"), contract.number or "—", code=True, role="number"),
        InfoRow(_("Дата"), _date_text(contract.created_at), role="date"),
    ]
    if place:  # место заключения — город продавца из его карточки; не записан — строки нет
        info.append(InfoRow(_("Место"), place))
    if frame.supply and quote is not None and quote.number:
        info.append(InfoRow(_("Основание"), _("Коммерческое предложение № %(number)s") % {"number": quote.number}))
    if getattr(contract.deal, "number", ""):
        info.append(InfoRow(_("Проект"), contract.deal.number, code=True))
    info += _executor_rows(executor)
    return DocumentMeta(
        kind_label=frame.title,
        number=contract.number,
        date=_local_date(contract.created_at),
        info=tuple(info),
        window=False,
        **verification,
    )


def _cell(
    content: list[dict[str, Any]] | str, *, header: bool = False, numeric: bool = False, colspan: int = 1, **attrs
) -> dict[str, Any]:
    paras = [_para(content)] if isinstance(content, str) else content
    node: dict[str, Any] = {"type": "tableHeader" if header else "tableCell", "content": paras or [_para()]}
    cell_attrs = {**({"numeric": True} if numeric else {}), **({"colspan": colspan} if colspan > 1 else {}), **attrs}
    if cell_attrs:
        node["attrs"] = cell_attrs
    return node


def _quote_lines_table(rows: list[dict[str, Any]], quote, *, lead: bool, numbered: bool) -> dict:
    """Таблица КП как прежде: разделы с подытогом и примечания во всю ширину, артикул и ГОСТ под названием, колонка
    «Срок / наличие» — только когда хоть у одной позиции свой срок; цены и суммы без НДС, расходы уже в цене строки."""
    from rt_docs import format_number

    def money(value) -> str:
        return format_number(Decimal(value or 0), "ru")

    def qty(item) -> str:
        from crm.templatetags.document_format import qty as qty_filter

        return qty_filter(item.get("quantity"), item.get("unit"))

    def lead_text(item) -> str:
        if item.get("lead_time_days"):
            return _("до %(days)s дн.") % {"days": item["lead_time_days"]}
        return _("уточняется") if item.get("lead_pending") else _("В наличии")

    columns = [_("№"), _("Наименование"), _("Кол-во"), *([_("Срок / наличие")] if lead else [])]
    # Заголовки сумм — вправо, но с переносом (числовая ячейка не переносится и наползает на соседнюю).
    header = [_cell(title, header=True) for title in columns] + [
        _cell(_("Цена за ед. без НДС"), header=True, align="right"),
        _cell(_("Сумма без НДС"), header=True, align="right"),
    ]
    width = len(header)
    out = [{"type": "tableRow", "content": header}]
    for index, item in enumerate(rows, start=1):
        kind = item.get("display_type", "ITEM")
        if kind == "SECTION":
            out.append(
                {
                    "type": "tableRow",
                    "content": [
                        _cell([_para(_text(item.get("imported_raw_name") or "—", bold=True))], colspan=width - 1),
                        _cell([_para(_text(money(item.get("section_subtotal")), bold=True))], numeric=True),
                    ],
                }
            )
            continue
        if kind == "NOTE":
            note = (item.get("imported_raw_name") or "").strip()
            italic = {"type": "text", "text": note, "marks": [{"type": "italic"}]} if note else ""
            out.append({"type": "tableRow", "content": [_cell([_para(italic)], colspan=width)]})
            continue
        product = item.get("product")
        name = (getattr(product, "name", "") or item.get("imported_raw_name") or "—").strip() or "—"
        sub = " · ".join(
            part
            for part in (
                f"{_('Арт.:')} {item['mpn']}" if item.get("mpn") else "",
                item.get("gost_drawing") or "",
            )
            if part
        )
        cells = [
            _cell(str(item.get("line_no") if not numbered else index)),
            _cell([_para(_text(name, bold=True)), *([_para(sub)] if sub else [])]),
            _cell(qty(item), align="center"),
        ]
        if lead:
            cells.append(_cell(lead_text(item), align="center"))
        cells += [
            _cell(money(item.get("final_price_excl_vat")), numeric=True),
            _cell(money(item.get("line_total")), numeric=True),
        ]
        out.append({"type": "tableRow", "content": cells})
    widths = [5, 43, 10, 12, 15, 15] if lead else [5, 55, 10, 15, 15]
    return {"type": "table", "attrs": {"columnWidths": widths, "variant": "grid"}, "content": out}


def _note_para(*parts: Any) -> dict[str, Any]:
    node = _para(*parts)
    node["attrs"] = {"variant": "note"}
    return node


def _quote_lead_phrase(days, lang: str) -> str:
    """Срок поставки в днях — ОДНА формулировка (колонка позиции и условия КП берут её здесь): «до 150 дн.»."""
    from rt_docs.labels import quote_label

    return quote_label("lead_days", lang).format(n=days)


def _unit_label(unit, lang: str) -> str:
    """Единица измерения на языке документа: справочник единиц (`UnitOfMeasure`, названия uz/en) по коду или русскому
    названию; нет записи или перевода — как записано в строке (текст из данных не переводим)."""
    text = (unit or "").strip()
    if not text or lang == "ru":
        return text
    from django.db.models import Q

    from core.models import UnitOfMeasure

    key = text.rstrip(".")
    row = UnitOfMeasure.objects.filter(Q(code__iexact=key) | Q(name__iexact=key) | Q(name__iexact=text)).first()
    translated = (getattr(row, f"name_{lang}", "") or "").strip() if row is not None else ""
    return translated or text


def _quote_grid_table(
    rows: list[dict[str, Any]],
    quote,
    *,
    lead: bool,
    numbered: bool,
    lang: str,
    ccy: str,
    own_article: bool = False,
) -> dict:
    """Таблица КП в сетке (стандарт §6 п. 2, Б2): позиция стопкой — первой строкой обозначение изготовителя (моно: артикул
    изготовителя и чертёжный номер), затем название; внутренний артикул — только по параметру вида; цена с «/ 1 ед.»;
    разделы с подытогом и примечания во всю ширину. Подписи колонок — на языке документа."""
    from rt_docs import currency_label, format_number
    from rt_docs.commercial import COLUMNS, STACKED
    from rt_docs.labels import quote_label

    from .projection import quote_line_designation

    def money(value) -> str:
        amount = Decimal(value or 0)
        return format_number(amount, lang, decimals=0 if amount == amount.to_integral_value() else 2)

    def qty(item) -> str:
        from crm.templatetags.document_format import qty as qty_filter

        return qty_filter(item.get("quantity"), _unit_label(item.get("unit"), lang))

    def lead_text(item) -> str:
        if item.get("lead_time_days"):
            return _quote_lead_phrase(item["lead_time_days"], lang)
        # Печатается только записанное: строка без срока не получает «в наличии» (стандарт §6 п. 4).
        return quote_label("lead_pending", lang) if item.get("lead_pending") else "—"

    label, stacked, unit_ccy = COLUMNS[lang], STACKED[lang], currency_label(ccy, lang)
    header = [
        _cell(label["no"], header=True),
        _cell(stacked["item"], header=True),
        *([_cell(stacked["lead"], header=True, numeric=True)] if lead else []),
        _cell(label["qty"], header=True, numeric=True),
        _cell(f"{label['price']}, {unit_ccy}", header=True, numeric=True),
        _cell(f"{label['amount']}, {unit_ccy}", header=True, numeric=True),
    ]
    width = len(header)
    out = [{"type": "tableRow", "content": header}]
    for index, item in enumerate(rows, start=1):
        kind = item.get("display_type", "ITEM")
        if kind == "SECTION":
            out.append(
                {
                    "type": "tableRow",
                    "content": [
                        _cell(
                            [_para(_text(item.get("imported_raw_name") or "—", bold=True))],
                            colspan=width - 1,
                        ),
                        _cell(
                            [_para(_text(money(item.get("section_subtotal")), bold=True))],
                            numeric=True,
                        ),
                    ],
                }
            )
            continue
        if kind == "NOTE":
            note = (item.get("imported_raw_name") or "").strip()
            italic = {"type": "text", "text": note, "marks": [{"type": "italic"}]} if note else ""
            out.append({"type": "tableRow", "content": [_cell([_para(italic)], colspan=width)]})
            continue
        product = item.get("product")
        name = (getattr(product, "name", "") or item.get("imported_raw_name") or "—").strip() or "—"
        designation = quote_line_designation(item, own_article=own_article)
        stack = [
            *(
                [
                    _note_para(
                        {
                            "type": "text",
                            "text": designation,
                            "marks": [{"type": "code"}],
                        }
                    )
                ]
                if designation
                else []
            ),
            _para(name),
        ]
        unit = _unit_label(item.get("unit"), lang)
        price = [_para(money(item.get("final_price_excl_vat")))] + (
            [_note_para(f"{stacked['per']} {unit}")] if unit else []
        )
        cells = [
            _cell(str(item.get("line_no") if not numbered else index)),
            _cell(stack),
            *([_cell(lead_text(item), numeric=True)] if lead else []),
            _cell(qty(item), numeric=True),
            _cell(price, numeric=True),
            _cell(money(item.get("line_total")), numeric=True),
        ]
        out.append({"type": "tableRow", "content": cells})
    widths = [5, 43, 9, 12, 16, 15] if lead else [5, 50, 13, 16, 16]
    return {
        "type": "table",
        "attrs": {"columnWidths": widths, "variant": "grid"},
        "content": out,
    }


def _label_rows(rows: list[tuple[str, str]], widths: tuple[int, int] = (35, 65)) -> dict[str, Any]:
    return {
        "type": "table",
        "attrs": {"columnWidths": list(widths), "variant": "plain"},
        "content": [
            {"type": "tableRow", "content": [_cell([_para(_text(label, bold=True))]), _cell(value)]}
            for label, value in rows
            if value
        ],
    }


DOCUMENT_LANGS = ("ru", "uz", "en")


def quote_pdf(
    quote,
    *,
    items,
    optional_items,
    extras: dict[str, Any],
    brand: dict[str, Any],
    draft: bool,
    lang: str = "ru",
) -> bytes:
    """КП на rt_docs — письмо-предложение, как прежде: адресат справа, сведения о КП и менеджере, сопроводительный
    текст, позиции (проекция для клиента: без себестоимости и наценки, расходы — в цене строки), итоги с НДС и
    прописью, опциональные позиции вне итога, условия поставки, штамп подписи. QR — проверка подписанного КП или
    онлайн-версия отправленного; проект — знаком «ПРОЕКТ» без номера.

    `lang` — язык ДОКУМЕНТА (ru, uz, en), а не язык сотрудника, нажавшего кнопку: его задаёт вызывающий (источник языка
    документа у КП появится со следующей задачей; пока — русский). Строки ERP на языке документа даёт `translation.override`.
    """
    from django.conf import settings as django_settings
    from django.utils import translation
    from rt_docs import DocumentMeta, Layout
    from rt_docs.commercial import TOTALS, totals_block
    from rt_docs.pdf import render_pdf

    from crm.services.quotes.verification import ensure_quote_verification, quote_is_signed

    lang = lang if lang in DOCUMENT_LANGS else "ru"
    if grid_enabled():
        with translation.override(lang):
            return _quote_grid_pdf(
                quote,
                items=items,
                optional_items=optional_items,
                extras=extras,
                brand=brand,
                draft=draft,
                lead=bool(brand.get("show_lead_time", True))
                and any(it.get("lead_time_days") or it.get("lead_pending") for it in items),
                lang=lang,
            )
    seller, profile = brand.get("seller"), brand.get("seller_profile")
    totals = extras["totals"]
    ccy = totals.get("ccy") or "UZS"
    lead = bool(brand.get("show_lead_time", True)) and any(
        it.get("lead_time_days") or it.get("lead_pending") for it in items
    )
    company, contact = quote.deal.company, getattr(quote.deal, "contact", None)
    content: list[dict[str, Any]] = []

    addressee: list[dict[str, Any]] = []
    if company is not None:
        addressee = [_para(_text(company.name, bold=True))]
        from parties.models import Company
        from parties.people import contact_name

        person = contact_name(company) if isinstance(company, Company) else getattr(company, "contact_person", "")
        if person:
            addressee.append(_para(person))
    elif contact is not None and getattr(contact, "archived_at", None) is None:
        addressee = ([_para(contact.position)] if getattr(contact, "position", "") else []) + [
            _para(_text(contact.name or "—", bold=True))
        ]
    if addressee:
        content.append(
            {
                "type": "table",
                "attrs": {"columnWidths": [55, 45], "variant": "plain"},
                "content": [
                    {
                        "type": "tableRow",
                        "content": [_cell([_para()]), _cell(addressee)],
                    }
                ],
            }
        )

    manager = _quote_manager(quote)
    info = [
        (_("Дата"), _date_text(_quote_issue_moment(quote))),
        (
            _("Действительно до"),
            _date_text(quote.valid_until) if quote.valid_until else "",
        ),
    ]
    if quote.version and quote.version > 1 and not draft:
        info.insert(0, (_("Версия"), str(quote.version)))
    if manager is not None:
        info += [
            (_("Исполнитель"), manager.get_full_name() or manager.email),
            (_("Телефон"), _executor_phone(manager)),
            (_("Почта"), manager.email or ""),
        ]
    if any(value for _label, value in info):
        content.append(_label_rows(info))

    content += [_para(line) for line in _lines(extras.get("cover_text"))]
    content.append(_quote_lines_table(items, quote, lead=lead, numbered=False))
    content += totals_block(_sums(totals), ccy, lang, total_label=TOTALS[lang]["offer_total"])

    if optional_items:
        content += [
            {
                "type": "heading",
                "attrs": {"level": 3},
                "content": [_text(_("Опционально (не входит в итог)"))],
            },
            _para(_("Позиции ниже предлагаются дополнительно и не включены в «Итого».")),
            _quote_lines_table(
                [{**it, "display_type": "ITEM"} for it in optional_items],
                quote,
                lead=lead,
                numbered=True,
            ),
        ]

    code = "" if draft else ensure_quote_verification(quote)
    signed = quote_is_signed(quote)

    terms = extras.get("quote_terms") or []
    if terms:
        content += [
            {
                "type": "heading",
                "attrs": {"level": 3},
                "content": [_text(_("Условия поставки"))],
            },
            _label_rows([(str(row["label"]), str(row["value"])) for row in terms]),
        ]

    if signed:
        content += [
            _para(_text(_("Подписано"), bold=True)),
            _para(f"{quote.signatory_name} ({quote.signatory_position})"),
            _para(
                f"{quote.signatory_basis_text or _('на основании Устава')} · {_moment(quote.signed_at)}",
            ),
        ]

    cabinet = (getattr(django_settings, "CABINET_URL", "") or "").rstrip("/")
    verify_url = f"{cabinet}/v/{code}" if cabinet and code else None
    number = quote.number or f"{quote.deal_id}-{quote.version}"
    body = _template_body("", scalars={}, blocks={}, lang=lang)  # пустое тело по контракту (версия, язык, поля)
    body["doc"]["content"] = content
    result = render_pdf(
        body,
        letterhead=letterhead_of(seller, profile),
        layout=Layout.COMMERCIAL,
        meta=DocumentMeta(
            title=_("Коммерческое предложение"),
            number=number,
            date=_local_date(_quote_issue_moment(quote)),
            verification_code=code or None,
            verification_url=verify_url or None,
            qr_caption=_quote_verify_caption(verify_url),
        ),
        draft=draft,
        highlight_missing=False,
    )
    return _pdf_bytes(result, "quote", number)


def _quote_verify_caption(verify_url: str | None) -> str | None:
    """IQ-1: подпись у QR КП — адрес страницы проверки без схемы; QR ведёт туда у каждого выпущенного КП."""
    from crm.services.quotes.verification import quote_verify_label

    if not verify_url:
        return None
    return _("Проверить подлинность: %(url)s") % {"url": quote_verify_label(verify_url)}


def quote_request_number(deal) -> str:
    """Строка «Заявка» инфоблока КП — номер заявки, а не проекта: после принятия КП `Deal.number` уже номер проекта."""
    from sales.services import deal_numbers

    return deal_numbers.request_number_of(deal) if getattr(deal, "number", "") else ""


def _company_default_signer(profile, lang: str) -> tuple[str, str]:
    """Подписант профиля документов компании на языке документа: должность (перевод uz/en, иначе русская) и имя."""
    name = (getattr(profile, "signatory_name", "") or "").strip()
    if not name:
        return "", ""
    return _profile_text(profile, "signatory_position", lang), name


def quote_signer(quote, profile, lang: str, executor=None) -> tuple[str, str]:
    """Должность и имя в ряду подписи КП — только то, что записано (стандарт §4 п. 4, Б3; QUOTE-V2-CLIENT). Подписано в
    системе — запись подписанта КП. Иначе — подписант профиля документов (на языке документа), если он записан. Иначе —
    исполнитель заявки (та же запись, что называет исполнителя для подписи письма, `signature_by`): имя и должность, как записаны в «Сотрудниках»;
    должности нет — печатается имя. Нет никого — пусто (и строки «С уважением,» тогда нет). Слов по умолчанию не
    подставляем, роль подписантом не становится: роль — набор прав."""
    from accounts.services.staff_position import position_of
    from crm.services.quotes.verification import quote_is_signed

    if quote_is_signed(quote):
        return (quote.signatory_position or "").strip(), (quote.signatory_name or "").strip()
    position, name = _company_default_signer(profile, lang)
    if name:
        return position, name
    if executor is not None and getattr(executor, "is_active", True):
        person = (executor.get_full_name() or "").strip()
        if person:
            return position_of(executor, lang), person
    return "", ""


def _profile_row(seller, brand):
    """Профиль документов продавца для подписи: уже собранный бланк либо запись компании."""
    row = brand.get("seller_profile")
    if row is None and getattr(seller, "pk", None) is not None:
        from accounts.models import CompanyDocumentProfile

        row = CompanyDocumentProfile.objects.filter(company=seller).first()
    return row


def quote_client_request(deal) -> tuple[str, Any]:
    """«Ваш запрос» из сделки: (номер, дата). Дата — `Deal.requested_on` (дата заявки по документу клиента); номера
    запроса клиента сделка не хранит — источник пуст, разметка готова к «№ … от …». Нет даты — запроса нет."""
    return "", getattr(deal, "requested_on", None)


def _quote_grid_pdf(
    quote,
    *,
    items,
    optional_items,
    extras,
    brand,
    draft: bool,
    lead: bool,
    lang: str = "ru",
) -> bytes:
    """КП в сетке документа (стандарт §4–§6): вид и инфоблок справа, адресат под «Кому» в окне конверта, вводный текст,
    позиции стопкой, итоги, опциональные позиции вне итога, условия парами, примечания, ряд подписи; QR и проверка — в
    подвале каждой страницы. Язык, подписи и значения по умолчанию — параметры, не константы `rt_docs`."""
    from django.conf import settings as django_settings
    from rt_docs import DocumentMeta, InfoRow, Layout, format_date
    from rt_docs.commercial import TOTALS, conditions_block, grid_totals_block
    from rt_docs.labels import NO_NUMBER, grid_label, quote_label
    from rt_docs.pdf import render_pdf

    from crm.services.quotes.verification import ensure_quote_verification, quote_is_signed

    from .blank import quote_condition_pairs, quote_cover_text
    from .defaults import DEFAULT_WHAT_NEXT

    seller, profile = brand.get("seller"), brand.get("seller_profile")
    totals = extras["totals"]
    ccy = totals.get("ccy") or "UZS"
    deal = quote.deal
    company, contact = deal.company, getattr(deal, "contact", None)
    number = quote.number or f"{quote.deal_id}-{quote.version}"
    manager = _quote_manager(quote)
    request_number, request_date = quote_client_request(deal)
    request_text = format_date(_local_date(request_date), lang, long=False) if request_date else ""

    # Инфоблок тремя группами (стандарт §4 зона 3): документ → «Ваш запрос» → исполнитель. Внутренний номер заявки не печатается,
    # срок действия — только в условиях (§6 п. 4).
    info = [
        InfoRow(quote_label("number", lang), number, code=True, role="number"),
        InfoRow(
            grid_label("date", lang),
            _date_text(_quote_issue_moment(quote)),
            role="date",
        ),
    ]
    if quote.version and quote.version > 1 and not draft:
        info.append(InfoRow(quote_label("version", lang), str(quote.version)))
    if request_text:
        key = "number_from_date" if request_number else "from_date"
        info.append(
            InfoRow(
                quote_label("your_request", lang),
                quote_label(key, lang).format(number=request_number, date=request_text),
                group=1,
            )
        )
    info += _executor_rows(manager, lang)

    deal_created = getattr(deal, "created_at", None)
    kind_params = extras.get("quote_params") or {}
    cover = quote_cover_text(
        edited=getattr(quote, "cover_text", None),
        template=extras.get("quote_template"),
        lang=lang,
        seller_name=_seller_name(seller, profile),
        buyer_name=getattr(company, "name", "") or "",
        deal_ref=_date_text(deal_created) if deal_created else "",
        request_text=request_text,
    )
    content: list[dict[str, Any]] = [_para(line) for line in _lines(cover)]
    own_article = bool(kind_params.get("print_own_article"))
    content.append(
        _quote_grid_table(items, quote, lead=lead, numbered=False, lang=lang, ccy=ccy, own_article=own_article)
    )
    content += grid_totals_block(_sums(totals), ccy, lang, total_label=TOTALS[lang]["offer_total"])
    if optional_items:
        content += [
            {
                "type": "heading",
                "attrs": {"level": 3},
                "content": [_text(quote_label("optional", lang))],
            },
            _quote_grid_table(
                [{**it, "display_type": "ITEM"} for it in optional_items],
                quote,
                lead=lead,
                numbered=True,
                lang=lang,
                ccy=ccy,
                own_article=own_article,
            ),
        ]
    data = extras.get("terms_data") or {}
    content += conditions_block(quote_condition_pairs(data, lang, lead_in_column=lead))
    if data.get("notes"):
        content.append(
            {
                "type": "orderedList",
                "content": [{"type": "listItem", "content": [_note_para(text)]} for text in data["notes"]],
            }
        )

    # без исполнителя «контакты выше» нет — текст без этой ссылки
    content.append(_para(DEFAULT_WHAT_NEXT["quote" if _executor_rows(manager, lang) else "quote_no_executor"][lang]))

    position, signer = quote_signer(quote, _profile_row(seller, brand), lang, executor=manager)
    party = {key: value for key, value in (("position", position), ("name", signer)) if value}
    basis = (quote.signatory_basis_text or "").strip()
    # Основание полномочий: доверенность, приказ — печатается (ADR-0024 п. 5); «Устав» по умолчанию не возвращаем.
    basis_text = basis if quote_is_signed(quote) and quote.signatory_basis != "charter" and basis else None
    # Место подписи и печати — параметр вида «КП» (`sign_place`): по умолчанию нет, КП законченный документ без пустого
    # места (владелец 2026-12-15); подлинность — QR и «Проверка:» в подвале.
    content.append(
        {"type": "signature", "attrs": {"parties": [party], "sign_place": bool(kind_params.get("sign_place"))}}
    )

    code = "" if draft else ensure_quote_verification(quote)
    signed = quote_is_signed(quote)
    cabinet = (getattr(django_settings, "CABINET_URL", "") or "").rstrip("/")
    verify_url = f"{cabinet}/v/{code}" if cabinet and code else None
    addressee, strong = window_of(company, contact, lang=lang)
    body = _template_body("", scalars={}, blocks={}, lang=lang)
    body["doc"]["content"] = content
    result = render_pdf(
        body,
        letterhead=letterhead_of(seller, profile, lang),
        layout=Layout.COMMERCIAL,
        meta=DocumentMeta(
            title=quote_label("title", lang).format(number=NO_NUMBER[lang] if draft else number),
            kind_label=quote_label("kind", lang),
            number=number,
            date=_local_date(_quote_issue_moment(quote)),
            addressee=addressee,
            addressee_strong=strong,
            info=tuple(info),
            verification_code=code or None,
            verification_url=verify_url or None,
            # «С уважением,» без подписанта повисает над пустотой: нет ни имени, ни должности — строки нет (стандарт §4 п. 4)
            closing=quote_label("regards", lang) if (party or signed) else None,
            basis_text=basis_text,
            signed_text=_moment(quote.signed_at) if signed else None,
        ),
        draft=draft,
        highlight_missing=False,
    )
    return _pdf_bytes(result, "quote", number)
