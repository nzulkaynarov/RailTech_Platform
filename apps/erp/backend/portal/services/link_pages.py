"""The page a person sees when a link from a letter cannot be opened (WAY-OUT): one for the public quote, document and
CRM file links. A browser gets a readable page in its language (`Accept-Language`: ru, uz, en; else ru), any other client
the JSON code."""

from django.shortcuts import render
from django.utils.translation.trans_real import parse_accept_lang_header
from rest_framework import status
from rest_framework.response import Response

_DOC_SENDER = {
    "ru": "Запросите у отправителя обновлённую ссылку.",
    "uz": "Yuboruvçidan yangi havola söräng.",
    "en": "Ask the sender for a new link.",
}

#: code -> language -> (title, message)
_COPY = {
    "QUOTE_LINK_REVOKED": {
        "ru": (
            "Ссылка отозвана",
            "Эта ссылка на коммерческое предложение больше недействительна. Запросите у поставщика актуальную ссылку.",
        ),
        "uz": (
            "Havola bekor qilingan",
            "Bu tijorat taklifi havolasi endi amal qilmaydi. Yetkazib beruvçidan yangi havola söräng.",
        ),
        "en": (
            "The link has been revoked",
            "This quote link is no longer valid. Ask the supplier for the current link.",
        ),
    },
    "QUOTE_LINK_EXPIRED": {
        "ru": (
            "Срок ссылки истёк",
            "Срок действия этого коммерческого предложения истёк. Запросите у поставщика обновлённое предложение.",
        ),
        "uz": (
            "Havola muddati tugagan",
            "Bu tijorat taklifining amal qiliş muddati tugagan. Yetkazib beruvçidan yangilangan taklif söräng.",
        ),
        "en": (
            "The link has expired",
            "This quote is no longer valid. Ask the supplier for an updated quote.",
        ),
    },
    "DOCUMENT_LINK_REVOKED": {
        "ru": (
            "Ссылка отозвана",
            "Эта ссылка на документ больше недействительна. Запросите у отправителя актуальную ссылку.",
        ),
        "uz": (
            "Havola bekor qilingan",
            f"Bu hujjat havolasi endi amal qilmaydi. {_DOC_SENDER['uz']}",
        ),
        "en": (
            "The link has been revoked",
            f"This document link is no longer valid. {_DOC_SENDER['en']}",
        ),
    },
    "DOCUMENT_LINK_EXPIRED": {
        "ru": (
            "Срок ссылки истёк",
            f"Срок действия ссылки на этот документ истёк. {_DOC_SENDER['ru']}",
        ),
        "uz": (
            "Havola muddati tugagan",
            f"Bu hujjat havolasining muddati tugagan. {_DOC_SENDER['uz']}",
        ),
        "en": (
            "The link has expired",
            f"The link to this document has expired. {_DOC_SENDER['en']}",
        ),
    },
    "NOT_FOUND": {
        "ru": (
            "Ссылка не найдена",
            "Документ или предложение по этой ссылке не найдены. Проверьте ссылку или запросите новую у отправителя.",
        ),
        "uz": (
            "Havola topilmadi",
            "Bu havola böyiça hujjat yoki taklif topilmadi. Havolani tekşiring yoki yuboruvçidan yangisini söräng.",
        ),
        "en": (
            "Link not found",
            "No document or quote was found at this link. Check the link or ask the sender for a new one.",
        ),
    },
    "DOCUMENT_PENDING": {
        "ru": ("Файл готовится", "Страница обновится сама через несколько секунд."),
        "uz": (
            "Fayl tayyorlanmoqda",
            "Sahifa bir neça soniyadan keyin özi yangilanadi.",
        ),
        "en": (
            "The file is being prepared",
            "This page reloads by itself in a few seconds.",
        ),
    },
}

_ALERT = {"ru": "Внимание", "uz": "Diqqat", "en": "Attention"}


def wants_page(request) -> bool:
    return "text/html" in request.META.get("HTTP_ACCEPT", "")


def page_language(request) -> str:
    for code, _quality in parse_accept_lang_header(request.META.get("HTTP_ACCEPT_LANGUAGE", "").lower()):
        short = code.split("-")[0]
        if short in _ALERT:
            return short
    return "ru"


def link_response(
    request,
    code: str,
    http_status: int = status.HTTP_404_NOT_FOUND,
    *,
    refresh: int | None = None,
):
    """`code` as a page for a browser, as `{"detail": code}` for any other client."""
    if not wants_page(request):
        return Response({"detail": code}, status=http_status)
    language = page_language(request)
    title, message = _COPY.get(code, _COPY["NOT_FOUND"])[language]
    context = {
        "title": title,
        "message": message,
        "lang": language,
        "alert": _ALERT[language],
        "refresh": refresh,
    }
    return render(request, "public/quote_unavailable.html", context, status=http_status)
