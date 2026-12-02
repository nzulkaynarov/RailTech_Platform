"""Реестр внешних сервисов ансамбля (M3-CRM-12, ADR-0024; ORCHESTRATOR §3.13).

Чистые функции: каталог «всё, что интегрировано помимо CRM и ERP» — ключ, название и назначение
по-русски, кто пользуется, кто проверяет, как и как часто, где настраивается, есть ли выключатель.
Вендоры моделей — по одному на провайдера из алиасов LiteLLM. Правило §3.13: новый внешний сервис
принимается в код только со строкой здесь.

Выключатель вендора (ADR-0024): алиасы-чаты вендора перенаправляются на запасную модель
(`model_group_alias` LiteLLM), алиас эмбеддингов вендора блокируется; вендор запасной модели
выключить нельзя — перенаправлять некуда.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

Status = Literal["ok", "warn", "fail", "unknown", "off"]
Tier = Literal["cheap", "heavy"]
SwitchKind = Literal["vendor", "langfuse", "mail", "telegram", "erp"]
System = Literal["crm", "erp", "ensemble"]
Source = Literal["crm", "erp"]

FALLBACK_ALIAS: Final = "fallback-model"
EMBED_ALIAS: Final = "embed-model"
VENDOR_PREFIX: Final = "vendor."
ALIAS_TITLES: Final = {
    "dialog-model": "Диалог",
    "qualifier-model": "Квалификатор",
    "fallback-model": "Запасная модель",
    "embed-model": "Поиск по базе знаний",
    "judge-model": "Проверка качества",
    "intake-model": "ERP: разбор запроса",
    "match-model": "ERP: сопоставление с каталогом",
    "draft-model": "ERP: черновик КП",
    "enrich-model": "ERP: обогащение карточки",
}
#: Что перестаёт работать, когда сломана роль модели (для строки «не работают: …» в «Подключениях»).
ALIAS_FUNCTIONS: Final = {
    "dialog-model": "диалог с клиентом",
    "qualifier-model": "оценка лидов",
    "fallback-model": "запасная модель",
    "embed-model": "поиск по базе знаний",
    "judge-model": "проверка качества ответов",
    "intake-model": "ERP: разбор запросов",
    "match-model": "ERP: сопоставление с каталогом",
    "draft-model": "ERP: черновики КП",
    "enrich-model": "ERP: обогащение карточек",
}
VENDOR_TITLES: Final = {
    "anthropic": "Anthropic (Claude)",
    "gemini": "Google Gemini",
    "openai": "OpenAI",
}
TLS_HOSTS: Final = ("crm", "erp", "cabinet")
ERP_SERVICE_PREFIX: Final = "erp."
ERP_REPORTED_REASON: Final = (
    "Нет данных: эта версия ERP не передаёт состояние своих внешних сервисов"
)


@dataclass(frozen=True, slots=True)
class ServiceSpec:
    key: str
    title: str
    purpose: str
    system: System
    source: Source
    check: str
    tiers: tuple[Tier, ...]
    fix_path: str | None
    switch: SwitchKind | None = None
    vendor: str | None = None


_TELEGRAM = ServiceSpec(
    key="telegram",
    title="Telegram Bot API",
    purpose="Клиентский бот, канал команды и личные уведомления сотрудникам",
    system="crm",
    source="crm",
    check="getMe (токен принят) и getWebhookInfo (очередь обновлений, ошибки доставки)",
    tiers=("cheap",),
    fix_path="/integrations?tab=bot",
    switch="telegram",
)
_LITELLM = ServiceSpec(
    key="litellm",
    title="Шлюз моделей (LiteLLM)",
    purpose="Единая точка вызова моделей ИИ для CRM и ERP: ключи, бюджеты, запасная модель",
    system="ensemble",
    source="crm",
    check="liveliness и readiness шлюза, без вызова моделей",
    tiers=("cheap",),
    fix_path="/models",
)
_AFTER_VENDORS: Final = (
    ServiceSpec(
        key="ai_replies",
        title="Ответы ИИ клиентам",
        purpose="Ответы бота клиентам: диалог, crm-mcp, LangGraph; при сбое клиента ведёт менеджер",
        system="crm",
        source="crm",
        check="ответы бота за 5 минут: сбои агента и успешные ответы (без вызова моделей)",
        tiers=("cheap",),
        fix_path="/models",
    ),
    ServiceSpec(
        key="langfuse",
        title="Langfuse (журнал работы ИИ)",
        purpose="Трейсы диалогов и квалификатора: вопрос, ответ модели и стоимость",
        system="crm",
        source="crm",
        check="health и проверка ключей проекта (без записи трейсов)",
        tiers=("cheap",),
        fix_path=None,
        switch="langfuse",
    ),
    ServiceSpec(
        key="ai_journal",
        title="Журнал ИИ",
        purpose=(
            "Журнал вызовов моделей всех систем: у шлюза есть обработчик и ключи, "
            "записи не отстают от вызовов"
        ),
        system="ensemble",
        source="crm",
        check=(
            "настройки шлюза, последний вызов в журнале шлюза и запись в Langfuse "
            "(без вызова моделей)"
        ),
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="mail",
        title="Почта (SMTP)",
        purpose=(
            "Вся исходящая почта ансамбля: сотрудникам, клиентам кабинета, КП и документы ERP, "
            "письма EDS"
        ),
        system="crm",
        source="crm",
        check="журнал писем за 24 ч; раз в 15 мин — соединение и вход без отправки",
        tiers=("cheap", "heavy"),
        fix_path="/integrations?tab=mail",
        switch="mail",
    ),
    ServiceSpec(
        key="mail_inbound",
        title="Почта: приём (IMAP)",
        purpose="Общий ящик компании: письма попадают в очередь «Входящая почта» делопроизводителя",
        system="crm",
        source="crm",
        check="итог опроса ящика раз в 2 минуты (вход и папка только на чтение)",
        tiers=("cheap",),
        fix_path="/integrations?tab=mail",
    ),
    ServiceSpec(
        key="s3",
        title="Хранилище файлов (S3)",
        purpose="Документы клиентов, база знаний и вложения из Telegram",
        system="ensemble",
        source="crm",
        check="health; раз в 15 мин — занятое место по бакетам",
        tiers=("cheap", "heavy"),
        fix_path=None,
    ),
    ServiceSpec(
        key="docling",
        title="Распознавание документов (docling)",
        purpose="Текст из PDF и файлов Office в документах клиентов",
        system="crm",
        source="crm",
        check="health сервиса",
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="erp_sync",
        title="Синхронизация сотрудников с ERP",
        purpose="Доступ сотрудников к ERP: учётная запись при выдаче, отзыв сессий при снятии",
        system="ensemble",
        source="crm",
        check="итог последних задач провижининга и отзыва сессий (без запросов в ERP)",
        tiers=("cheap",),
        fix_path="/integrations?tab=erp",
    ),
    ServiceSpec(
        key="erp_handoff",
        title="Передача клиентов в ERP",
        purpose="«Передать в бэк-офис»: компания, контакты и заявка клиента появляются в ERP",
        system="ensemble",
        source="crm",
        check="итог последних передач клиентов и зависшие в очереди (без запросов в ERP)",
        tiers=("cheap",),
        fix_path="/clients",
    ),
    ServiceSpec(
        key="erp_events",
        title="События из ERP",
        purpose="События ERP на шине (КП, счета, поставки): лента клиента, статус сделки, бот",
        system="ensemble",
        source="crm",
        check="необработанные, зависшие и недоставленные ERP события шины за неделю (без запросов)",
        tiers=("cheap",),
        fix_path="/integrations?tab=erp",
    ),
    ServiceSpec(
        key="backup",
        title="Хранилище резервных копий",
        purpose="Ежедневная копия базы и файлов; восстановление после аварии",
        system="crm",
        source="crm",
        check="сервис копирования жив, возраст последней копии",
        tiers=("cheap",),
        fix_path="/backups",
    ),
    ServiceSpec(
        key="wal_archive",
        title="Архив журнала базы (WAL)",
        purpose="Непрерывная копия базы: восстановление на любой момент последних 14 суток",
        system="ensemble",
        source="crm",
        check="возраст последнего сегмента и базовой копии в бакете архива (только список)",
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="offsite_backup",
        title="Внешняя копия бэкапов",
        purpose=(
            "Копия архива базы на Яндекс Диске компании (или общем диске Google Workspace) вне "
            "наших серверов: восстановление, если потеряны оба сервера"
        ),
        system="ensemble",
        source="crm",
        check=(
            "отметка сервиса копирования offsite-backup: время, объём и итог последней попытки "
            "и куда копирует (без доступа к архиву и к Диску)"
        ),
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="redis_broker",
        title="Redis: брокер",
        purpose="Очереди и каналы ERP (Celery, Channels) и очереди Langfuse",
        system="ensemble",
        source="crm",
        check="PING, память и запись журнала AOF (INFO)",
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="redis_cache",
        title="Redis: кэш",
        purpose="Сессии Платформы, кэш и троттлинг ERP",
        system="ensemble",
        source="crm",
        check="PING, память и возраст снимка RDB (INFO)",
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="bus_dlq",
        title="Шина: недоставленные события",
        purpose="События шины rt_bus, не доставленные подписчику или не обработанные (кроме ERP)",
        system="ensemble",
        source="crm",
        check="доставки в статусе dead и необработанные принятые события за неделю (без запросов)",
        tiers=("cheap",),
        fix_path=None,
    ),
    ServiceSpec(
        key="eds_rights",
        title="Права сотрудников в EDS",
        purpose="Публикация прав EDS на шину после смены каталога ролей (иначе «нет доступа»)",
        system="ensemble",
        source="crm",
        check="отпечаток каталога против записанного; при расхождении повторяет публикацию",
        tiers=("cheap",),
        fix_path=None,
    ),
)
#: Сервисы ERP (M3-ERP-06): код = `Health.externals[].code` контракта; последнее поле — выключатель
#: (Sentry выключить нельзя — перехватчик ошибок не вызывается «по требованию»). Почты ERP здесь нет
#: (W18A-P1): письма ERP отправляет почтовый сервис CRM — строка «Почта» одна на ансамбль.
_ERP_SERVICES: Final = (
    ("erp.cbu_rates", "Курсы ЦБ (ERP)", "Курсы валют для цен и КП в ERP", True),
    (
        "erp.customs_tariff",
        "Тариф и ТН ВЭД (ERP)",
        "Таможенный тариф и коды ТН ВЭД для карточек",
        True,
    ),
    (
        "erp.cbu_banks",
        "Справочник банков (ERP)",
        "Коды и названия банков из файла ЦБ для реквизитов — раз в месяц, без удаления",
        True,
    ),
    (
        "erp.litellm",
        "Модели ИИ в ERP",
        "Разбор запросов, сопоставление с каталогом, черновики КП",
        True,
    ),
    ("erp.s3", "Файлы ERP (S3)", "PDF КП и договоров, вложения, изображения каталога", True),
    ("erp.sentry", "Sentry (ошибки ERP)", "Сбор ошибок приложения ERP", False),
)
#: Что произойдёт при выключении сервиса ERP — подпись в окне подтверждения.
ERP_SWITCH_EFFECTS: Final = {
    "erp.cbu_rates": "ERP перестанет загружать курсы ЦБ; в КП действуют последние загруженные",
    "erp.customs_tariff": "ERP перестанет синхронизировать ТН ВЭД; коды в карточках остаются",
    "erp.cbu_banks": "ERP перестанет добавлять новые коды банков; справочник остаётся как есть",
    "erp.litellm": (
        "ИИ в ERP остановится: разбор запросов и черновики КП недоступны, остальное — вручную"
    ),
    "erp.s3": (
        "ERP не сможет читать и писать файлы в хранилище: PDF, вложения и изображения "
        "станут недоступны"
    ),
}


def vendor_key(provider: str) -> str:
    return f"{VENDOR_PREFIX}{provider}"


def vendor_of(key: str) -> str | None:
    return key.removeprefix(VENDOR_PREFIX) if key.startswith(VENDOR_PREFIX) else None


def vendor_aliases(providers: Mapping[str, str | None]) -> dict[str, list[str]]:
    """Провайдер → его алиасы в порядке ролей (`ALIAS_TITLES`), чужие алиасы — в конце."""
    order = list(ALIAS_TITLES)
    out: dict[str, list[str]] = {}
    for alias in sorted(providers, key=lambda a: (order.index(a) if a in order else 99, a)):
        provider = providers[alias]
        if provider:
            out.setdefault(provider, []).append(alias)
    return out


def _vendor_spec(provider: str, aliases: list[str]) -> ServiceSpec:
    roles = ", ".join(ALIAS_TITLES.get(a, a) for a in aliases)
    return ServiceSpec(
        key=vendor_key(provider),
        title=f"Модели ИИ: {VENDOR_TITLES.get(provider, provider)}",
        purpose=f"Роли: {roles}",
        system="ensemble",
        source="crm",
        check="журнал вызовов шлюза за 15 мин и 24 ч, бюджет провайдера — без вызова модели",
        tiers=("cheap", "heavy"),
        fix_path="/models",
        switch="vendor",
        vendor=provider,
    )


def _tls_spec(name: str) -> ServiceSpec:
    return ServiceSpec(
        key=f"tls.{name}",
        title=f"Сертификат {name}.",
        purpose=f"HTTPS для адреса {name}. — без него браузер не откроет систему",
        system="ensemble",
        source="crm",
        check="TLS-рукопожатие с проверкой цепочки, дней до окончания",
        tiers=("heavy",),
        fix_path="/settings?section=company" if name == "crm" else None,
    )


def _erp_spec(key: str, title: str, purpose: str, switchable: bool) -> ServiceSpec:
    return ServiceSpec(
        key=key,
        title=title,
        purpose=purpose,
        system="erp",
        source="erp",
        check=(
            "ERP сама передаёт состояние по своим журналам и счётчикам в ответе на проверку "
            "связи, без запросов к самому сервису"
        ),
        tiers=("cheap",),
        fix_path="/integrations?tab=erp",
        switch="erp" if switchable else None,
    )


def registry(providers: Mapping[str, str | None]) -> list[ServiceSpec]:
    """Полный реестр в порядке показа; `providers` — алиас LiteLLM → провайдер."""
    vendors = [_vendor_spec(p, a) for p, a in vendor_aliases(providers).items()]
    return [
        _TELEGRAM,
        _LITELLM,
        *vendors,
        *_AFTER_VENDORS,
        *(_tls_spec(name) for name in TLS_HOSTS),
        *(_erp_spec(*row) for row in _ERP_SERVICES),
    ]


def find(specs: Iterable[ServiceSpec], key: str) -> ServiceSpec | None:
    return next((s for s in specs if s.key == key), None)


def switch_problem(vendor: str, providers: Mapping[str, str | None]) -> str | None:
    """Почему вендора нельзя снять с маршрута; None — можно."""
    if providers.get(FALLBACK_ALIAS) == vendor:
        return (
            "Этот провайдер обслуживает запасную модель — перенаправить вызовы некуда. "
            "Сначала смените провайдера запасной модели в «Модели ИИ»"
        )
    if providers.get(FALLBACK_ALIAS) is None:
        return "Запасная модель не настроена в шлюзе — перенаправить вызовы некуда («Модели ИИ»)"
    if vendor not in {p for p in providers.values() if p}:
        return "Этот провайдер сейчас не обслуживает ни одной роли — выключать нечего"
    return None


def redirects(disabled: Iterable[str], providers: Mapping[str, str | None]) -> dict[str, str]:
    """`model_group_alias` шлюза: алиасы-чаты выключенных вендоров → запасная модель."""
    off = set(disabled)
    return {
        alias: FALLBACK_ALIAS
        for alias, provider in sorted(providers.items())
        if provider in off and alias not in (FALLBACK_ALIAS, EMBED_ALIAS)
    }


def blocked_aliases(disabled: Iterable[str], providers: Mapping[str, str | None]) -> set[str]:
    """Алиасы, которые нельзя перенаправить (эмбеддинги): их deployment блокируются."""
    off = set(disabled)
    return {a for a, p in providers.items() if p in off and a == EMBED_ALIAS}


def switch_effect(vendor: str, providers: Mapping[str, str | None]) -> str:
    """Что произойдёт при выключении вендора — подпись в окне подтверждения."""
    moved = [ALIAS_TITLES.get(a, a) for a in redirects([vendor], providers)]
    blocked = [ALIAS_TITLES.get(a, a) for a in sorted(blocked_aliases([vendor], providers))]
    parts = []
    if moved:
        parts.append(f"на запасную модель перейдут: {', '.join(moved)}")
    if blocked:
        parts.append(f"остановится: {', '.join(blocked)}")
    return "; ".join(parts) or "роли этого провайдера не найдены"


SWITCH_EFFECTS: Final[dict[SwitchKind, str]] = {
    "telegram": (
        "Бот перестанет отвечать клиентам и писать команде: на любое сообщение клиент получит "
        "«Технические работы», карточки в канал и личные уведомления не уходят"
    ),
    "langfuse": "Трейсы диалогов и квалификатора перестанут записываться в Langfuse",
    "mail": (
        "Письма CRM, ERP и EDS будут копиться в очереди и уйдут после включения "
        "(приглашения, ссылки входа в кабинет, КП)"
    ),
    "vendor": "",
    "erp": "",  # по сервису — `ERP_SWITCH_EFFECTS`
}
