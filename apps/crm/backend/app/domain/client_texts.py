"""Тексты клиенту — один файл на трёх языках (SPEC-v3 §8, D1-9): подтверждение запроса с сайта, «Заявка принята»,
приглашение в кабинет и ответы бота на `/start`. Узбекский — новая латиница (Ö Ğ Ş Ç).

Без внутренних терминов: клиент не видит «лид», «сделка», «расчёт», коды и номера CRM; срок ответа — без минут: «в рабочее время». Чистые функции:
возвращают готовый текст
(бот) или тему и тело (письмо); получатель, канал и повторы — в `services/client_notices.py`.
Подписи кнопок — отсюда же.
Тексты, которые админ правит в «Настройках» (приветствие, согласие), остаются в `settings.texts`;
здесь — то, что отправляют
процессы D1-9, а не диалог бота.
"""

from dataclasses import dataclass
from typing import Final

LANGUAGES: Final = ("ru", "uz", "en")


@dataclass(frozen=True, slots=True)
class Mail:
    subject: str
    body: str


def lang(code: str | None) -> str:
    return code if code in LANGUAGES else "ru"


def _pick(table: dict[str, str], language: str | None) -> str:
    return table[lang(language)]


def _greet(language: str, name: str) -> str:
    clean = " ".join((name or "").split())
    table = {
        "ru": f"Здравствуйте, {clean}!" if clean else "Здравствуйте!",
        "uz": f"Assalomu alaykum, {clean}!" if clean else "Assalomu alaykum!",
        "en": f"Hello, {clean}!" if clean else "Hello!",
    }
    return table[language]


# ── Подтверждение запроса с сайта ────────────────────────────────────────────────────────────────

_CONFIRM_LEAD: Final = {
    "ru": "Мы получили вашу заявку. Менеджер свяжется с вами в рабочее время.",
    "uz": "Arizangizni qabul qildik. Menejer iş vaqtida siz bilan bağlanadi.",
    "en": "We have received your request. A manager will contact you during business hours.",
}
_CONFIRM_SUBJECT: Final = {
    "ru": "Мы получили ваш запрос",
    "uz": "Sörovingizni qabul qildik",
    "en": "We have received your request",
}
_CONFIRM_BOT: Final = {
    "ru": "Удобнее общаться в Telegram? Откройте нашего бота — вся переписка будет в одном месте:",
    "uz": "Telegramda qulayroqmi? Botimizni oçing — barça yozişmalar bir joyda böladi:",
    "en": "Prefer Telegram? Open our bot and keep the whole conversation in one place:",
}


def web_confirmation_bot(language: str | None, name: str) -> str:
    """Сообщение в Telegram, если у запроса с сайта уже есть чат с ботом."""
    code = lang(language)
    return f"{_greet(code, name)}\n\n{_pick(_CONFIRM_LEAD, code)}"


def web_confirmation_mail(
    language: str | None, name: str, company: str, bot_link: str | None
) -> Mail:
    """Письмо-подтверждение без цитаты запроса (на указанный адрес его может написать кто угодно: письмо не
    должно пересылать чужой текст); ссылка на бота — подписанная, выдана системой (`start_link.issue_lead_link`)."""
    code = lang(language)
    parts = [_greet(code, name), _pick(_CONFIRM_LEAD, code)]
    if bot_link:
        parts.append(f"{_pick(_CONFIRM_BOT, code)}\n{bot_link}")
    parts.append(f"— {company}" if company else "")
    return Mail(_pick(_CONFIRM_SUBJECT, code), "\n\n".join(p for p in parts if p) + "\n")


# ── «Заявка принята, считаем» ────────────────────────────────────────────────────────────────────

_ACCEPTED_BOT: Final = {
    "ru": "Заявка{n} принята. Готовим КП — пришлём его сюда.",
    "uz": "Ariza{n} qabul qilindi. Tijorat taklifini tayyorlayapmiz — şu yerga yuboramiz.",
    "en": "Request{n} accepted. We're preparing a quote and will send it here.",
}
_ACCEPTED_SUBJECT: Final = {
    "ru": "Заявка{n} принята",
    "uz": "Ariza{n} qabul qilindi",
    "en": "Request{n} is accepted",
}
_ACCEPTED_MAIL_CABINET: Final = {
    "ru": "Статус заявки и все документы — в личном кабинете:",
    "uz": "Ariza holati va barça hujjatlar şaxsiy kabinetda:",
    "en": "The status of your request and all documents are in your account:",
}
_OPEN_CABINET: Final = {"ru": "Открыть кабинет", "uz": "Kabinetni oçiş", "en": "Open account"}


def open_cabinet_label(language: str | None) -> str:
    return _pick(_OPEN_CABINET, language)


def _n(number: str) -> str:
    clean = " ".join((number or "").split())
    return f" {clean}" if clean else ""


def request_accepted_bot(language: str | None, number: str) -> str:
    return _pick(_ACCEPTED_BOT, language).format(n=_n(number))


def request_accepted_mail(language: str | None, name: str, number: str, cabinet_url: str) -> Mail:
    code = lang(language)
    lines = [_greet(code, name), _pick(_ACCEPTED_BOT, code).format(n=_n(number))]
    if cabinet_url:
        lines.append(f"{_pick(_ACCEPTED_MAIL_CABINET, code)}\n{cabinet_url}")
    return Mail(_pick(_ACCEPTED_SUBJECT, code).format(n=_n(number)), "\n\n".join(lines) + "\n")


# ── Приглашение в кабинет через Telegram ────────────────────────────────────────────────────────

_INVITE_BOT: Final = {
    "ru": (
        "{greeting}\n\nВас пригласили в личный кабинет «{company}»: заявки, коммерческие предложения, договоры и счета — "
        "в одном месте. Нажмите кнопку ниже, вход — по вашему аккаунту Telegram."
    ),
    "uz": (
        "{greeting}\n\nSiz «{company}» şaxsiy kabinetiga taklif qilindingiz: arizalar, tijorat takliflari, şartnomalar va "
        "hisoblar bir joyda. Quyidagi tugmani bosing — kiriş Telegram akkauntingiz orqali."
    ),
    "en": (
        "{greeting}\n\nYou have been invited to the “{company}” account: requests, quotes, contracts and invoices "
        "in one place. Tap the button below — you sign in with your Telegram account."
    ),
}


def invite_bot(language: str | None, name: str, company: str) -> str:
    code = lang(language)
    return _pick(_INVITE_BOT, code).format(
        greeting=_greet(code, name), company=company or "RailTech"
    )


# ── Ответы бота на `/start` ─────────────────────────────────────────────────────────────────────

_START_DEAL: Final = {
    "ru": "Вижу вашу заявку{title}. Напишите, что хотите уточнить, — передам менеджеру.",
    "uz": "Arizangizni kördim{title}. Nimani aniqlaştirmoqçi ekaningizni yozing — menejerga uzataman.",
    "en": "I can see your request{title}. Tell me what you would like to clarify and I will pass it to your manager.",
}
_START_LEAD_BOUND: Final = {
    "ru": "Заявка получена и связана с этим чатом. Ответ — здесь.",
    "uz": "Ariza qabul qilindi va şu çat bilan boğlandi. Javob — şu yerda.",
    "en": "Your request has been received and linked to this chat. The reply comes here.",
}
_START_LINK_STALE: Final = {
    "ru": "Эта ссылка устарела или уже использована. Просто напишите нам здесь — поможем.",
    "uz": "Bu havola eskirgan yoki allaqaçon işlatilgan. Şu yerga yozing — yordam beramiz.",
    "en": "This link has expired or has already been used. Just write to us here and we will help.",
}


def start_deal(language: str | None, title: str | None) -> str:
    clean = " ".join((title or "").split())
    return _pick(_START_DEAL, language).format(title=f" «{clean}»" if clean else "")


def start_lead_bound(language: str | None) -> str:
    return _pick(_START_LEAD_BOUND, language)


def start_link_stale(language: str | None) -> str:
    return _pick(_START_LINK_STALE, language)


# ── Привязка Telegram контактом из кабинета (NOTIFY-1, ADR-0023 п. 3) ────────────────────────────────

_CONTACT_LINK_BOUND: Final = {
    "ru": "Готово, Telegram подключён к кабинету «{company}». Уведомления о предложениях, счетах, актах и ответы "
    "менеджера будут приходить сюда. Кабинет открывается кнопкой меню бота.",
    "uz": "Tayyor, Telegram «{company}» kabinetiga ulandi. Takliflar, hisob-fakturalar, dalolatnomalar haqidagi "
    "bildirişnomalar va menejer javoblari şu yerga keladi. Kabinet bot menyusidagi tugma orqali oçiladi.",
    "en": "Done, Telegram is connected to the «{company}» account. Notifications about quotes, invoices, acts and your "
    "manager's replies will arrive here. Open the account with the bot's menu button.",
}
#: Один нейтральный отказ на любой непригодный токен: повтор, чужой, подделанный, просроченный, несуществующий контакт.
_CONTACT_LINK_REFUSED: Final = {
    "ru": "Эта ссылка не подходит: она устарела или уже использована. Откройте в кабинете Профиль → «Уведомления» и "
    "нажмите «Подключить» ещё раз.",
    "uz": "Bu havola mos emas: u eskirgan yoki allaqaçon işlatilgan. Kabinetda Profil → «Bildirişnomalar» bölimini "
    "oçing va «Ulaş» tugmasini yana bosing.",
    "en": "This link does not work: it has expired or has already been used. Open Profile → “Notifications” in your "
    "account and press “Connect” again.",
}
_CONTACT_LINK_TAKEN: Final = {
    "ru": "Этот Telegram уже подключён к кабинету другого человека, поэтому подключить его здесь нельзя. Напишите менеджеру — "
    "он поможет.",
    "uz": "Bu Telegram allaqaçon boşqa odamning kabinetiga ulangan, şuning uçun uni bu yerda ulab bölmaydi. "
    "Menejerga yozing — yordam beradi.",
    "en": "This Telegram account is already connected to someone else's account, so it cannot be connected here. Write to your "
    "manager and they will help.",
}


_CONTACT_LINK_TEST: Final = {
    "ru": "Проверка связи: уведомления кабинета «{company}» приходят сюда. Всё работает.",
    "uz": "Aloqa tekşiruvi: «{company}» kabineti bildirişnomalari şu yerga keladi. Hammasi işlayapti.",
    "en": "Connection check: notifications from the «{company}» account arrive here. Everything works.",
}


def contact_link_test(language: str | None, company: str | None) -> str:
    clean = " ".join((company or "").split())
    return _pick(_CONTACT_LINK_TEST, language).format(company=clean).replace(" «»", "")


_SECURITY_NOTICE: Final = {
    "bank_requisites_change_requested": {
        "ru": "Важно: в кабинете «{company}» подан запрос на смену банковских реквизитов компании. Реквизиты изменятся только "
        "после проверки сотрудником. Если это были не вы — срочно свяжитесь с менеджером.",
        "uz": "Muhim: «{company}» kabinetida kompaniya bank rekvizitlarini özgartiriş sörovi yuborildi. Rekvizitlar faqat "
        "xodim tekşiruvidan söng özgaradi. Agar bu siz bölmasangiz, zudlik bilan menejerga yozing.",
        "en": "Important: a request to change the bank details of «{company}» has been submitted. The details change only "
        "after a staff check. If this was not you, contact your manager immediately.",
    },
    "bank_requisites_changed": {
        "ru": "Сотрудник подтвердил смену банковских реквизитов компании «{company}». Новые реквизиты действуют.",
        "uz": "Xodim «{company}» kompaniyasi bank rekvizitlarini özgartirişni tasdiqladi. Yangi rekvizitlar amalda.",
        "en": "A staff member confirmed the bank details change for «{company}». The new details are now in effect.",
    },
    "bank_requisites_change_rejected": {
        "ru": "Запрос на смену банковских реквизитов компании «{company}» отклонён. Подробности — в кабинете.",
        "uz": "«{company}» kompaniyasi bank rekvizitlarini özgartiriş sörovi rad etildi. Tafsilotlar — kabinetda.",
        "en": "The request to change the bank details of «{company}» was rejected. See the details in your account.",
    },
}


def contact_security_notice(language: str | None, kind: str, company: str | None) -> str:
    clean = " ".join((company or "").split())
    return _pick(_SECURITY_NOTICE[kind], language).format(company=clean).replace(" «»", "")


_NEW_DEVICE_NOTICE: Final = {
    "company": {
        "ru": "Вход в кабинет «{company}» с нового устройства. Если это не ваш сотрудник, завершите вход: "
        "«Компания» → «Журнал безопасности».",
        "uz": "«{company}» kabinetiga yangi qurilmadan kirildi. Agar bu sizning xodimingiz bölmasa, kirişni tugating: "
        "«Kompaniya» → «Xavfsizlik jurnali».",
        "en": "Someone signed in to the «{company}» account from a new device. If this is not your colleague, end the sign-in: "
        "Company → Security log.",
    },
    "profile": {
        "ru": "Вход в кабинет «{company}» с нового устройства. Если это не ваш сотрудник, завершите вход: "
        "«Профиль» → «Безопасность».",
        "uz": "«{company}» kabinetiga yangi qurilmadan kirildi. Agar bu sizning xodimingiz bölmasa, kirişni tugating: "
        "«Profil» → «Xavfsizlik».",
        "en": "Someone signed in to the «{company}» account from a new device. If this is not your colleague, end the sign-in: "
        "Profile → Security.",
    },
    "company_sign_ins": {
        "ru": "Вход в кабинет «{company}» с нового устройства. Если это не ваш сотрудник, завершите вход: "
        "«Компания» → «Входы с новых устройств».",
        "uz": "«{company}» kabinetiga yangi qurilmadan kirildi. Agar bu sizning xodimingiz bölmasa, kirişni tugating: "
        "«Kompaniya» → «Yangi qurilmalardan kirişlar».",
        "en": "Someone signed in to the «{company}» account from a new device. If this is not your colleague, end the sign-in: "
        "Company → New device sign-ins.",
    },
    "profile_sign_ins": {
        "ru": "Вход в кабинет «{company}» с нового устройства. Если это не ваш сотрудник, завершите вход: "
        "«Профиль» → «Входы с новых устройств».",
        "uz": "«{company}» kabinetiga yangi qurilmadan kirildi. Agar bu sizning xodimingiz bölmasa, kirişni tugating: "
        "«Profil» → «Yangi qurilmalardan kirişlar».",
        "en": "Someone signed in to the «{company}» account from a new device. If this is not your colleague, end the sign-in: "
        "Profile → New device sign-ins.",
    },
}


def contact_new_device_notice(language: str | None, place: str, company: str | None) -> str:
    clean = " ".join((company or "").split())
    return _pick(_NEW_DEVICE_NOTICE[place], language).format(company=clean).replace(" «»", "")


def contact_link_bound(language: str | None, company: str | None) -> str:
    clean = " ".join((company or "").split())
    return _pick(_CONTACT_LINK_BOUND, language).format(company=clean).replace(" «»", "")


def contact_link_refused(language: str | None) -> str:
    return _pick(_CONTACT_LINK_REFUSED, language)


def contact_link_taken(language: str | None) -> str:
    return _pick(_CONTACT_LINK_TAKEN, language)


# ДК-4: код входа по личной ссылке документа и сама ссылка — в бот получателя. Новые строки узбекского — новым латинским
# алфавитом (Ö Ğ Ş Ç вместо Oʻ Gʻ Sh Ch).
_DOCUMENT_LINK_CODE: Final = {
    "ru": "Код для входа: {code}. Действует {minutes} мин. Никому его не сообщайте.",
    "uz": "Kiriş kodi: {code}. {minutes} daqiqa amal qiladi. Uni heç kimga aytmang.",
    "en": "Sign-in code: {code}. Valid for {minutes} min. Do not share it with anyone.",
}
_DOCUMENT_LINK_KINDS: Final = {
    "quote": {"ru": "Коммерческое предложение", "uz": "Tijorat taklifi", "en": "Quote"},
    "contract": {"ru": "Договор", "uz": "Şartnoma", "en": "Contract"},
    "invoice": {"ru": "Счёт", "uz": "Hisob", "en": "Invoice"},
    "act": {"ru": "Акт", "uz": "Dalolatnoma", "en": "Act"},
}
_DOCUMENT_LINK_TEXT: Final = {
    "ru": "Вам отправлен документ: {document}.",
    "uz": "Sizga hujjat yuborildi: {document}.",
    "en": "A document was sent to you: {document}.",
}
_DOCUMENT_LINK_BUTTON: Final = {
    "ru": "Открыть документ",
    "uz": "Hujjatni oçiş",
    "en": "Open document",
}


def document_link_code(language: str | None, code: str, minutes: int) -> str:
    """Только код и срок: ни вида, ни номера, ни продавца документа в сообщении нет."""
    return _pick(_DOCUMENT_LINK_CODE, language).format(code=code, minutes=minutes)


def document_link_message(
    language: str | None, kind: str, number: str | None, seller: str | None
) -> str:
    title = _DOCUMENT_LINK_KINDS[kind][lang(language)]
    document = " ".join(f"{title} {number or ''}".split())
    clean_seller = " ".join((seller or "").split())
    if clean_seller:
        document = f"{document}, {clean_seller}"
    return _pick(_DOCUMENT_LINK_TEXT, language).format(document=document)


def document_link_button(language: str | None) -> str:
    return _pick(_DOCUMENT_LINK_BUTTON, language)


# ── «Пришлите номер телефона» (КАН-4: менеджер просит номер, лид без телефона) ─────────────────

_PHONE_SUBJECT: Final = {
    "ru": "Как с вами связаться",
    "uz": "Siz bilan qanday bağlanamiz",
    "en": "How to reach you",
}
_PHONE_MAIL: Final = {
    "ru": "Чтобы менеджер мог при необходимости позвонить, ответьте на это письмо, указав номер телефона. Это необязательно.",
    "uz": "Menejer kerak bölsa qönğiroq qila olişi uçun bu xatga javoban telefon raqamingizni yozing. Bu majburiy emas.",
    "en": "So a manager can call you if needed, reply to this letter with your phone number. This is optional.",
}


def phone_request_mail(language: str | None, name: str, company: str, bot_link: str | None) -> Mail:
    """Письмо с просьбой о номере: без цитаты запроса; ссылка на бота — только если клиент выбрал Telegram."""
    code = lang(language)
    parts = [_greet(code, name), _pick(_PHONE_MAIL, code)]
    if bot_link:
        parts.append(f"{_pick(_CONFIRM_BOT, code)}\n{bot_link}")
    parts.append(f"— {company}" if company else "")
    return Mail(_pick(_PHONE_SUBJECT, code), "\n\n".join(p for p in parts if p) + "\n")
