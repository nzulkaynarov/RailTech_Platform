"""Автоматические просьбы о номере за лид (CHAN-3, LIST 94). Чистые функции.

Бот просит номер сам не больше `limit` раз за лид, только в разговоре с клиентом (при передаче
менеджеру). Действия сотрудника просьбу не шлют (OUT-TIMER-1): у него кнопка «Запросить номер»,
лимитом не ограниченная.
Лимит — настройка `bot.phone_auto_requests`, счётчик — в `leads.qualification`.
"""

from collections.abc import Mapping
from typing import Any, Final

COUNTER_KEY: Final = "phone_auto_asks"


def asks_done(qualification: Mapping[str, Any] | None) -> int:
    raw = (qualification or {}).get(COUNTER_KEY, 0)
    return raw if isinstance(raw, int) and raw > 0 else 0


def asks_left(qualification: Mapping[str, Any] | None, limit: int) -> bool:
    """True — автоматическую просьбу ещё можно отправить."""
    return asks_done(qualification) < limit


def counted(qualification: Mapping[str, Any] | None) -> dict[str, Any]:
    """Новый `qualification` со счётчиком, увеличенным на одну просьбу."""
    stored = dict(qualification or {})
    stored[COUNTER_KEY] = asks_done(qualification) + 1
    return stored


#: Метка в `leads.qualification`: человек вошёл в бота по подписанной ссылке заявки.
LINK_ENTRY_KEY: Final = "bot_link_entry_at"


def asks_only_at_handoff(reply_to: str | None, qualification: Mapping[str, Any] | None) -> bool:
    """Лид выбрал ответ в Telegram или пришёл по ссылке заявки: номер просим при передаче, не при
    входе, и отказ от номера передачу не задерживает."""
    return reply_to == "telegram" or bool((qualification or {}).get(LINK_ENTRY_KEY))
