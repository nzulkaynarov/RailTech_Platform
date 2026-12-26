"""Единственное место, где создаётся сделка-заявка со сутью: Кабинет, мастер Платформы, передача лида и MCP.

Клиент в Кабинете видит название сделки и полный текст (`PortalRequestSummary`): без них заявка, заведённая сотрудником или
ботом, выглядела «Заявка: <компания>» без сути (ПРАВДА-2). Любой путь, создающий заявку, обязан идти через `create_request_deal`.
"""

from __future__ import annotations

from typing import Any

from portal.models import PortalRequestSummary

from crm.models import Deal


def short_title(summary: str) -> str:
    """Название сделки из сути запроса: одна строка, не длиннее поля `Deal.title`."""
    title = " ".join(summary.split())
    max_length = Deal._meta.get_field("title").max_length
    return title if len(title) <= max_length else title[: max_length - 1].rstrip() + "…"


def create_request_deal(
    *, company, summary: str, actor_id: int | None = None, by_assistant: bool = False, **fields: Any
) -> Deal:
    """Сохраняет сделку-заявку: название — суть одной строкой, полный текст — `PortalRequestSummary`.

    `actor_id` — сотрудник, внёсший заявку (клиент и бот — `None`): о своём действии ему не сообщают.
    `by_assistant` — заявку завёл помощник (бот): так и сказано менеджеру клиента (RESP-3)."""
    deal = Deal(company=company, title=short_title(summary) or f"Заявка: {company.name}", **fields)
    deal.save()
    from portal.desk.company_roles import ensure_client_role  # локально: portal.desk тянет integration

    ensure_client_role(company)  # заявка делает компанию клиентом через одну функцию ролей (КЛИЕНТ-1)
    PortalRequestSummary.objects.create(deal=deal, text=summary)
    from notifications.signals import notify_new_request

    # сигнал сотрудникам — там же, где заявка рождается (STAFF-SIGNAL-2)
    notify_new_request(deal, actor_id=actor_id, by_assistant=by_assistant)
    return deal
