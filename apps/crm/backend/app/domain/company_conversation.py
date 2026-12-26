"""Беседа известного контакта компании (КОНТР-1а): сообщение человека, который уже контакт
контрагента, — не новый лид, а переписка компании.

Лид остаётся записью беседы (история на месте), но помечается ключом `known_contact` в
`qualification` и ведётся ответственным за компанию. Бот отвечает как прежде (`owner_mode`
не меняется), поэтому «непрочитанное» и личное уведомление для такого лида считаются иначе,
чем для лида, которого ведёт человек.
"""

from collections.abc import Mapping
from typing import Any, Final

from app.domain.lead_repeat import DUPLICATES_KEY

MARK_KEY: Final = "known_contact"
# SEC-CRM-4: набранные данные совпали с контактом компании — подсказка, не привязка.
CLAIM_KEY: Final = "claimed_company"


def claimed_company(client_id: int | None, qualification: Mapping[str, Any] | None) -> str | None:
    """Название компании, контактом которой человек себя называет и что ещё не подтверждено."""
    claim = (qualification or {}).get(CLAIM_KEY)
    if client_id is not None or not isinstance(claim, Mapping):
        return None
    return str(claim.get("name") or "") or None


def company_matched(client_id: int | None, qualification: Mapping[str, Any] | None) -> bool:
    """Лид хоть как-то связан с компанией: привязан, называет себя её контактом, совпал с ним."""
    facts = qualification or {}
    return client_id is not None or CLAIM_KEY in facts or DUPLICATES_KEY in facts


def is_company_conversation(
    owner_mode: str,
    assigned_user_id: int | None,
    client_id: int | None,
    qualification: Mapping[str, Any] | None,
) -> bool:
    """Лид — беседа известного контакта, которую ведёт ответственный за компанию при работающем
    боте."""
    return (
        owner_mode == "bot"
        and assigned_user_id is not None
        and client_id is not None
        and MARK_KEY in (qualification or {})
    )
