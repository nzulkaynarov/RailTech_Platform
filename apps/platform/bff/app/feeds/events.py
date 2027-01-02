"""Лента «Сегодня»: что из журнала ERP показывать и каким текстом.

Журнал ERP (`ActivityLog`) пишет и служебные записи: каждый вход сотрудника через SSO кладёт
`sso.exchange`, отзыв сессий — `sso.revoke`. Для ленты компании это шум, поэтому такие события
отсеиваются (`is_service_event`). Для остальных текст берётся так: код события из таблицы ниже ->
человекочитаемая строка в словаре SPEC-v3 §2; кода в таблице нет, но ERP прислал готовую
человеческую строку (`action`: «Сделка создана») — она; ничего понятного нет — нейтральное
«Действие в ERP». Сырой код и английский глагол события («Справочник deleted: ZZ») в ленте не
показываются никогда.

Язык строк — язык запроса (`feeds/lang.py`): русские тут, uz и en — `events_i18n.py`. Готовая
строка ERP (`action`) приходит как есть.
"""

import re

from app.feeds.events_i18n import ADMIN, EVENT_TEXTS_EN, EVENT_TEXTS_UZ, NEUTRAL
from app.feeds.lang import lang_var, tr

NEUTRAL_TEXT = NEUTRAL[0]
ADMIN_TEXT = ADMIN[0]

# Служебные события входа, выхода, SSO и токенов: ни по коду, ни по `action` в ленту не идут.
_SERVICE_PREFIXES = ("sso.", "auth.", "login", "logout", "token.", "session.", "jwt.")
# Машинный код, а не фраза: латиница, цифры, точка, подчёркивание, двоеточие, дефис — без пробелов.
_CODE_LIKE = re.compile(r"^[A-Za-z0-9_.:\-]+$")
# Служебная пометка в начале строки журнала: `[MANUAL_MODE]`, `[FORCE_ADMIN]`.
_MARKER = re.compile(r"^(?:\s*\[[A-Z_]+\])+\s*")

# Таблица `event_code` -> строка ленты. Коды — те, что пишет ERP (`event_code=` в apps/erp/backend).
EVENT_TEXTS: dict[str, str] = {
    "deal.created": "Заявка создана",
    "deal.deleted": "Заявка удалена",
    "deal.stage_changed": "Этап заявки изменён",
    "deal.stage_changed_force": "Этап заявки изменён администратором",
    "deal.claimed": "Заявка взята в работу",
    "deal.released": "Заявка возвращена в общую очередь",
    "deal.assigned": "Заявка назначена исполнителю",
    "deal.purchase_actual_set": "Факт закупки внесён",
    "deal.purchase_actual_removed": "Факт закупки удалён",
    "rfq.new": "Новая заявка от клиента",
    "deal.client_request": "Новая заявка по вашему клиенту",
    "quote.sent": "КП отправлено клиенту",
    "quote.sent_below_floor": "КП отправлено ниже допустимой цены",
    "quote.received": "Получено КП",
    "quote.viewed": "КП просмотрено",
    "quote.viewed_by_client": "Клиент открыл КП",
    "quote.accepted": "КП принято",
    "quote.accepted_by_client": "Клиент одобрил КП",
    "quote.rejected": "КП отклонено",
    "quote.rejected_by_client": "Клиент вернул КП на доработку",
    "quote.expired": "Срок действия КП истёк",
    "quote.duplicated": "КП скопировано",
    "quote.link_revoked": "Ссылка на КП отозвана",
    "quote.link_closed": "Ссылка на КП отозвана: много неверных кодов",
    "quote.link_code_sent": "Клиенту отправлен код по ссылке на КП",
    "quote.link_code_used": "Клиент подтвердил код по ссылке на КП",
    "quote.item_rematched": "В строке КП заменён товар",
    "quote.fx_fixed": "Курс в КП зафиксирован",
    "quote.fx_overridden": "Курс в КП задан вручную",
    "quote.fx_override_cleared": "Курс в КП сброшен",
    "quote.submitted_for_review": "КП отправлено на согласование",
    "quote.approval_your_turn": "КП ждёт согласования",
    "quote.approval_step_approved": "Шаг согласования КП пройден",
    "quote.approval_step_rejected": "Шаг согласования КП отклонён",
    "quote.approval_returned": "КП возвращено на доработку",
    "quote.approval_complete": "Согласование КП завершено",
    "quote.approval_complete_informed": "Согласование КП завершено",
    "quote.approval_auto": "КП согласовано без согласующих",
    "quote.approval_recalled": "Согласование КП отозвано",
    "quote.approved_force": "КП одобрено администратором",
    "contract.created": "Договор создан",
    "contract.signature_required": "Договор ждёт подписи",
    "contract.signed_client": "Клиент согласовал договор",
    "contract.client_agreed": "Клиент согласовал договор",
    "contract.signed_manager": "Договор подписан со стороны компании",
    "contract.signed": "Договор подписан обеими сторонами",
    "contract.cancelled": "Договор отменён",
    "contract.cancelled_force": "Договор отменён администратором",
    "contract.link_revoked": "Ссылка на договор отозвана",
    "contract.link_closed": "Ссылка на договор отозвана: много неверных кодов",
    "contract.wording_changed": "Формулировка договора изменена",
    "contract.auto_close_failed": "Заявка не закрыта после подписания",
    "contract.term_renewed": "Договор продлён по сроку",
    "contract.term_notice_skipped": "Клиенту о продлении договора не сообщалось",
    "invoice.draft_created": "Счёт создан черновиком",
    "invoice.created": "Счёт создан",
    "invoice.created_manual": "Счёт создан вручную",
    "invoice.issued": "Счёт выставлен",
    "invoice.cancelled": "Счёт отменён",
    "invoice.link_revoked": "Ссылка на счёт отозвана",
    "invoice.link_closed": "Ссылка на счёт отозвана: много неверных кодов",
    "payment.recorded": "Оплата зафиксирована",
    "act.issued": "Акт выставлен",
    "act.signed": "Акт принят заказчиком",
    "act.rejected": "Акт отклонён клиентом",
    "act.reissued": "Акт выставлен заново",
    "act.reminded": "Напоминание по акту",
    "act.cancelled": "Акт аннулирован",
    "act.link_revoked": "Ссылка на акт отозвана",
    "act.link_closed": "Ссылка на акт отозвана: много неверных кодов",
    "price_request.link_closed": "Ссылка на запрос цены отозвана: много неверных кодов",
    "supplier_order.link_closed": "Ссылка на заказ поставщику отозвана: много неверных кодов",
    "document.received": "Получен документ",
    "document.downloaded_by_client": "Клиент скачал документ",
    "catalog.partner_document_deleted": "Партнёр удалил документ товара",
    "catalog.document_mailed": "Документ товара отправлен клиенту письмом КП",
    "document.link_issued": "Выдана ссылка на документ",
    "document.link_downloaded": "Документ скачан по ссылке",
    "delivery.line_accepted": "Строка поставки принята клиентом",
    "delivery.line_disputed": "Клиент оспорил строку поставки",
    "delivery.line_event_failed": "Событие поставки не передано",
    "fulfillment.status_changed": "Статус исполнения изменён",
    "fulfillment.accepted_by_client": "Исполнение принято клиентом",
    "fulfillment.accept_failed": "Исполнение не переведено в «принято»",
    "fulfillment.overdue": "Просрочка по исполнению",
    "catalog.category_requested": "Запрошена новая категория",
    "catalog.category_request_reviewed": "Запрос на категорию рассмотрен",
    "catalog.category_request_approved": "Категория заведена",
    "catalog.category_request_rejected": "Запрос на категорию отклонён",
    "product.hs_code_changed": "Код ТН ВЭД изменён",
    "company.linked_by_inn": "Компания связана с клиентом по ИНН",
    "integration.paired_bootstrap": "Системы связаны",
    "integration.paired_code": "Системы связаны по коду",
    "integration.pairing_code_issued": "Выдан код сопряжения",
    "portal.legal.accepted": "Клиент принял условия или политику кабинета",
    "admin.portal_legal.published": "Опубликована новая редакция документа кабинета",
    "admin.company.own_created": "Создана своя компания",
    "admin.company.archived": "Компания отправлена в архив",
    "admin.company.unarchived": "Компания возвращена в оборот",
    "admin.user.created": "Сотрудник заведён",
    "admin.user.deactivated": "Сотрудник отключён",
    "admin.user.role_changed": "Роли сотрудника изменены",
    "admin.user.activated": "Сотрудник включён",
    "admin.email_template.created": "Шаблон письма добавлен",
    "admin.email_template.updated": "Шаблон письма изменён",
    "admin.email_template.deleted": "Шаблон письма удалён",
    "admin.lookup.created": "Справочник дополнен",
    "admin.lookup.updated": "Справочник изменён",
    "admin.lookup.deleted": "Строка справочника удалена",
    "admin.exchange_rate.manual": "Курс валюты введён вручную",
    "admin.exchange_rate.auto_skipped": "Курс ЦБ не применён: действует ручной",
}
# Сырая фраза журнала ERP «Справочник deleted: ZZ»: английский глагол не показываем (W15-H8).
_RAW_VERB = re.compile(r"\b(?:created|updated|deleted)\b")


def _is_service(value: str) -> bool:
    return value.strip().lower().startswith(_SERVICE_PREFIXES)


def is_service_event(event_code: str, action: str) -> bool:
    """Вход, выход, SSO и токены: служебные записи, в ленте компании их нет."""
    return _is_service(event_code) or _is_service(_MARKER.sub("", action))


def event_text(event_code: str, action: str) -> str:
    """Строка ленты: таблица по коду -> готовая человеческая строка ERP -> нейтральная фраза."""
    code = event_code.strip()
    known = EVENT_TEXTS.get(code)
    if known:
        # текст кода — на языке запроса; нет перевода — русский, а не пусто
        table = {"uz": EVENT_TEXTS_UZ, "en": EVENT_TEXTS_EN}.get(lang_var.get(), {})
        return table.get(code, known)
    human = _MARKER.sub("", action).strip()
    if human and not _CODE_LIKE.fullmatch(human) and not _RAW_VERB.search(human):
        return human
    return tr(*ADMIN) if code.startswith("admin.") else tr(*NEUTRAL)
