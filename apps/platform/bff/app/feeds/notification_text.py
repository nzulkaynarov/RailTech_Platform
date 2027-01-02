"""Заголовки уведомлений ERP на языке сотрудника (колокольчик Платформы).

ERP хранит `event_code` и `event_params` и пишет русский `title` — запасной вариант. Здесь — каталог
заголовков для событий, которые сотрудник решает или читает чаще всего (согласование КП, визы,
решение директора, смена реквизитов, карточки партнёра, договор). Русский — собственный `title` ERP:
он точнее шаблона. Нет события в каталоге или нет нужного параметра — остаётся `title` ERP.
Узбекский — только новая латиница (Ö Ğ Ş Ç, ʼ).
"""

import re
from typing import Any

_PLACEHOLDER = re.compile(r"\{(\w+)\}")

CATALOG: dict[str, dict[str, str]] = {
    "deal.client_request": {
        "en": "New request for your client",
        "uz": "Mijozingiz böyiça yangi ariza",
    },
    "calc.request_handed_over": {
        "en": "A request was handed over to you",
        "uz": "Sizga ariza topşirildi",
    },
    "deal.calc_executor_missing": {
        "en": "The costing needs someone to do it",
        "uz": "Hisob-kitobga ijroçi kerak",
    },
    "calc.waiting_reminded": {
        "en": "Reminder: the costing is waiting for you",
        "uz": "Eslatma: hisob-kitob sizni kutmoqda",
    },
    "quote.approval_your_turn": {
        "en": "Quote approval needed",
        "uz": "Tijorat taklifini kelişiş kerak",
    },
    "quote.approval_returned": {
        "en": "Quote returned for rework",
        "uz": "Tijorat taklifi qayta işlaşga qaytarildi",
    },
    "quote.director_approved": {
        "en": "Quote approved",
        "uz": "Tijorat taklifi maʼqullandi",
    },
    "quote.director_rejected": {
        "en": "Quote rejected",
        "uz": "Tijorat taklifi rad etildi",
    },
    "quote.visas_complete": {
        "en": "Approvals collected",
        "uz": "Vizalar yiğildi",
    },
    "quote.visas_complete_informed": {
        "en": "Quote — for information",
        "uz": "Tijorat taklifi — maʼlumot uçun",
    },
    "portal.bank_change_requested": {
        "en": "Bank details change request: {company}",
        "uz": "Bank rekvizitlarini özgartiriş sörovi: {company}",
    },
    "contract.deviation_requested": {
        "en": "Contract template deviation request",
        "uz": "Şartnoma şablonidan çetga çiqiş sörovi",
    },
    "contract.extra_terms_requested": {
        "en": "Additional contract conditions requested",
        "uz": "Şartnomaga qöşimça şartlar söraldi",
    },
    "partner.crm_conflict": {
        "en": "Partner “{company}”: the client already belongs to another company",
        "uz": "Hamkor «{company}»: mijoz boşqa kompaniyaga biriktirilgan",
    },
    "partner.crm_unverified": {
        "en": "Partner “{company}”: client handover is held until checked",
        "uz": "Hamkor «{company}»: mijozni topşiriş tekşiruvgaça töxtatilgan",
    },
    "contract.email_failed": {
        "en": "Email with contract {number} was not delivered",
        "uz": "{number} şartnomasi bilan xat yetkazilmadi",
    },
    "invoice.email_failed": {
        "en": "Email with invoice {number} was not delivered",
        "uz": "{number} hisobi bilan xat yetkazilmadi",
    },
    "act.email_failed": {
        "en": "Email with act {number} was not delivered",
        "uz": "{number} dalolatnomasi bilan xat yetkazilmadi",
    },
    "delivery.email_failed": {
        "en": "The delivery message for project {number} was not delivered",
        "uz": "{number} loyihasi böyiça yetkazib beriş xabari yetkazilmadi",
    },
    "contract.link_failed": {
        "en": "The link to contract {number} was not delivered",
        "uz": "{number} şartnomasiga havola yetkazilmadi",
    },
    "invoice.link_failed": {
        "en": "The link to invoice {number} was not delivered",
        "uz": "{number} hisobiga havola yetkazilmadi",
    },
    "act.link_failed": {
        "en": "The link to act {number} was not delivered",
        "uz": "{number} dalolatnomasiga havola yetkazilmadi",
    },
    "quote.link_closed": {
        "en": "The link to quote {number} was revoked: too many wrong codes",
        "uz": "{number} tijorat taklifiga havola bekor qilindi: notöğri kodlar köp",
    },
    "contract.link_closed": {
        "en": "The link to contract {number} was revoked: too many wrong codes",
        "uz": "{number} şartnomasiga havola bekor qilindi: notöğri kodlar köp",
    },
    "invoice.link_closed": {
        "en": "The link to invoice {number} was revoked: too many wrong codes",
        "uz": "{number} hisobiga havola bekor qilindi: notöğri kodlar köp",
    },
    "act.link_closed": {
        "en": "The link to act {number} was revoked: too many wrong codes",
        "uz": "{number} dalolatnomasiga havola bekor qilindi: notöğri kodlar köp",
    },
    "price_request.link_closed": {
        "en": "The link to price request {number} was revoked: too many wrong codes",
        "uz": "{number} narx söroviga havola bekor qilindi: notöğri kodlar köp",
    },
    "supplier_order.link_closed": {
        "en": "The link to order {number} was revoked: too many wrong codes",
        "uz": "{number} buyurtmasiga havola bekor qilindi: notöğri kodlar köp",
    },
    "invitation.email_failed": {
        "en": "Account invitation was not sent: {number}",
        "uz": "Kabinetga taklif yuborilmadi: {number}",
    },
    "partner_card.email_failed": {
        "en": "The letter to the partner about “{number}” was not delivered",
        "uz": "“{number}” kartoçkasi haqidagi xat hamkorga yetib bormadi",
    },
    "supplier_order.email_failed": {
        "en": "Email with order {number} was not delivered",
        "uz": "{number} buyurtmasi bilan xat yetkazilmadi",
    },
    "contract.renewed_client_told": {
        "en": "Contract {number} renewed, the client was notified",
        "uz": "{number} şartnomasi uzaytirildi, mijozga xabar yuborildi",
    },
    "contract.renewed_client_not_told": {
        "en": "Contract {number} renewed, the client was not told",
        "uz": "{number} şartnomasi uzaytirildi, mijozga xabar berilmadi",
    },
    "contract.signed_client": {
        "ru": "Клиент согласовал договор {number}",
        "en": "The client agreed to contract {number}",
        "uz": "Mijoz {number} şartnomasini kelişdi",
    },
}


def localized_title(event_code: str, params: Any, language: str) -> str | None:
    """Заголовок на `language` или `None` — тогда берётся `title` ERP (русский)."""
    template = CATALOG.get(event_code, {}).get(language)
    if template is None:
        return None
    values = params if isinstance(params, dict) else {}
    names = _PLACEHOLDER.findall(template)
    if any(not isinstance(values.get(n), str | int) or values.get(n) == "" for n in names):
        return None
    return template.format(**{n: values[n] for n in names})
