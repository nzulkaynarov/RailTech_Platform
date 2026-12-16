"""Значения бланка по умолчанию на стороне ERP — в одном месте (правило владельца 2026-12-14: ничего не зашито в `rt_docs`).

Это параметры вызова генератора: позже их задаст шаблон вида («КП»), сейчас — эти константы. Должностей и других слов,
которые подставлялись бы вместо записанных в настройках, здесь нет и быть не должно.
"""

from __future__ import annotations

#: Печатать ли внутренний артикул компании в стопке позиции (Б2). Выключено; включает шаблон вида — задача «шаблон КП».
PRINT_OWN_ARTICLE = False

#: Вводный текст КП, когда в профиле документов текст пуст (стандарт §4 зона 6): 1–2 абзаца, абзацы — через перевод строки.
#: Узбекский — латиница нового алфавита (Ö Ğ Ş Ç). Подстановки: {{seller}}, {{buyer}}, {{deal}}, {{request}}.
DEFAULT_COVER_TEXT: dict[str, str] = {
    "ru": (
        "{{seller}} благодарит Вас за проявленный интерес к нашей продукции и услугам.\n"
        "В ответ на Ваш запрос{{request}} предлагаем следующие позиции:"
    ),
    "uz": (
        "{{seller}} mahsulot va xizmatlarimizga bildirgan qiziqişingiz uçun Sizga minnatdorçilik bildiradi.\n"
        "Sizning sörovingiz{{request}} böyiça quyidagi pozitsiyalarni taklif etamiz:"
    ),
    "en": (
        "{{seller}} thanks you for your interest in our products and services.\n"
        "In response to your inquiry{{request}}, we offer the following items:"
    ),
}

#: Как «Ваш запрос» встраивается во вводный текст: « от 14.12.2026» / « (14.12.2026)» / « dated 14.12.2026».
COVER_REQUEST_FORMAT: dict[str, str] = {
    "ru": " от {date}",
    "uz": " ({date})",
    "en": " dated {date}",
}

#: Строка «Что дальше» (решение владельца 2026-12-15, п. 2) — только в КП, у счёта такой строки нет: как принять, к кому
#: обратиться и что КП не обязывает стороны — договор возникает с оплатой счёта. Текст вида документа, а не код вёрстки: в
#: один шаг с вводным текстом уйдёт в шаблон вида («Шаблон КП»). Исполнитель и его контакты — в инфоблоке выше; нет
#: исполнителя — `quote_no_executor`, без ссылки на контакты. Узбекский — латиница нового алфавита (Ö Ğ Ş Ç).
DEFAULT_WHAT_NEXT: dict[str, dict[str, str]] = {
    "quote": {
        "ru": (
            "Чтобы принять предложение, сообщите исполнителю (контакты выше) — мы выставим счёт. "
            "Предложение не обязывает стороны: договор возникает с оплатой счёта."
        ),
        "uz": (
            "Taklifni qabul qiliş uçun ijroçiga xabar bering (aloqa maʼlumotlari yuqorida) — biz hisob-faktura taqdim etamiz. "
            "Taklif tomonlarni majbur etmaydi: şartnoma hisob tölanganda tuziladi."
        ),
        "en": (
            "To accept the offer, tell the executor (contact details above) and we will issue an invoice. "
            "The offer does not bind the parties: the contract arises when the invoice is paid."
        ),
    },
    "quote_no_executor": {
        "ru": (
            "Чтобы принять предложение, сообщите нам — мы выставим счёт. "
            "Предложение не обязывает стороны: договор возникает с оплатой счёта."
        ),
        "uz": (
            "Taklifni qabul qiliş uçun bizga xabar bering — biz hisob-faktura taqdim etamiz. "
            "Taklif tomonlarni majbur etmaydi: şartnoma hisob tölanganda tuziladi."
        ),
        "en": (
            "To accept the offer, let us know and we will issue an invoice. "
            "The offer does not bind the parties: the contract arises when the invoice is paid."
        ),
    },
}
