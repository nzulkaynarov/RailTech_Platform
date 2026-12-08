"""Контрагенты (КОНТР-1): виды одной таблицы с пагинацией и счётчики видов, схемы ответов BFF."""

from typing import Literal

from pydantic import BaseModel

from app.schemas_crm_leads import ClientRow

CounterpartyView = Literal["all", "clients", "partners", "do_not_work", "test"]
CounterpartyRelation = Literal["client", "partner", "both", "none"]


class PriceTerms(BaseModel):
    """Сроки цен партнёра: что снабжению нужно видеть в списке."""

    expired_count: int
    expiring_count: int


class CounterpartyRow(ClientRow):
    """Строка таблицы: клиент CRM, партнёр каталога (отрицательный `id`) или компания без роли."""

    relation: CounterpartyRelation
    price_terms: PriceTerms | None = None


class CounterpartyPage(BaseModel):
    items: list[CounterpartyRow]
    total: int
    page: int
    page_size: int
    view: CounterpartyView


class CounterpartyCounts(BaseModel):
    """Сколько в каждом виде; `None` — вид сотруднику не показывается (нет раздела)."""

    all: int | None
    clients: int | None
    partners: int | None
    do_not_work: int | None
    test: int | None
    # «Ждут решения»: заявки партнёров и смена реквизитов вместе; `None` — обе очереди закрыты
    waiting: int | None
