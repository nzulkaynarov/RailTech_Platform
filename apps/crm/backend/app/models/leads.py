"""Лиды, Telegram-идентичности, диалоги, сообщения, заметки (SPEC §5.2, §5.3)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy import text as sql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin

STAGES = (
    "'new','engaged','qualified','handoff','in_progress','won','customer','lost','unresponsive'"
)


class Lead(TimestampMixin, Base):
    __tablename__ = "leads"
    __table_args__ = (
        CheckConstraint(f"stage IN ({STAGES})", name="stage"),
        CheckConstraint("owner_mode IN ('bot', 'human', 'paused')", name="owner_mode"),
        CheckConstraint("language IN ('ru', 'uz', 'en')", name="language"),
        CheckConstraint("score BETWEEN 0 AND 100", name="score"),
        CheckConstraint(
            "discarded_kind IS NULL OR discarded_kind IN "
            "('spam', 'test', 'duplicate', 'partner', 'handed_partner')",
            name="discarded_kind",
        ),
        Index("ix_leads_stage", "stage"),
        Index("ix_leads_last_lead_msg_at", "last_lead_msg_at"),
        Index("ix_leads_phone_e164", "phone_e164"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), server_default=sql("''"))
    language: Mapped[str] = mapped_column(String(2), server_default=sql("'ru'"))
    language_confirmed: Mapped[bool] = mapped_column(Boolean, server_default=sql("false"))
    language_candidate: Mapped[str | None] = mapped_column(String(2))
    stage: Mapped[str] = mapped_column(String(16), server_default=sql("'new'"))
    score: Mapped[int] = mapped_column(Integer, server_default=sql("0"))
    owner_mode: Mapped[str] = mapped_column(String(8), server_default=sql("'bot'"))
    assigned_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    consent_given_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_version: Mapped[str | None] = mapped_column(String(32))
    # Как получено согласие, если его отметил сотрудник (`domain/consent.ConsentMethod`): звонок,
    # письмо, бумага; у согласия из бота и формы — NULL (D-8, DECISIONS «по рекомендации»).
    consent_method: Mapped[str | None] = mapped_column(String(16))
    # Заявка ERP, созданная передачей этого лида в бэк-офис (FIX-57, D-10): карточка показывает её,
    # а не последнюю сделку лида — поздние заявки клиента из Cabinet привязываются к тому же лиду.
    erp_request_id: Mapped[int | None] = mapped_column(BigInteger)
    need_summary: Mapped[str | None] = mapped_column(Text)
    product_interest: Mapped[list[str]] = mapped_column(
        ARRAY(String(64)), server_default=sql("'{}'")
    )
    qualification: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sql("'{}'::jsonb"))
    consecutive_fallbacks: Mapped[int] = mapped_column(Integer, server_default=sql("0"))
    bot_turns_without_progress: Mapped[int] = mapped_column(Integer, server_default=sql("0"))
    last_lead_msg_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_bot_msg_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_human_msg_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unresponsive_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handoff_notice_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Последнее личное уведомление менеджеру о сообщении лида (троттлинг, Q-010).
    manager_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Срок первого ответа человека на запрос с сайта (D1-9,
    # `settings.web_form.first_response_sla_minutes`, рабочие
    # часы) и когда о просрочке написали менеджерам; у лидов других источников — NULL.
    first_response_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_response_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # `telegram` | `web` | `phone` | `email` | `referral` (`domain/lead_sources.py`) | `sandbox`.
    source: Mapped[str] = mapped_column(String(16), server_default=sql("'telegram'"))
    # Origin facts (LID-5): form key, landing path, referrer (host+path), UTM, landing language.
    # Filled at intake of the public web form; NULL for other channels and for older leads.
    source_form: Mapped[str | None] = mapped_column(String(64))
    source_page: Mapped[str | None] = mapped_column(String(512))
    source_referrer: Mapped[str | None] = mapped_column(String(512))
    source_utm: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    source_lang: Mapped[str | None] = mapped_column(String(8))
    # Where the submitter asked to be answered (KAN-1): `email` | `telegram`; NULL — no choice made
    # (older leads, other channels). Read by `domain/reply_channel.py`.
    reply_to: Mapped[str | None] = mapped_column(String(16))
    notes_count: Mapped[int] = mapped_column(Integer, server_default=sql("0"))
    # «Спам» | «тест» | «дубль» (LH-1): лид закрыт отказом и скрыт из активных списков; у дубля —
    # лид, на который он указывает (простая ссылка, без склейки).
    discarded_kind: Mapped[str | None] = mapped_column(String(16))
    duplicate_of_lead_id: Mapped[int | None] = mapped_column(BigInteger)
    # «Передан как партнёр» (ЛП-1, `discarded_kind = 'partner'`): заявка кандидата в партнёры в ERP.
    partner_application_id: Mapped[int | None] = mapped_column(BigInteger)
    # «Передан партнёру» (LEAD-CLOSE-2, `discarded_kind = 'handed_partner'`): компания-партнёр ERP —
    # только внешний id (общих таблиц нет), имя на момент закрытия и короткий комментарий.
    handed_partner_company_id: Mapped[int | None] = mapped_column(BigInteger)
    handed_partner_name: Mapped[str | None] = mapped_column(String(255))
    handed_partner_comment: Mapped[str | None] = mapped_column(String(500))
    # Контакты лида без Telegram (сайт, звонок, почта, рекомендация — M3-CRM-05); номер из
    # Telegram остаётся в `telegram_identities.phone_e164`, склейка — по обоим (`lead_sources`).
    phone_e164: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(255))
    company_name: Mapped[str | None] = mapped_column(String(255))

    identities: Mapped[list["TelegramIdentity"]] = relationship(back_populates="lead")


class TelegramIdentity(TimestampMixin, Base):
    __tablename__ = "telegram_identities"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    tg_username: Mapped[str | None] = mapped_column(String(64))
    tg_first_name: Mapped[str | None] = mapped_column(String(255))
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    phone_e164: Mapped[str | None] = mapped_column(String(20))
    verified_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_blocked: Mapped[bool] = mapped_column(Boolean, server_default=sql("false"))
    # Контакт отключил Telegram в кабинете (NOTIFY-1): клиентские рассылки (уведомления,
    # отслеживание запроса, приглашения) этот аккаунт не берут, пока контакт не подключит его снова.
    notifications_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lead: Mapped[Lead | None] = relationship(back_populates="identities")


class TelegramLinkNonce(Base):
    """Погашенный токен привязки Telegram контактом (NOTIFY-1, ADR-0023 п. 3): nonce уникален —
    повтор и параллельный повтор
    ссылки отклоняются базой. Токен в базе не хранится, только его nonce (без подписи токен не
    собрать)."""

    __tablename__ = "telegram_link_nonces"

    nonce: Mapped[str] = mapped_column(String(18), primary_key=True)
    crm_contact_id: Mapped[int] = mapped_column(BigInteger)
    tg_user_id: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Conversation(TimestampMixin, Base):
    """Беседа лида в канале: `telegram` (чат бота), `group` (группа с секретарём, ADR-0032)
    или `cabinet` (чат кабинета, CHAT-1, ADR-0023).

    Беседа кабинета — одна на клиента и на компанию ERP (частичные уникальные индексы); лид беседы —
    якорь очереди «Сообщения» (`services/cabinet_chat.py`), чата Telegram у неё нет."""

    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_lead_id", "lead_id"),
        CheckConstraint("channel <> 'telegram' OR tg_chat_id IS NOT NULL", name="telegram_chat"),
        Index(
            "uq_conversations_cabinet_client",
            "client_id",
            unique=True,
            postgresql_where=sql("channel = 'cabinet' AND client_id IS NOT NULL"),
        ),
        # Беседа группы Telegram (ADR-0032): одна на группу.
        Index(
            "uq_conversations_group_chat",
            "tg_chat_id",
            unique=True,
            postgresql_where=sql("channel = 'group'"),
        ),
        Index(
            "uq_conversations_cabinet_company",
            "erp_company_id",
            unique=True,
            postgresql_where=sql("channel = 'cabinet' AND erp_company_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(16), server_default=sql("'telegram'"))
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    is_open: Mapped[bool] = mapped_column(Boolean, server_default=sql("true"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    erp_company_id: Mapped[int | None] = mapped_column(BigInteger)


class Message(TimestampMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('lead', 'bot', 'manager', 'system')", name="role"),
        Index("ix_messages_conversation_id_id", "conversation_id", "id"),
        # Строка «Ответы ИИ клиентам» (W15-H3c): ответы бота за окно, раз в минуту.
        Index(
            "ix_messages_bot_created_at",
            "created_at",
            postgresql_where=sql("role = 'bot'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text, server_default=sql("''"))
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=sql("'[]'::jsonb")
    )
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    sent_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sql("'{}'::jsonb"))


class TgUpdate(Base):
    __tablename__ = "tg_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LeadNote(TimestampMixin, Base):
    __tablename__ = "lead_notes"
    __table_args__ = (Index("ix_lead_notes_lead_id", "lead_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text)
    visible_to_bot: Mapped[bool] = mapped_column(Boolean, server_default=sql("false"))


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    schema_version: Mapped[int] = mapped_column(Integer, server_default=sql("1"))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
