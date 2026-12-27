"""Тексты уведомления сотруднику о действии администратора с его входом (SEC-CRM-5)."""

from typing import Final, Literal

NoticeKind = Literal[
    "temporary_password", "reset_link", "invite", "second_factor", "enabled", "deputy"
]

# (заголовок колокольчика и письма, предложение с `{admin}` и `{when}`)
_TEXTS: Final[dict[str, dict[NoticeKind, tuple[str, str]]]] = {
    "ru": {
        "temporary_password": (
            "Ваш пароль сброшен",
            "Ваш пароль сброшен администратором {admin} {when}.",
        ),
        "reset_link": (
            "Ваш пароль сброшен",
            "Администратор {admin} отправил вам ссылку для нового пароля {when}. "
            "Прежний пароль не действует.",
        ),
        "invite": (
            "Приглашение отправлено заново",
            "Администратор {admin} отправил вам приглашение {when}. Прежний пароль не действует.",
        ),
        "second_factor": (
            "Ваш второй фактор сброшен",
            "Администратор {admin} сбросил ваш второй фактор {when}.",
        ),
        "enabled": (
            "Доступ восстановлен",
            "Администратор {admin} восстановил вам доступ {when}.",
        ),
        "deputy": (
            "Вам назначен заместитель",
            "Администратор {admin} назначил вам заместителя {when}.",
        ),
    },
    "uz": {
        "temporary_password": (
            "Parolingiz tiklandi",
            "Administrator {admin} parolingizni tikladi: {when}.",
        ),
        "reset_link": (
            "Parolingiz tiklandi",
            "Administrator {admin} sizga yangi parol uchun havola yubordi: {when}. "
            "Avvalgi parol ishlamaydi.",
        ),
        "invite": (
            "Taklif qayta yuborildi",
            "Administrator {admin} sizga taklif yubordi: {when}. Avvalgi parol ishlamaydi.",
        ),
        "second_factor": (
            "Ikkinçi omil böşatildi",
            "Administrator {admin} ikkinçi omilingizni böşatdi: {when}.",
        ),
        "enabled": (
            "Kiriş tiklandi",
            "Administrator {admin} kirişingizni tikladi: {when}.",
        ),
        "deputy": (
            "Sizga örinbosar tayinlandi",
            "Administrator {admin} sizga örinbosar tayinladi: {when}.",
        ),
    },
    "en": {
        "temporary_password": (
            "Your password was reset",
            "Administrator {admin} reset your password on {when}.",
        ),
        "reset_link": (
            "Your password was reset",
            "Administrator {admin} sent you a link for a new password on {when}. "
            "The old password no longer works.",
        ),
        "invite": (
            "Your invitation was sent again",
            "Administrator {admin} sent you an invitation on {when}. "
            "The old password no longer works.",
        ),
        "second_factor": (
            "Your second factor was reset",
            "Administrator {admin} reset your second factor on {when}.",
        ),
        "enabled": (
            "Your access was restored",
            "Administrator {admin} restored your access on {when}.",
        ),
        "deputy": (
            "A deputy was appointed for you",
            "Administrator {admin} appointed a deputy for you on {when}.",
        ),
    },
}


# Приветствие и окончание письма: сам текст — то же предложение, что в колокольчике и Telegram.
_LETTER: Final[dict[str, tuple[str, str]]] = {
    "ru": ("Здравствуйте, {name}!", "Если вы этого не ожидали, свяжитесь с администратором."),
    "uz": (
        "Assalomu alaykum, {name}!",
        "Agar buni kutmagan bölsangiz, administrator bilan boğlaning.",
    ),
    "en": ("Hello, {name}!", "If you did not expect this, contact your administrator."),
}


def notice_letter(language: str, *, name: str, sentence: str) -> str:
    """Тело письма на языке сотрудника (нет языка — русский)."""
    hello, tail = _LETTER.get(language, _LETTER["ru"])
    return f"{hello.format(name=name)}\n\n{sentence}\n\n{tail}\n"


def notice_texts(language: str, kind: NoticeKind, *, admin: str, when: str) -> tuple[str, str]:
    """Заголовок и предложение на языке сотрудника (нет языка — русский)."""
    title, sentence = _TEXTS.get(language, _TEXTS["ru"])[kind]
    return title, sentence.format(admin=admin, when=when)
