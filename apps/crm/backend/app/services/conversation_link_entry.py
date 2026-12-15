"""Вход в бота по подписанной ссылке заявки (CHAN-3, LIST 94): без приветствия и вопросов.

Обычный `/start` здоровается, предлагает язык и согласие. Человек, пришедший по ссылке заявки,
оставил язык и согласие в форме и ждёт ответа по заявке, поэтому чат заводится молча, ссылка
применяется (`StartLinkService`), и бот отвечает по заявке. Согласие спрашиваем, только если формы
его не дали (например, сменилась версия текста согласия).
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.consent import consent_required
from app.models.leads import Conversation, Lead
from app.services.conversation_support import consent_prompt, current_lead
from app.services.conversation_types import Incoming, Outgoing
from app.services.settings import SettingsService


class LinkEntryMixin:
    """Часть `ConversationService`."""

    _sessions: async_sessionmaker[AsyncSession]
    _settings: SettingsService

    async def _ensure_lead(
        self, session: AsyncSession, inc: Incoming
    ) -> tuple[Lead, Conversation, bool]:
        raise NotImplementedError  # реализует ConversationService

    async def open_chat(self, inc: Incoming) -> None:
        """Завести чат и лид, ничего не отвечая (ссылку заявки применяют сразу после)."""
        async with self._sessions() as session, session.begin():
            await self._ensure_lead(session, inc)

    async def consent_if_required(self, tg_user_id: int) -> list[Outgoing]:
        """Согласие, только если его нет у карточки (после склейки с заявкой оно обычно есть)."""
        cfg = await self._settings.get()
        async with self._sessions() as session, session.begin():
            lead, conversation = await current_lead(session, tg_user_id)
            if (
                lead is None
                or conversation is None
                or not consent_required(
                    lead.consent_given_at, lead.consent_version, cfg.texts.consent_version
                )
            ):
                return []
            return await consent_prompt(session, conversation, lead, cfg, is_new=False)
