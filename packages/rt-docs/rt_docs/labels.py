"""Подписи оформления документа по языку документа (не интерфейса): номера страниц, реквизиты письма, подписи."""

from __future__ import annotations

from .model import Lang

PAGE_OF: dict[Lang, tuple[str, str, str]] = {
    # (до номера, между номером и числом страниц, после) — «Стр. 2 из 3», «Sahifa 2, jami 3», «Page 2 of 3»
    "ru": ("Стр. ", " из ", ""),
    "uz": ("Sahifa ", ", jami ", ""),
    "en": ("Page ", " of ", ""),
}
STAMP: dict[Lang, str] = {"ru": "М. П.", "uz": "M. Ö.", "en": "Seal"}
SIGN: dict[Lang, str] = {"ru": "подпись", "uz": "imzo", "en": "signature"}
EXECUTOR: dict[Lang, str] = {"ru": "Исполнитель: ", "uz": "Ijroçi: ", "en": "Executor: "}
REPLY_TO: dict[Lang, str] = {"ru": "На ", "uz": "Javoban: ", "en": "Re: "}
MISSING_BLOCK: dict[Lang, str] = {
    "ru": "Блок «{label}»: данные подставит система",
    "uz": "«{label}» bloki: maʼlumotlarni tizim qöyadi",
    "en": "Block “{label}”: the system will insert the data",
}


#: Проект (ADR-0024 п. 4): знак на каждой странице, замена номера, надпись в колонтитуле — по языку документа.
DRAFT_MARK: dict[Lang, str] = {"ru": "ПРОЕКТ", "uz": "LOYIHA", "en": "DRAFT"}
DRAFT_FOOTER: dict[Lang, str] = {
    "ru": "Проект — не является официальным документом",
    "uz": "Loyiha — rasmiy hujjat emas",
    "en": "Draft — not an official document",
}
#: The signing view while the route is open: the text reads as it will be signed, the header says it is not.
SIGNING_NOTE: dict[Lang, str] = {
    "ru": "На подписании · не подписан",
    "uz": "Imzolaşda · imzolanmagan",
    "en": "Awaiting signature · not signed",
}
NO_NUMBER: dict[Lang, str] = {"ru": "без номера", "uz": "raqamsiz", "en": "no number"}
NO_DATE = "—"

#: Проверка подлинности (ADR-0024 п. 5): код в колонтитуле и QR-код на последней странице.
VERIFY_CODE: dict[Lang, str] = {
    "ru": "Код проверки: ",
    "uz": "Tekşiriş kodi: ",
    "en": "Verification code: ",
}
VERIFY_QR_NOTE: dict[Lang, str] = {
    "ru": "Проверка подлинности документа",
    "uz": "Hujjatning haqiqiyligini tekşiriş",
    "en": "Verify document authenticity",
}


def number_line(lang: Lang, number: str | None, date_text: str | None) -> str:
    """Регистрационный номер и дата письма: «№ ИСХ-015/26 от 28.10.2026»."""
    if number and date_text:
        return {
            "ru": f"№ {number} от {date_text}",
            "uz": f"{date_text} № {number}",
            "en": f"No. {number} of {date_text}",
        }[lang]
    if number:
        return {"ru": f"№ {number}", "uz": f"№ {number}", "en": f"No. {number}"}[lang]
    return date_text or ""


#: Подписи сетки документа по языку документа (стандарт §4–§5): вид, метки инфоблока, подвал, отметка подписи.
#: Узбекский — латиница нового алфавита владельца (Ö Ğ Ş Ç вместо Oʻ Gʻ Sh Ch).
GRID_LABELS: dict[str, dict[Lang, str]] = {
    "kind_letter": {"ru": "Письмо", "uz": "Xat", "en": "Letter"},
    "kind_memo": {"ru": "Служебная записка", "uz": "Xizmat yozuvi", "en": "Memo"},
    "number_out": {"ru": "Исх. №", "uz": "Çiqiş №", "en": "Outgoing No."},
    "date": {"ru": "Дата", "uz": "Sana", "en": "Date"},
    "reply_to": {"ru": "На ваш №", "uz": "Sizning №", "en": "Your ref."},
    "project": {"ru": "Проект", "uz": "Loyiha", "en": "Project"},
    "executor": {"ru": "Исполнитель", "uz": "Ijroçi", "en": "Executor"},
    "phone": {"ru": "Телефон", "uz": "Telefon", "en": "Phone"},
    "email": {"ru": "Почта", "uz": "Poçta", "en": "Email"},
    "verify": {"ru": "Код проверки", "uz": "Tekşiriş kodi", "en": "Verification code"},
    "management": {"ru": "Руководство", "uz": "Rahbariyat", "en": "Management"},
    "internal_note": {"ru": "Внутренний документ", "uz": "Içki hujjat", "en": "Internal document"},
    "signed": {"ru": "Подписано электронно", "uz": "Elektron imzolangan", "en": "Signed electronically"},
    "to": {"ru": "Кому", "uz": "Kimga", "en": "To"},
    "verify_line": {"ru": "Проверка", "uz": "Tekşiriş", "en": "Verify"},
}

#: Подписи коммерческого предложения по языку документа (стандарт §6): инфоблок, шапка, условия, строки позиций.
#: Язык — параметр вызова (`lang`), а не язык интерфейса того, кто нажал кнопку. Узбекский — Ö Ğ Ş Ç.
QUOTE_LABELS: dict[str, dict[Lang, str]] = {
    "kind": {"ru": "Коммерческое предложение", "uz": "Tijorat taklifi", "en": "Commercial offer"},
    "title": {
        "ru": "Коммерческое предложение № {number}",
        "uz": "Tijorat taklifi № {number}",
        "en": "Commercial offer No. {number}",
    },
    "number": {"ru": "Номер", "uz": "Raqam", "en": "Number"},
    "valid_until": {"ru": "Действует до", "uz": "Amal qiliş muddati", "en": "Valid until"},
    "version": {"ru": "Версия", "uz": "Versiya", "en": "Version"},
    "request": {"ru": "Заявка", "uz": "Ariza", "en": "Request"},
    "your_request": {"ru": "Ваш запрос", "uz": "Sizning sörovingiz", "en": "Your inquiry"},
    "from_date": {"ru": "от {date}", "uz": "{date} dan", "en": "dated {date}"},
    "number_from_date": {
        "ru": "№ {number} от {date}",
        "uz": "{date} dagi № {number}",
        "en": "No. {number} dated {date}",
    },
    "manager": {"ru": "Менеджер", "uz": "Menejer", "en": "Manager"},
    "executor": {"ru": "Исполнитель", "uz": "Ijroçi", "en": "Executor"},
    "regards": {"ru": "С уважением,", "uz": "Hurmat bilan,", "en": "Sincerely,"},
    "optional": {
        "ru": "Опционально (не входит в итог)",
        "uz": "Qöşimça (jami summaga kirmaydi)",
        "en": "Optional (not included in the total)",
    },
    "payment": {"ru": "Условия оплаты", "uz": "Tölov şartlari", "en": "Payment terms"},
    "basis": {"ru": "Базис поставки", "uz": "Yetkazib beriş bazisi", "en": "Delivery basis"},
    "lead": {"ru": "Срок поставки", "uz": "Yetkazib beriş muddati", "en": "Delivery time"},
    "valid": {"ru": "Срок действия", "uz": "Amal qiliş muddati", "en": "Validity"},
    "warranty": {"ru": "Гарантия", "uz": "Kafolat", "en": "Warranty"},
    "lead_days": {"ru": "до {n} дн.", "uz": "{n} kungaça", "en": "up to {n} days"},
    "in_stock": {"ru": "в наличии", "uz": "mavjud", "en": "in stock"},
    "lead_pending": {"ru": "уточняется", "uz": "aniqlanmoqda", "en": "to be confirmed"},
    "warranty_months": {"ru": "{n} мес.", "uz": "{n} oy", "en": "{n} months"},
    # Редакция правил Incoterms после кода и места базиса («DDP Ташкент, Incoterms 2020»): одно и то же на всех языках.
    "incoterms_rules": {"ru": "Incoterms 2020", "uz": "Incoterms 2020", "en": "Incoterms 2020"},
}


#: Подписи подвала сетки по языку документа: колонки реквизитов компании (стандарт §4 «Подвал»).
FOOTER_LABELS: dict[str, dict[Lang, str]] = {
    "inn": {"ru": "ИНН", "uz": "STIR", "en": "TIN"},
    "phone": {"ru": "Тел.:", "uz": "Tel.:", "en": "Tel.:"},
    "mfo": {"ru": "МФО", "uz": "MFO", "en": "MFO"},
    "account": {"ru": "р/с", "uz": "h/r", "en": "Acc."},
    "account_foreign": {"ru": "Счёт", "uz": "Hisob", "en": "Account"},
    "registration": {"ru": "Рег. №", "uz": "Röyxat №", "en": "Reg. No."},
    "vat": {"ru": "Код НДС", "uz": "QQS kodi", "en": "VAT code"},
}


def footer_label(key: str, lang: Lang) -> str:
    return FOOTER_LABELS[key][lang]


def grid_label(key: str, lang: Lang) -> str:
    return GRID_LABELS[key][lang]


def quote_label(key: str, lang: Lang) -> str:
    return QUOTE_LABELS[key][lang]
