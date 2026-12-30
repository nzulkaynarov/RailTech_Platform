"""Реестр сообщений, которые CRM шлёт контрагенту сама (OUT-A2, программа OUTBOX;
DECISIONS 2026-12-16).

Правило владельца: контрагенту ничего не приходит «сюрпризом». Сообщения по событиям ERP (бот пишет
по шине), приглашения, ссылки и коды ERP описаны в реестре ERP
(`portal/services/auto_messages.py`); здесь — то, что рождается в CRM. Каждая отправка наружу в коде
CRM обязана стоять в `SENDS` — это проверяет `tests/unit/test_auto_messages.py`: сначала строка
здесь, потом код.
"""

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class AutoMessage:
    code: str
    #: Что запускает сообщение (словами для сотрудника).
    trigger: str
    channel: str
    #: Где сотрудник узнаёт о сообщении до нажатия; если кнопки нет — почему.
    warned: str
    #: Где сотрудник видит ушедшее.
    journal: str


REGISTRY: Final[dict[str, AutoMessage]] = {
    m.code: m
    for m in (
        AutoMessage(
            "client_access_granted",
            "Лид оформлен клиентом (`make_customer`)",
            "telegram",
            "Кнопки на Платформе нет: действие доступно только по API CRM",
            "переписка лида (сообщение бота)",
        ),
        AutoMessage(
            "service_request_closed",
            "Запрос клиента закрыт с итогом (`service-requests/{id}/actions/close`)",
            "telegram",
            "Кнопки на Платформе нет: действие доступно только по API CRM",
            "переписка лида (сообщение бота)",
        ),
        AutoMessage(
            "telegram_group_notice",
            "«Подключить» группу клиента; не ушло сразу — повтор на первом сообщении группы",
            "telegram",
            "Строка «В группу уйдёт» под формой «Подключить»",
            "переписка клиента (сообщение бота в группе)",
        ),
        AutoMessage(
            "web_confirmation",
            "Клиент отправил запрос формой на сайте или в Кабинете",
            "telegram, email",
            "Действия сотрудника нет: ответ на запрос самого клиента",
            "карточка лида: подтверждение клиенту и его итог",
        ),
        AutoMessage(
            "phone_request",
            "«Запросить номер»",
            "telegram, email",
            "Текст сообщения виден под кнопкой «Запросить номер»",
            "переписка лида",
        ),
        AutoMessage(
            "escalation_notice",
            "Бот передал разговор сотруднику",
            "telegram",
            "Действия сотрудника нет: ответ бота на сообщение клиента",
            "переписка лида",
        ),
        AutoMessage(
            "waiting_for_manager",
            "Клиент долго ждёт ответа сотрудника",
            "telegram",
            "Действия сотрудника нет: сообщение по времени ожидания",
            "переписка лида",
        ),
    )
}

#: Отправка наружу в коде CRM: (файл от `app/`, вызов) → коды реестра (через запятую) либо причина,
#: почему это не строка реестра: `erp:` — сообщение описано в реестре ERP; `reply:` — ответ самому
#: получателю или письмо, набранное человеком; `staff:` — сотруднику; `transport:` — общая отправка,
#: её вызовы перечислены отдельно.
SENDS: Final[dict[tuple[str, str], str]] = {
    ("services/clients.py", "messenger.send"): "client_access_granted,service_request_closed",
    ("services/telegram_groups.py", "bot.send_message"): "telegram_group_notice",
    ("services/client_notices.py", "bot.send_message"): "web_confirmation",
    ("services/client_notices.py", "mail.send_rendered"): "web_confirmation",
    ("services/phone_request.py", "bot.send_message"): "phone_request",
    ("services/phone_request.py", "mail.send_rendered"): "phone_request",
    ("services/qualifier.py", "messenger.send"): "escalation_notice",
    ("bus/notices.py", "bot.send_message"): "erp: события ERP для клиента (bot_event)",
    ("bus/notices.py", "notice_mail.send"): "erp: письма ERP через почту CRM",
    ("bus/notice_mail.py", "mail.send_rendered"): "transport: вызовы из bus/notices.py",
    ("services/document_link_telegram.py", "bot.send_message"): "erp: ссылка на документ",
    ("services/erp_acceptance_code.py", "bot.send_message"): "erp: код по запросу клиента",
    ("services/erp_invite_delivery.py", "bot.send_message"): "erp: приглашение в Кабинет",
    ("services/contact_security_notice.py", "bot.send_message"): "erp: событие безопасности",
    ("services/contact_telegram_test.py", "bot.send_message"): "reply: проверка связи по кнопке",
    ("services/leads.py", "messenger.send"): "reply: ответ сотрудника",
    ("services/leads.py", "messenger.send_once"): "reply: ответ сотрудника",
    ("services/lead_email_reply.py", "mail.send_rendered"): "reply: письмо сотрудника",
    ("services/inbound_mail.py", "mail.send_rendered"): "reply: ответ на входящее письмо",
    ("services/lead_messenger.py", "sender.send_message"): "transport: messenger.send, send_once",
    ("services/smtp_connector.py", "mail.send"): "staff: проверочное письмо настроек почты",
    ("services/mail.py", "mail_outgoing.send"): "transport: очередь писем",
    ("services/mail.py", "self.send_rendered"): "transport: вызовы почты перечислены отдельно",
    ("container.py", "bot.send_message"): "transport: messenger.send",
    ("integrations/smtp.py", "client.send_message"): "transport: SMTP",
    ("services/integrations.py", "bot.send_message"): "staff: проверка канала команды",
    ("services/user_invites.py", "mail.send"): "staff: приглашение сотрудника",
    ("services/password_reset.py", "mail.send"): "staff: сброс пароля",
    ("services/password_reset.py", "bot.send_message"): "staff: сброс пароля",
    ("services/staff_link_notice.py", "mail.send"): "staff: привязка Telegram",
    ("services/staff_access_notice.py", "mail.send_rendered"): "staff: доступ сотрудника",
    ("services/staff_notifier.py", "bot.send_message"): "staff: уведомления",
    ("services/monitoring.py", "bot.send_message"): "staff: мониторинг",
    ("services/notifications.py", "bot.send_message"): "staff: уведомления команде",
    ("services/web_lead_fallback.py", "mail.send_rendered"): "staff: сигнал о запросе",
    ("services/external_services/alerts.py", "bot.send_message"): "staff: тревоги",
    ("services/external_services/alerts.py", "mail.send"): "staff: тревоги",
    ("cli/test_alert.py", "bot.send_message"): "staff: проверка тревог",
    ("bot/status.py", "bot.send_message"): "reply: ответ бота",
    ("bot/chat_member.py", "bot.send_message"): "reply: код группы и права",
    ("bot/staff_guard.py", "bot.send_message"): "reply: ответ бота",
    ("bot/phone_gate.py", "bot.send_message"): "reply: ответ бота",
    ("bot/handlers.py", "bot.send_message"): "reply: ответ бота",
    ("bot/handlers.py", "bot.send_document"): "reply: файл по просьбе клиента",
    ("bot/client_handlers.py", "bot.send_message"): "reply: ответ бота",
    ("bot/errors.py", "bot.send_message"): "reply: ответ бота",
}
