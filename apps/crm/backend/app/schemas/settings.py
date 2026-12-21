"""Схемы настроек (`settings`, SPEC §5.7). Значения по умолчанию — seed.

Каждый ключ — отдельная строка таблицы `settings`; значение валидируется своей
моделью. Тексты бота — в трёх языках (CONVENTIONS.md §11).
"""

import re
from datetime import UTC, datetime
from typing import Any, Final, Literal

import structlog
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from app.domain.business_hours import is_business_time
from app.domain.qualification import DecisionRole, Timeline
from app.domain.qualification_rules import Fact, QualificationCriteria
from app.domain.triggers import TriggerCode, TriggerSettings
from app.domain.urls import is_http_url
from app.schemas.settings_alerts import ServiceAlertsSettings
from app.schemas.settings_base import Language, LocalizedText, StrictModel, localized
from app.schemas.settings_client import ClientBotTexts
from app.schemas.settings_deals import DealsSettings
from app.schemas.settings_hours import BusinessHoursSettings
from app.schemas.settings_profile import BotProfileSettings
from app.schemas.settings_signature import MailSignatureSettings
from app.security.pii import DEFAULT_POLICY, PiiPolicy

__all__ = ["AppSettings", "BusinessHoursSettings", "Language", "LocalizedText"]

logger = structlog.get_logger(__name__)
# Начало строки с чужой схемой (`javascript:`, `ftp://`); `host:8443` (порт — цифры) схемой не считается.
_OTHER_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:(?!\d+(?:/|$))")
_t = localized


# MAIL-SIG-1: название, телефон, сайт и адрес компании ведёт ERP (карточка компании → бланк); в настройках
# CRM их больше нет. В сохранённых до перехода строках эти ключи читаются и отбрасываются.
LEGACY_COMPANY_KEYS: Final = ("name", "phone", "site", "address")


class OperatorProfile(BaseModel):
    """Название и контакты своей компании для текстов бота, писем и приветствий.

    Не настройка: не хранится и не правится в CRM. Собирается из проекции бланка ERP
    (`SettingsService`); пока бланк не пришёл — название по умолчанию, контактов нет.
    """

    name: str = "RailTech"
    phone: str = ""
    site: str = ""
    address: str = ""


class CompanySettings(StrictModel):
    crm_base_url: str = "http://localhost"
    # FIX-34: адрес кабинета клиента (Cabinet) — кнопка «Кабинет» под сообщениями бота о событиях
    # ERP. Пусто — кнопки нет. Правится в «Настройках» → «Компания», без .env и перезапуска.
    cabinet_url: str = Field(
        default="",
        max_length=500,
        description="Адрес кабинета клиента (https://…): кнопка «Кабинет» под сообщениями бота о событиях ERP; пусто — кнопки нет",
    )

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_keys(cls, data: Any, info: ValidationInfo) -> Any:
        """Чтение сохранённого терпимо к четырём ключам из прежней схемы; запись из формы — строго (422)."""
        if (info.context or {}).get("lenient") and isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in LEGACY_COMPANY_KEYS}
        return data

    @field_validator("crm_base_url")
    @classmethod
    def _crm_base_url_is_http(cls, value: str, info: ValidationInfo) -> str:
        """Адрес попадает в ссылки Telegram: только http(s) (`javascript:` и мусор — нет). Пусто —
        «не задан» (подставится адрес из окружения).

        При записи из интерфейса — строго (422). При чтении сохранённого (`context={"lenient":
        True}`, `SettingsService._merge`) терпимо: адрес без схемы получает `https://`, совсем
        негодный сбрасывается в «не задан» с предупреждением — иначе одно поле роняло бы весь
        раздел «Компания» (название, реквизиты) до значений по умолчанию."""
        value = value.strip()
        if not value or is_http_url(value):
            return value
        if (info.context or {}).get("lenient"):
            # «crm.example.com[:8443]» — без схемы; «javascript:…» и прочие схемы — мусор.
            if not _OTHER_SCHEME.match(value) and is_http_url(f"https://{value}"):
                return f"https://{value}"
            logger.warning("company_crm_base_url_invalid_ignored")
            return ""
        raise ValueError("нужен адрес вида https://crm.example.com")

    @field_validator("cabinet_url")
    @classmethod
    def _cabinet_url_is_http(cls, value: str) -> str:
        value = value.strip()
        if value and not is_http_url(value):
            raise ValueError("нужен адрес вида https://cabinet.example.com")
        return value


class TextsSettings(ClientBotTexts):
    """Тексты бота; меню клиента и запрос номера — в `ClientBotTexts`."""

    # Клиенту человек — всегда «менеджер / menejer / manager» (Q-015). Узбекский — официальная
    # новая латиница (Ö Ğ Ş Ç), тутук-белги ʼ (U+02BC).
    consent_version: str = "2026-10-08"
    greeting: LocalizedText = _t(
        "Здравствуйте! Я ассистент {company}. Отвечаю на вопросы о поставках оборудования и запчастей, при необходимости подключу менеджера.",
        "Assalomu alaykum! Men {company} yordamçisiman. Uskuna va ehtiyot qismlar yetkazib beriş haqidagi savollarga javob beraman, kerak bölsa menejerni ulayman.",
        "Hello! I'm the {company} assistant. I answer questions about equipment and spare-parts supply and can bring in a manager.",
    )
    consent: LocalizedText = _t(
        "Чтобы продолжить, подтвердите согласие на обработку персональных данных. Переписка хранится в системе компании и обрабатывается внешними ИИ-сервисами для подготовки ответов. Удалить переписку можно в любой момент командой /delete.",
        "Davom etiş uçun şaxsiy maʼlumotlarni qayta işlaşga roziligingizni tasdiqlang. Yozişmalar kompaniya tizimida saqlanadi va javoblarni tayyorlaş uçun taşqi sunʼiy intellekt xizmatlari tomonidan qayta işlanadi. Yozişmalarni istalgan vaqtda /delete buyruği bilan öçirişingiz mumkin.",
        "To continue, please confirm your consent to the processing of personal data. The conversation is stored in the company's system and processed by external AI services to prepare answers. You can delete the conversation at any time with /delete.",
    )
    consent_button: LocalizedText = _t("Даю согласие", "Roziman", "I agree")
    consent_accepted: LocalizedText = _t(
        "Спасибо! Задайте ваш вопрос.",
        "Rahmat! Savolingizni yozing.",
        "Thank you! Please ask your question.",
    )
    consent_accepted_pending: LocalizedText = _t(
        "Спасибо! Отвечаю на ваш вопрос.",
        "Rahmat! Savolingizga javob beraman.",
        "Thank you! Let me answer your question.",
    )
    consent_decline_button: LocalizedText = _t("Не даю согласия", "Rozi emasman", "I don't agree")
    consent_declined: LocalizedText = _t(
        "Понимаю. Без согласия я не могу отвечать на вопросы. Если передумаете — нажмите"
        " «Даю согласие» выше или напишите /start. Удалить уже отправленные сообщения — /delete.",
        "Tuşunarli. Roziliksiz savollarga javob bera olmayman. Fikringiz özgarsa — yuqoridagi"
        " «Roziman» tugmasini bosing yoki /start yozing. Yuborilgan xabarlarni öçiriş — /delete.",
        "Understood. Without consent I can't answer questions. If you change your mind, tap"
        " “I agree” above or type /start. To delete messages already sent, use /delete.",
    )
    consent_required: LocalizedText = _t(
        "Пожалуйста, сначала подтвердите согласие кнопкой ниже.",
        "Iltimos, avval quyidagi tugma orqali roziligingizni tasdiqlang.",
        "Please confirm your consent with the button below first.",
    )
    # {sla} — «Менеджер ответит в рабочее время» (`sla_promise`): без минут, внутренний SLA клиенту не обещаем.
    handoff: LocalizedText = _t(
        "Передаю ваш вопрос менеджеру. {sla}.",
        "Savolingizni menejerga yuboraman. {sla}.",
        "I'm passing your question to a manager. {sla}.",
    )
    # {next} — ближайшее рабочее время с учётом праздников («завтра с 9:00»);
    # {hours} — расписание словами («пн–пт с 9:00 до 18:00 по Ташкенту»).
    off_hours: LocalizedText = _t(
        "Передаю ваш вопрос менеджеру. Сейчас нерабочее время — ответим {next}.",
        "Savolingizni menejerga yuboraman. Hozir iş vaqti emas — {next} javob beramiz.",
        "I'm passing your question to a manager. It's outside working hours now — we'll reply {next}.",
    )
    waiting_for_manager: LocalizedText = _t(
        "Ваше сообщение передано менеджеру. Менеджер ответит в рабочее время.",
        "Xabaringiz menejerga yuborildi. Menejer iş vaqtida javob beradi.",
        "Your message has been passed to a manager. A manager will reply during business hours.",
    )
    # Честно: ответа нет, вернуться с ним бот не может — предлагаем менеджера (Q-016).
    fallback: LocalizedText = _t(
        "Точного ответа у меня нет. Передать вопрос менеджеру? Он ответит здесь же.",
        "Aniq javobim yöq. Savolni menejerga yuboraymi? U şu yerda javob beradi.",
        "I don't have an exact answer. Shall I pass it to a manager? They'll reply here.",
    )
    handoff_offer_yes: LocalizedText = _t(
        "Позвать менеджера", "Menejerni çaqiriş", "Talk to a manager"
    )
    handoff_offer_no: LocalizedText = _t("Не нужно", "Kerak emas", "No, thanks")
    help: LocalizedText = _t(
        "Я отвечаю на вопросы о поставках {company}. Команды: /lang — сменить язык, /human — связаться с менеджером, /delete — удалить переписку.",
        "Men {company} yetkazib beriş haqidagi savollarga javob beraman. Buyruqlar: /lang — tilni özgartiriş, /human — menejer bilan bağlanış, /delete — yozişmani öçiriş.",
        "I answer questions about {company} supply. Commands: /lang — change language, /human — talk to a manager, /delete — delete the conversation.",
    )
    rate_limited: LocalizedText = _t(
        "Получил много сообщений подряд — дайте мне минуту, и продолжим.",
        "Ketma-ket köp xabar keldi — bir daqiqa kuting, keyin davom etamiz.",
        "I've received a lot of messages in a row — give me a minute and we'll continue.",
    )
    erase_confirm: LocalizedText = _t(
        "Удалить всю переписку с нами? Это действие нельзя отменить.",
        "Biz bilan barça yozişmalarni öçiraymi? Bu amalni qaytarib bölmaydi.",
        "Delete your whole conversation with us? This cannot be undone.",
    )
    erase_button: LocalizedText = _t("Удалить", "Öçiriş", "Delete")
    cancel_button: LocalizedText = _t("Отмена", "Bekor qiliş", "Cancel")
    erase_cancelled: LocalizedText = _t(
        "Хорошо, ничего не удаляю.", "Yaxşi, heç narsa öçirilmadi.", "OK, nothing was deleted."
    )
    erased: LocalizedText = _t(
        "Ваша переписка удалена. Если захотите продолжить, просто напишите снова.",
        "Yozişmangiz öçirildi. Davom etmoqçi bölsangiz, şunçaki qayta yozing.",
        "Your conversation has been deleted. If you want to continue, just write again.",
    )
    document_sent: LocalizedText = _t(
        "Отправляю документ: {title}.",
        "Hujjatni yuboraman: {title}.",
        "Sending the document: {title}.",
    )
    document_failed: LocalizedText = _t(
        "Не получилось отправить файл. Попробуйте запросить его ещё раз чуть позже.",
        "Faylni yuborib bölmadi. Birozdan keyin qayta sörab köring.",
        "I couldn't send the file. Please ask for it again a bit later.",
    )
    manager_joined: LocalizedText = _t(
        "Здравствуйте! Вашим вопросом занимается {manager}, ответ придёт в этот чат.",
        "Assalomu alaykum! Savolingiz bilan {manager} şuğullanmoqda, javob şu çatga keladi.",
        "Hello! {manager} is now handling your request and will reply in this chat.",
    )
    service_request_closed: LocalizedText = _t(
        "По вашему обращению №{number} «{summary}»: {resolution}",
        "№{number} «{summary}» murojaatingiz böyiça: {resolution}",
        "Regarding your inquiry #{number} “{summary}”: {resolution}",
    )
    returned_to_bot: LocalizedText = _t(
        "Снова на связи ассистент {company}. Если понадобится менеджер, напишите /human.",
        "Yana {company} yordamçisi aloqada. Menejer kerak bölsa, /human deb yozing.",
        "The {company} assistant is back. If you need a manager, type /human.",
    )
    # И для голосовых: бот их не распознаёт, а передаёт менеджеру вложением.
    attachment_received: LocalizedText = _t(
        "Спасибо, получил. Передам менеджеру.",
        "Rahmat, qabul qildim. Menejerga yuboraman.",
        "Thanks, got it. I'll pass it to a manager.",
    )
    attachment_too_large: LocalizedText = _t(
        "Файл больше 20 МБ — пришлите ссылку или сожмите.",
        "Fayl 20 MB dan katta — havolani yuboring yoki siqib yuboring.",
        "The file is larger than 20 MB — please send a link or compress it.",
    )
    unsupported_message: LocalizedText = _t(
        "Я понимаю текст, а файлы и голосовые сообщения передаю менеджеру. Напишите, пожалуйста, ваш вопрос.",
        "Men matnni tuşunaman, fayl va ovozli xabarlarni esa menejerga yuboraman. Savolingizni yozing, iltimos.",
        "I can read text, and I'll pass files and voice messages to a manager. Please type your question.",
    )
    service_unavailable: LocalizedText = _t(
        "Извините, сейчас не получается ответить. Ваше сообщение сохранено, менеджер его увидит.",
        "Keçirasiz, hozir javob bera olmayapman. Xabaringiz saqlandi, menejer uni köradi.",
        "Sorry, I can't answer right now. Your message has been saved and a manager will see it.",
    )
    language_prompt: LocalizedText = _t(
        "Выберите язык общения:", "Muloqot tilini tanlang:", "Choose your language:"
    )
    language_set: LocalizedText = _t(
        "Буду отвечать на русском.", "Özbek tilida javob beraman.", "I'll reply in English."
    )
    smalltalk_ack: LocalizedText = _t(
        "Пожалуйста! Если появятся вопросы — пишите.",
        "Arzimaydi! Savollar bölsa, yozing.",
        "You're welcome! Write any time you have a question.",
    )


class EscalationSettings(StrictModel):
    high_score_threshold: int = Field(default=70, ge=0, le=100)
    no_progress_turns: int = Field(default=4, ge=1)
    kb_gap_streak: int = Field(default=2, ge=1)
    qualifier_min_confidence: float = Field(default=0.7, ge=0, le=1)
    sla_minutes: int = Field(default=15, ge=1)
    reminder_minutes: int = Field(default=60, ge=1)
    disabled_triggers: list[str] = Field(default_factory=list)
    # Любой вопрос о цене — менеджеру, даже если бот назвал цену из прайса (ADR-0016).
    price_always_to_manager: bool = False
    # Решение владельца 2026-10-12: лид просит менеджера без номера — сначала номер из Telegram.
    require_phone_for_human_request: bool = Field(
        default=True,
        description="Просьба лида позвать менеджера — только после номера телефона из Telegram",
    )
    # «основа*» — любая словоформа: «менеджером», «menejerga», «operatorga». «Человек», «odam»,
    # «person» — только формами/фразами: «нас 5 человек», «odamlar», «personal data» — не просьба.
    human_request_terms: list[str] = Field(
        default_factory=lambda: [
            "менеджер*",
            "оператор*",
            "сотрудник*",
            "человеком",
            "человеку",
            "живой человек",
            "живым человеком",
            "позовите",
            "соедините",
            "menejer*",
            "operator*",
            "xodim*",
            "odam bilan",
            "odamga",
            "tirik odam",
            "manager*",
            "human*",
            "real person",
            "live person",
            "a person",
        ]
    )

    def triggers(self) -> TriggerSettings:
        known = {c.value for c in TriggerCode}
        return TriggerSettings(
            high_score_threshold=self.high_score_threshold,
            no_progress_turns=self.no_progress_turns,
            kb_gap_streak=self.kb_gap_streak,
            qualifier_min_confidence=self.qualifier_min_confidence,
            price_always_to_manager=self.price_always_to_manager,
            disabled=frozenset(TriggerCode(c) for c in self.disabled_triggers if c in known),
        )


class KbSettings(StrictModel):
    # Аудит 2026-10-12: бессмыслица набирала 0.60–0.68 — порог выше этого шума (SPEC §7.1).
    min_score: float = Field(default=0.70, ge=0, le=1)
    top_k: int = Field(default=6, ge=1, le=10)
    # Таймаут попытки поиска kb-mcp; после второй неудачи — честный ответ без модели.
    search_timeout_s: float = Field(default=6.0, ge=1, le=30)


class BotSettings(StrictModel):
    persona: str = "Вежливый, спокойный ассистент без давления и навязывания; отвечает по делу."
    max_words: int = Field(default=60, ge=20, le=400)
    history_messages: int = Field(default=20, ge=2, le=50)
    rate_limit_per_minute: int = Field(default=20, ge=1)
    unresponsive_days: int = Field(default=7, ge=1, le=90)  # BUSINESS §5: 7 дней
    # Q-020: один раз предложить «Поделиться номером» (квалификация или запрос менеджера).
    ask_phone: bool = True
    # CHAN-3: сколько раз за лид бот сам просит номер (при передаче и при «Взять» без номера);
    # дальше — только кнопка менеджера «Запросить номер».
    phone_auto_requests: int = Field(default=2, ge=0, le=5)
    # Q-019: ИИ-помощь менеджеру при ответе («Черновик», «Улучшить») — только по кнопке.
    assist_enabled: bool = True
    assist_max_input_chars: int = Field(default=2000, ge=200, le=4000)


class TermsSettings(StrictModel):
    terms: list[str] = Field(default_factory=list)


class NotificationsSettings(StrictModel):
    channel_id: int | None = None
    duty_user_ids: list[int] = Field(default_factory=list)
    manager_dm_throttle_minutes: int = Field(
        default=5,
        ge=1,
        le=1440,
        description="Не чаще одного личного сообщения менеджеру по лиду за это число минут",
    )


_REQUIRED_FACTS: Final[tuple[Fact, ...]] = ("need", "product")
_ANY_OF_FACTS: Final[tuple[Fact, ...]] = ("timeline", "decision_role", "budget")
_ROLES: Final[tuple[DecisionRole, ...]] = ("decision_maker", "influencer", "researcher")


class QualificationSettings(StrictModel):
    """Когда лид «Квалифицирован» (ADR-0016). По умолчанию — BUSINESS §5."""

    required_facts: list[Fact] = Field(default_factory=lambda: list(_REQUIRED_FACTS))
    any_of_facts: list[Fact] = Field(default_factory=lambda: list(_ANY_OF_FACTS))
    min_any_of: int = Field(default=1, ge=0, le=6)
    timeline_max: Timeline = ">12m"
    decision_roles: list[DecisionRole] = Field(default_factory=lambda: list(_ROLES))

    def criteria(self) -> QualificationCriteria:
        return QualificationCriteria(
            required=frozenset(self.required_facts),
            any_of=frozenset(self.any_of_facts),
            min_any_of=self.min_any_of,
            timeline_max=self.timeline_max,
            decision_roles=frozenset(self.decision_roles),
        )


class ProviderLimitsSettings(StrictModel):
    """Дневной лимит по провайдеру (USD, сутки по Ташкенту, 0 — без лимита), Q-008.

    Ключ — провайдер LiteLLM (префикс модели `anthropic/…`, `gemini/…`). Проверяет наш код перед
    вызовом; потолок `provider_budget_config` в infra/litellm.config.yaml — аварийный, выше.
    """

    # 80 % от аварийного потолка LiteLLM ($3 / $1, Q-008): наш код переводит на резервную модель
    # раньше, чем провайдер начнёт отклонять запросы.
    anthropic: float = Field(default=2.4, ge=0)
    gemini: float = Field(default=0.8, ge=0)


class BudgetSettings(StrictModel):
    # Ниже жёсткого потолка Anthropic ($3, infra/litellm.config.yaml): диалог уходит на fallback-model
    # раньше, чем провайдер начнёт отклонять запросы (решение владельца Q-008, 2026-10-12).
    daily_usd: float = Field(default=2.0, ge=0)
    # Бюджет ERP на день (M3-CRM-09): тот же шлюз LiteLLM, вызовы с тегом `system=erp`. CRM его
    # не применяет — показывает расход против лимита на «Расходах» и «Состоянии системы».
    # $1: вместе с CRM ($2) — ровно жёсткий потолок Anthropic $3 (по рекомендации, 2026-10-14).
    erp_daily_usd: float = Field(default=1.0, ge=0)
    fallback_model_enabled: bool = True
    # Сверх лимита провайдера диалог → fallback-model (если его провайдер в лимите), иначе — отказ.
    providers: ProviderLimitsSettings = Field(default_factory=ProviderLimitsSettings)


class SmtpSettings(StrictModel):
    """Коннектор «Почта» без секретов (M3-CRM-08): SMTP-релей для писем сотрудникам.

    Логин и пароль — `integration_secrets` (`smtp_username`, `smtp_password`). Пустой `host` —
    настройки из `.env` (`SMTP_*`), иначе коннектора нет: письма не уходят, в журнале
    `skipped_no_smtp`, пользователю — понятная ошибка `smtp_not_configured`.
    """

    host: str = Field(default="", max_length=253)
    port: int = Field(default=587, ge=1, le=65535)
    # `starttls` — 587 (обычный релей), `ssl` — 465 (SMTPS), `none` — только внутри сети.
    security: Literal["starttls", "ssl", "none"] = "starttls"
    from_email: str = Field(default="", max_length=255)
    from_name: str = Field(default="", max_length=120)


class ImapFolderSettings(StrictModel):
    """Папка опроса (W18A-P2-2): имя как на сервере (modified UTF-7) и «письма отсюда — подозрительные»."""

    name: str = Field(min_length=1, max_length=200)
    spam: bool = False


class ImapSettings(StrictModel):
    """Общий ящик входящей почты (W18A-P2, B-INB-5) без секретов.

    Логин и пароль приложения — `integration_secrets` (`imap_username`, `imap_password`, только на
    запись). Пустой `host` — приём выключен: очередь «Входящая почта» показывает подсказку, куда
    идти. Письма на сервере не удаляются и не помечаются (папка открывается только на чтение).
    """

    host: str = Field(default="", max_length=253)
    port: int = Field(default=993, ge=1, le=65535)
    # `ssl` — 993 (IMAPS, обычный вариант), `starttls` — 143.
    security: Literal["ssl", "starttls"] = "ssl"
    mailbox: str = Field(default="INBOX", min_length=1, max_length=200)
    # Папки опроса (W18A-P2-2); пусто — одна `mailbox`. `mailbox` — первая не спам (совместимость).
    folders: list[ImapFolderSettings] = Field(default_factory=list, max_length=10)
    # Помощник канцелярии (тип, суть, предложение действия) — выключатель админа, как Q-019.
    assist_enabled: bool = True
    # «Адресовано лично» (W18A-P2-3): сотрудник в «Кому», общий ящик (логин приёма) только в копии —
    # письмо сразу «в работе» у этого сотрудника, а не в «Новых». Пометка — текст ≤ 80 знаков.
    personal_rule: bool = True
    personal_label: str = Field(default="Адресовано лично", min_length=1, max_length=80)
    # Подтверждение отправителя (MAIL-TYPES): `authserv-id` почтовых серверов, чьему заголовку
    # `Authentication-Results` верим (домен с поддоменами). Пусто — верим серверам провайдера
    # нашего ящика, выведенным из `host` (`domain/sender_auth.PROVIDERS`); хост неизвестен — никому.
    trusted_auth_servers: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("trusted_auth_servers")
    @classmethod
    def _servers(cls, value: list[str]) -> list[str]:
        clean = [v.strip().lower().strip(".") for v in value if v.strip()]
        for item in clean:
            if not re.fullmatch(
                r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", item
            ):
                raise ValueError("authserv-id must be a domain")
        return list(dict.fromkeys(clean))


class OffsiteCheckSettings(StrictModel):
    """Итог последней «Проверить» внешней копии (OPS-GDRIVE-2): причина словом-кодом, имя папки."""

    reason: str = Field(max_length=40)
    folder_name: str | None = Field(default=None, max_length=255)
    checked_at: datetime


class OffsiteGdriveSettings(StrictModel):
    """Внешняя копия бэкапов на Google Drive (OPS-GDRIVE-2) без секретов.

    Ключ сервисного аккаунта — `integration_secrets` (`offsite_gdrive_key`, только на запись); здесь —
    что видно админу: ID папки, адрес аккаунта, последние символы ID ключа, когда ключ доставлен
    сервису копирования и итог последней проверки.
    """

    folder_id: str = Field(default="", max_length=128)
    client_email: str = Field(default="", max_length=320)
    key_suffix: str = Field(default="", max_length=4)
    delivered_at: datetime | None = None
    last_check: OffsiteCheckSettings | None = None


class OffsiteYandexSettings(StrictModel):
    """Внешняя копия бэкапов на Яндекс Диске компании (OPS-YADISK) без секретов.

    Пароль приложения «Файлы» — `integration_secrets` (`offsite_yandex_password`, только на запись);
    здесь — логин (адрес почты Яндекс 360), путь папки на Диске, когда настройка доставлена сервису
    копирования и итог последней проверки.
    """

    login: str = Field(default="", max_length=254)
    folder_path: str = Field(default="", max_length=255)
    delivered_at: datetime | None = None
    last_check: OffsiteCheckSettings | None = None


class ModelKeyMask(StrictModel):
    """Откуда ключ роли модели и его последние 4 символа (ADR-0020, W13-A1).

    Сам ключ уходит только в LiteLLM и сюда не попадает; `last4` — маска для экрана «Модели ИИ».
    `env` — ключ провайдера из настроек сервера (`last4` нет).
    """

    source: Literal["crm", "env"]
    last4: str | None = Field(default=None, max_length=4)
    updated_at: datetime


class IntegrationsSettings(StrictModel):
    """Коннекторы «Подключений» без секретов (ADR-0018, M3-CRM-02); секреты — `integration_secrets`.

    Правится на экране «Подключения» («ERP», «Почта»), на экране «Настройки» не показывается.
    """

    # Корень ERP во внутренней сети (`http://erp-backend:8000`); пусто — адрес из `ERP_BASE_URL`, иначе коннектора нет.
    erp_base_url: str = Field(default="", max_length=500)
    # Ротация ключей кнопкой «Обновить ключи» (M3-CRM-10): до какого момента принимается предыдущий секрет вебхуков,
    # после чего его снимает сама CRM. Пусто — предыдущий секрет задан вручную и живёт, пока админ не снимет.
    erp_previous_secret_until: datetime | None = None
    smtp: SmtpSettings = Field(default_factory=SmtpSettings)
    imap: ImapSettings = Field(default_factory=ImapSettings)
    # Куда идёт внешняя копия бэкапов (OPS-YADISK): `None` — ещё не выбирали (настроенный Google Drive
    # остаётся Google Drive без миграции, иначе по умолчанию — Яндекс Диск).
    offsite_provider: Literal["gdrive", "yandex"] | None = None
    offsite_gdrive: OffsiteGdriveSettings = Field(default_factory=OffsiteGdriveSettings)
    offsite_yandex: OffsiteYandexSettings = Field(default_factory=OffsiteYandexSettings)
    # Маска ключей ролей моделей (алиас → источник и последние 4 символа); пишет «Модели ИИ» при смене и сбросе.
    model_keys: dict[str, ModelKeyMask] = Field(default_factory=dict)


class AiSettings(StrictModel):
    """Защита персональных данных перед вызовом модели (PD-BIZ, решение владельца 2026-11-03).

    `business` — «Деловая» (по умолчанию): в текст для модели не попадают только паспорт, ПИНФЛ, номера карт
    и даты рождения; реквизиты компании, телефоны, почта и ФИО остаются. `strict` — «Строгая»: скрывается всё
    (телефоны, почта, ИНН, счета), сканы и фото в модель не уходят. Одна политика на все системы: CRM берёт её
    отсюда, EDS — из события `crm.ai_policy.changed`. Логи и трейсы от политики не зависят — маска там всегда строгая.
    """

    pii_policy: PiiPolicy = DEFAULT_POLICY


class WebFormSettings(StrictModel):
    """Антиспам публичной формы «Запрос» с сайта (M3-CRM-05, `domain/web_form.py`).

    Без внешних сервисов: honeypot, подписанный токен формы (минимальное время заполнения и срок
    жизни) и окно запросов по IP.
    """

    min_fill_seconds: int = Field(
        default=3, ge=0, le=300, description="Минимум секунд между выдачей формы и отправкой"
    )
    token_ttl_minutes: int = Field(
        default=60, ge=1, le=1440, description="Сколько минут действует токен формы"
    )
    rate_limit_per_hour: int = Field(
        default=5, ge=1, le=1000, description="Не больше запросов с одного IP в час"
    )
    max_text_chars: int = Field(
        default=4000, ge=100, le=10000, description="Максимум символов в поле «Что нужно»"
    )
    first_response_sla_minutes: int = Field(
        default=15,
        ge=1,
        le=1440,
        description="За сколько рабочих минут человек должен ответить на запрос с сайта",
    )
    require_email: bool = Field(
        default=False,
        description="Почта обязательна в форме «Запрос»: без неё 422 `email_required` (КАН-1)",
    )


SETTINGS_MODELS: Final[dict[str, type[BaseModel]]] = {
    "company": CompanySettings,
    "business_hours": BusinessHoursSettings,
    "texts": TextsSettings,
    "escalation": EscalationSettings,
    "qualification": QualificationSettings,
    "kb": KbSettings,
    "bot": BotSettings,
    "competitors": TermsSettings,
    "stop_words": TermsSettings,
    "notifications": NotificationsSettings,
    "budget": BudgetSettings,
    "deals": DealsSettings,
    "bot_profile": BotProfileSettings,
    "integrations": IntegrationsSettings,
    "web_form": WebFormSettings,
    "service_alerts": ServiceAlertsSettings,
    "ai": AiSettings,
    "mail_signature": MailSignatureSettings,
}


class AppSettings(StrictModel):
    company: CompanySettings = Field(default_factory=CompanySettings)
    # Не ключ настроек: проекция бланка ERP (см. `OperatorProfile`), в `SETTINGS_MODELS` и в API настроек её нет.
    operator: OperatorProfile = Field(default_factory=OperatorProfile)
    business_hours: BusinessHoursSettings = Field(default_factory=BusinessHoursSettings)
    texts: TextsSettings = Field(default_factory=TextsSettings)
    escalation: EscalationSettings = Field(default_factory=EscalationSettings)
    qualification: QualificationSettings = Field(default_factory=QualificationSettings)
    kb: KbSettings = Field(default_factory=KbSettings)
    bot: BotSettings = Field(default_factory=BotSettings)
    competitors: TermsSettings = Field(default_factory=TermsSettings)
    stop_words: TermsSettings = Field(
        default_factory=lambda: TermsSettings(
            # «основа*» — любая словоформа (узбекский и русский агглютинируют/склоняют).
            terms=[
                "обман*",
                "мошенни*",
                "жалоб*",
                "суд",
                "aldov*",
                "firibgar*",
                "scam*",
                "fraud*",
                "lawyer*",
            ]
        )
    )
    notifications: NotificationsSettings = Field(default_factory=NotificationsSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    deals: DealsSettings = Field(default_factory=DealsSettings)
    bot_profile: BotProfileSettings = Field(default_factory=BotProfileSettings)
    integrations: IntegrationsSettings = Field(default_factory=IntegrationsSettings)
    web_form: WebFormSettings = Field(default_factory=WebFormSettings)
    service_alerts: ServiceAlertsSettings = Field(default_factory=ServiceAlertsSettings)
    ai: AiSettings = Field(default_factory=AiSettings)
    mail_signature: MailSignatureSettings = Field(default_factory=MailSignatureSettings)

    def lead_notice(
        self,
        key: Literal["handoff", "off_hours"],
        language: Language,
        now: datetime | None = None,
    ) -> str:
        """Текст лиду при передаче менеджеру; часы, SLA и ближайшее рабочее время — из настроек."""
        moment = now or datetime.now(UTC)
        text: LocalizedText = getattr(self.texts, key)
        minutes = str(self.escalation.sla_minutes)
        return text.get(
            language,
            hours=self.business_hours.describe(language),
            sla=self.texts.sla_promise.get(language, minutes=minutes),
            next=self.business_hours.next_open(moment, language),
        )

    def handoff_notice(self, language: Language, now: datetime | None = None) -> str:
        """«Передаю…» в рабочее время или «ответим завтра с 9:00» вне его."""
        moment = now or datetime.now(UTC)
        business = is_business_time(moment, self.business_hours.domain())
        return self.lead_notice("handoff" if business else "off_hours", language, moment)

    def company_contacts(self, language: Language) -> str | None:
        """Телефон, сайт, адрес компании строками; ничего не задано — None (Q-023)."""
        labels = self.texts.contact_labels.get(language).split("|")
        values = (self.operator.phone, self.operator.site, self.operator.address)
        lines = [f"{label}: {value}" for label, value in zip(labels, values, strict=False) if value]
        if not lines:
            return None
        return "\n".join([self.texts.contacts.get(language, company=self.operator.name), *lines])
