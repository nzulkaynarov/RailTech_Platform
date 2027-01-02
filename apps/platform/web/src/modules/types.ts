import type { Gate } from "../app/routeGates.generated";
import type { AccessLevel, ModuleCode } from "../shared/api/generated/model";

/** Правило одного уровня: ключ ресурса матрицы `platform-rbac.yaml` или «любой из». Уровень берётся из `Me.resources`;
 * `level: "full"` — только полный доступ (Настройки · Обмен между системами: чтения уровня `read` у него нет). */
export type PlainRule = ({ resource: string } | { anyOf: readonly string[] }) & {
  level?: AccessLevel;
};

/**
 * Правило доступа к разделу. `gate` — то, что одним уровнем не выразить: «любой из» с разными уровнями или несколько
 * условий сразу; собирается из правил маршрутов BFF (`app/gateRules.ts`), а не пишется руками (GATES-KNOWN-1).
 */
export type AccessRule = PlainRule | { gate: Gate };

export interface PanelTab {
  /** Ключ вкладки в `?tab=` и в `modules:tabs.<key>` */
  key: string;
}

export interface SectionConfig {
  /** Ключ раздела: совпадает с `MenuCounter.section` контракта и с `modules:<module>.sections.<key>` */
  key: string;
  /** Путь пункта подменю (SPEC-v3 §6.3); `?tab=` в пути — фильтр списка, как у Chats */
  path: string;
  /** Путь карточки объекта (`/crm/leads/:id`) */
  detail?: string;
  access: AccessRule;
  /** Нет в подменю (экран открывается кнопкой, например «Создать документ») */
  hidden?: boolean;
  /**
   * Группа подменю (SET-IA): пункты Настроек идут пятью группами с заголовками — «Люди и доступ», «Компания», «Каналы
   * связи», «Процессы», «Система» (`modules:<module>.groups.<group>`). Без поля — пункт без заголовка (как у других модулей).
   */
  group?: string;
  /** Пункт подменю, который подсвечивается, когда открыт этот (скрытый) раздел: «Обмен между системами» — часть «Журнала» */
  parent?: string;
  /**
   * Кому раздел виден в подменю, если это уже, чем доступ к адресу (W15-H4): «База знаний бота» в Клиентах — менеджеру
   * на чтение; администратор входит в неё из Настроек · Telegram-бот, адрес для него остаётся открытым.
   */
  menuAccess?: AccessRule;
  /** Вкладки бокового окна; первая — по действию экрана (SPEC-v3 §6.1). По умолчанию — Карточка · Чат проекта · Документы */
  tabs?: readonly PanelTab[];
  /**
   * Панели по умолчанию (SPEC-v3 §6.1): `panelOpen: false` — окно закрыто и на карточке объекта (в списках оно закрыто
   * всегда, ORCHESTRATOR §3 п. 18). Подменю и режим окна у раздела умолчаний нет (UX-1a): подменю — одно на пользователя,
   * окно — поверх, рядом только булавкой (оба выбора — одни на пользователя).
   */
  defaults?: { panelOpen?: boolean };
  /** Куда ведёт действие пустого состояния; без поля — кнопка неактивна («появится в фазе P2») */
  actionTo?: string;
  /** < 768 px боковое окно раздела — лист на весь экран (B-020), а не узкое окно справа */
  sheetOnMobile?: boolean;
}

/**
 * Модуль рейла. Порядок — в `MODULES` (registry.ts). Имена переводятся (UX-оценка 2026-10-27 §6.1):
 * `modules:<code>.name` — подпись в рейле, нижней панели и хлебных крошках (≤ 10 символов),
 * `modules:<code>.title` — заголовок подменю без номера; код модуля (`crm`, `eds`, `erp`) остаётся только в URL и коде.
 */
export interface ModuleConfig {
  code: ModuleCode;
  sections: readonly SectionConfig[];
}

/**
 * Стандартный набор вкладок карточки записи (ЕД-7, `docs/DECISIONS.md` 2026-11-22): «Сведения» · «Маршрут» · «Обсуждение» ·
 * «История» (+ «Документы» там, где у записи есть своя цепочка). Вкладку, которую экран не наполнил, каркас не показывает,
 * поэтому раздел перечисляет весь набор, а экран занимает только то, что у него есть (`PanelPortal tab=…`).
 */
export const RECORD_TABS = {
  facts: { key: "facts" },
  route: { key: "route" },
  chat: { key: "chat" },
  history: { key: "history" },
  documents: { key: "documents" },
} as const satisfies Record<string, PanelTab>;

export const RECORD_TAB_SET: readonly PanelTab[] = [
  RECORD_TABS.facts,
  RECORD_TABS.route,
  RECORD_TABS.chat,
  RECORD_TABS.history,
  RECORD_TABS.documents,
];

export const DEFAULT_TABS: readonly PanelTab[] = [
  { key: "card" },
  { key: "chat" },
  { key: "documents" },
];
