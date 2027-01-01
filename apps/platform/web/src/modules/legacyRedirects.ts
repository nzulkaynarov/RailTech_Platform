import { legacyLeadsSearch } from "./crm/leads/views";
import { legacySettingsPath, SETTINGS_REDIRECTS_REMOVE_AFTER } from "./admin/redirects";

/**
 * Старые адреса разделов → новые (ЕВ-3б, правило 24 доклада 2026-11-22): закладки, письма, колокольчик и «Что нового» не
 * ломаются, а сами разделы-перенаправления из кода убраны. Одна таблица на все модули: у строки есть дата, после которой её
 * удаляют (тест `legacyRedirects.test.ts` краснеет после даты — строку убирают вместе со ссылками, которые на неё ещё ведут).
 * Чистая функция: адрес → новый адрес или `undefined` (адрес действующий). Адреса Настроек — `admin/redirects.ts`.
 */
export interface LegacyRedirect {
  /** Старый путь списка (без хвоста) */
  path: string;
  /** Что считать «старым»: по умолчанию весь путь, `listOnly` — только сам список (карточка `/<path>/:id` живая) */
  listOnly?: boolean;
  /** С карточкой `/<path>/<id>` тоже: `id` — сегмент пути */
  withId?: boolean;
  /**
   * Старые адреса, которые ловит строка, в виде образцов для карты маршрутов (`packages/contracts/web-routes`): серверы
   * таких ссылок не строят. `:id` — сегмент пути, `?k` — любой параметр `k`, `?k=v` — параметр с этим значением.
   */
  retired: readonly string[];
  /** Новый адрес или `undefined`, если запрос не старый (например, другой фильтр) */
  to: (query: URLSearchParams, id?: string) => string | undefined;
  /** Дата ISO (включительно): после неё строку удаляют */
  removeAfter: string;
}

const REMOVE_AFTER = "2027-04-01";

const enc = encodeURIComponent;

export const LEGACY_REDIRECTS: readonly LegacyRedirect[] = [
  // Главная · Проекты — реестр проектов Документов (ЕВ-3а)
  {
    path: "/dashboard/projects",
    retired: ["/dashboard/projects"],
    to: () => "/eds/projects",
    removeAfter: REMOVE_AFTER,
  },
  // Очередь переписок стала видом «Ждут ответа» списка лидов (ЛИД-2); с номером лида — его карточка на «Переписке» (ЛИД-3)
  {
    path: "/crm/messages",
    withId: true,
    retired: ["/crm/messages", "/crm/messages/:id"],
    to: (query, id) => {
      const lead = id ?? query.get("lead");
      return lead
        ? `/crm/leads?lead=${enc(lead)}&panel=open&tab=dialog`
        : "/crm/leads?view=waiting";
    },
    removeAfter: REMOVE_AFTER,
  },
  // Страница лида `/crm/leads/L-2041` (до ЛИД-3 — отдельная карточка) → карточка справа над списком; старая вкладка
  // `card` — «О лиде», остальное — «Переписка»
  {
    path: "/crm/leads",
    withId: true,
    retired: ["/crm/leads/:id"],
    to: (query, id) => {
      if (!id) return undefined;
      const next = new URLSearchParams(query);
      next.delete("scope");
      next.delete("chat");
      next.set("lead", id);
      next.set("panel", "open");
      const tab = next.get("tab");
      const keep = tab === "lead" || tab === "similar" || (tab === "card" && !next.get("create"));
      next.set("tab", keep ? (tab === "card" ? "lead" : tab) : "dialog");
      return `/crm/leads?${next.toString()}`;
    },
    removeAfter: REMOVE_AFTER,
  },
  // Два ряда вкладок лидов (`?scope=waiting|mine|overdue|all`) → один ряд видов (`?view=`, ЛИД-2); диалог на весь экран
  // (`?chat=1`) и вкладка `card` → вкладки одной карточки (ЛИД-3)
  {
    path: "/crm/leads",
    listOnly: true,
    retired: ["/crm/leads?scope", "/crm/leads?chat", "/crm/leads?lead&tab=card"],
    to: (query) => {
      const search = legacyLeadsSearch(query);
      return search === undefined ? undefined : `/crm/leads${search}`;
    },
    removeAfter: REMOVE_AFTER,
  },
  // Заявки — в «Операциях», подключение бота — в настройках Telegram
  {
    path: "/crm/requests",
    retired: ["/crm/requests"],
    to: () => "/erp/requests",
    removeAfter: REMOVE_AFTER,
  },
  {
    path: "/crm/channels",
    retired: ["/crm/channels"],
    to: () => "/admin/telegram",
    removeAfter: REMOVE_AFTER,
  },
  // Реестр исходящих — «Исходящие»; КП открывается своей карточкой
  {
    path: "/eds/outbox",
    withId: true,
    retired: ["/eds/outbox", "/eds/outbox/:id"],
    to: (query, id) => {
      const search = query.toString();
      return id
        ? `/eds/drafts/${enc(id)}${search ? `?${search}` : ""}`
        : "/eds/documents?box=outgoing";
    },
    removeAfter: REMOVE_AFTER,
  },
  // Старые списки без пункта меню: что ждёт сотрудника — в «Задачах», остальное — в ящиках «Документов»
  {
    path: "/eds/drafts",
    listOnly: true,
    retired: ["/eds/drafts"],
    to: (query) => {
      const quote = query.get("quote");
      return quote ? `/eds/drafts/${enc(quote)}` : "/eds/documents?box=outgoing&kind=quote";
    },
    removeAfter: REMOVE_AFTER,
  },
  {
    path: "/eds/tasks",
    listOnly: true,
    retired: ["/eds/tasks"],
    to: () => "/dashboard/queue",
    removeAfter: REMOVE_AFTER,
  },
  {
    path: "/eds/approvals",
    listOnly: true,
    retired: ["/eds/approvals"],
    to: (query) => {
      const memo = query.get("memo");
      return memo ? `/eds/approvals/${enc(memo)}` : "/eds/documents?box=internal";
    },
    removeAfter: REMOVE_AFTER,
  },
  // «Мои расчёты» стали фильтром списка заявок
  {
    path: "/erp/calc",
    listOnly: true,
    retired: ["/erp/calc"],
    to: () => "/erp/requests?mine=1",
    removeAfter: REMOVE_AFTER,
  },
  // Смена реквизитов переехала в «Контакты · Контрагенты»
  {
    path: "/eds/payments",
    listOnly: true,
    retired: ["/eds/payments?show=bank_changes"],
    to: (query) => (query.get("show") === "bank_changes" ? "/crm/clients?view=waiting" : undefined),
    removeAfter: REMOVE_AFTER,
  },
  // Партнёры и заявки на подключение переехали из каталога в «Контакты · Контрагенты»
  {
    path: "/erp/catalog",
    listOnly: true,
    retired: ["/erp/catalog?part=applications", "/erp/catalog?part=suppliers"],
    to: (query) => {
      const part = query.get("part");
      if (part === "applications") return "/crm/clients?view=waiting";
      if (part !== "suppliers") return undefined;
      const id = query.get("supplier");
      return id
        ? `/crm/clients?partner=${enc(id)}&panel=open&tab=card`
        : "/crm/clients?view=partners";
    },
    removeAfter: REMOVE_AFTER,
  },
  // Чаты: внутренние — сам список, переписка с клиентами — «Лиды · Ждут ответа»
  {
    path: "/chats",
    listOnly: true,
    retired: ["/chats?scope=internal", "/chats?scope=external"],
    to: (query) => {
      const scope = query.get("scope");
      if (scope === "internal") return "/chats";
      if (scope === "external") return "/crm/leads?view=waiting";
      return undefined;
    },
    removeAfter: REMOVE_AFTER,
  },
];

/** Даты всех строк, включая адреса Настроек — для проверки срока. */
export const LEGACY_REMOVE_DATES: readonly string[] = [
  ...LEGACY_REDIRECTS.map((entry) => entry.removeAfter),
  SETTINGS_REDIRECTS_REMOVE_AFTER,
];

function trimmed(pathname: string): string {
  return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
}

/** Битая процентная кодировка не должна ронять оболочку: оставляем идентификатор как есть (как `decoded()` в registry). */
function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export function legacyPath(pathname: string, search = ""): string | undefined {
  const path = trimmed(pathname);
  const query = new URLSearchParams(search);
  for (const entry of LEGACY_REDIRECTS) {
    let id: string | undefined;
    if (path !== entry.path) {
      if (entry.listOnly || !entry.withId || !path.startsWith(`${entry.path}/`)) continue;
      id = safeDecode(path.slice(entry.path.length + 1));
    }
    const target = entry.to(query, id);
    // «/chats?scope=internal» → «/chats»: адрес без фильтра уже действующий, цикла быть не должно
    if (target !== undefined && target !== `${path}${search}`) return target;
  }
  return legacySettingsPath(pathname, search) ?? undefined;
}
