import { contractTemplateQueueItems } from "./contractTemplates";
import { myProjectsCount } from "./edsProjects";
import { HttpResponse, http } from "msw";

import { refusedNotes } from "./mailDelivery";
import type { Notification, QueueItem, Sources } from "../shared/api/generated/model";
import {
  activityToday,
  cardsForView,
  menuCountersFor,
  notificationSeed,
  queueForView,
  searchIndex,
} from "./fixtures/feeds";
import { reworkQueueItems } from "./edsRework";
import { isMockNotificationClosed, resetClosedMockNotifications } from "./bellClosed";
import { signingQueueItems } from "./edsSigning";
import { awaitingResolutionCount, registeredQueueItems, resolverOf } from "./edsLetters";
import { letterNotificationsOf, letterTaskQueueItems, markLetterNoteRead } from "./edsInstructions";
import { computeAccess, type MockRole } from "./fixtures/roles";
import { readSession, sessionRoles } from "./mockSession";
import { inboundMailCards, inboundMailCounters, inboundMailQueueItems } from "./inboundMail";
import { crmNotificationsOf, markCrmNoteRead, ticketQueueItems } from "./ticketsHandlers";
import { overdueOrdersCount, stockQueueItems, supplyTaskQueueItems } from "./erpStock";
import { erpWorkCards, erpWorkCounters, erpWorkQueueItems } from "./erpWork";
import { edsDecisionQueueItems, quoteCounter, quotesToApprove } from "./edsQueue";
import { coveredQueueItems } from "./profileStore";
import { handOverNotificationsOf, handOverQueueItems } from "./crmMessages";
import { readErpCatalog } from "./fixtures/erpCatalog";
import { unownedCards } from "./unowned";
import { zoneCards } from "./zones";
import { markReminded, remindedAt, waitingForView, withQueueMeta } from "./queueMeta";

/**
 * Имитация сбоя ERP для скриншотов и e2e: `localStorage["rt-pf-mock-erp-down"] = "1"` (страница с MSW читает его при
 * каждом запросе). Агрегаты отдают только данные CRM и `sources.erp = "unavailable"`, как будет делать BFF.
 */
export const MOCK_ERP_DOWN_KEY = "rt-pf-mock-erp-down";

function erpDown(): boolean {
  try {
    return window.localStorage.getItem(MOCK_ERP_DOWN_KEY) === "1";
  } catch {
    return false;
  }
}

/** То же для CRM: `localStorage["rt-pf-mock-crm-down"] = "1"` — очередь без лидов, `sources.crm = "unavailable"` (W15-H2). */
export const MOCK_CRM_DOWN_KEY = "rt-pf-mock-crm-down";

function crmDown(): boolean {
  try {
    return window.localStorage.getItem(MOCK_CRM_DOWN_KEY) === "1";
  } catch {
    return false;
  }
}

/** То же для EDS (D1-6): `localStorage["rt-pf-mock-eds-down"] = "1"` — без писем и служебок, `sources.eds = "unavailable"`. */
export const MOCK_EDS_DOWN_KEY = "rt-pf-mock-eds-down";

function edsDown(): boolean {
  try {
    return window.localStorage.getItem(MOCK_EDS_DOWN_KEY) === "1";
  } catch {
    return false;
  }
}

/** Работа, которую даёт только EDS (письма, КП на одобрение — D26G-4, служебки). */
const EDS_KINDS: readonly QueueItem["kind"][] = [
  "resolve_letter",
  "approve_quote",
  "approve_memo",
  "pay_memo",
  "instruction",
  "instruction_extension",
  "acquaint",
  "register_reply",
  "sign_document",
];

const sources = (): Sources => ({
  crm: crmDown() ? "unavailable" : "ok",
  erp: erpDown() ? "unavailable" : "ok",
  ...(edsDown() ? { eds: "unavailable" as const } : {}),
});

function expired() {
  return HttpResponse.json(
    { code: "SESSION_EXPIRED", message: "Сессия истекла", source: "bff" },
    { status: 401 },
  );
}

/** Роли «вида»: явный `role` (id) — фильтр, иначе все роли сотрудника. */
function viewRoles(explicit: string | null): { all: MockRole[]; view: MockRole[] } | undefined {
  const session = readSession();
  const roles = session ? sessionRoles(session) : undefined;
  if (!session || !roles) return undefined;
  const chosen = roles.all.find((r) => r.id === explicit);
  return { all: roles.all, view: chosen ? [chosen] : roles.all };
}

/** Раздел «Моя очередь» — как `require("dashboard.queue")` BFF: без него очередь, счётчики и уведомления — 403. */
function noQueue(roles: { all: MockRole[] }) {
  if (computeAccess(roles.all).resources["dashboard.queue"]) return null;
  return HttpResponse.json(
    {
      code: "FORBIDDEN",
      message: "Раздел или действие не положены вашей роли.",
      source: "bff",
      details: { resource: "dashboard.queue", need: "read" },
    },
    { status: 403 },
  );
}

/** Уведомления — как `require_any_section` BFF: личные строки читает каждый, у кого есть хоть один раздел. */
function noSection(roles: { all: MockRole[] }) {
  if (Object.keys(computeAccess(roles.all).resources).length > 0) return null;
  return HttpResponse.json(
    {
      code: "FORBIDDEN",
      message: "Раздел или действие не положены вашей роли.",
      source: "bff",
      details: { reason: "no_sections" },
    },
    { status: 403 },
  );
}

const DUE_RANK = { overdue: 0, today: 1, tomorrow: 2, memo: 3, later: 4 } as const;

/** Прочитанные уведомления живут в памяти страницы: «Отметить все прочитанными» переживает опрос, но не перезагрузку. */
const readIds = new Set<string>();
let readAllAt = 0;

/** Уведомления, «пришедшие» в сессии через `window.__rtMockPushNotification` (e2e УВЕД-1): живут до перезагрузки страницы. */
const pushedNotes: Notification[] = [];

export function pushMockNotification(
  note: Omit<Notification, "id" | "created_at" | "read"> & { id?: string },
): Notification {
  const next: Notification = {
    ...note,
    id: note.id ?? `erp:${String(9000 + pushedNotes.length)}`,
    created_at: new Date().toISOString(),
    read: false,
  };
  pushedNotes.push(next);
  return next;
}

/** Момент загрузки страницы: время демо-уведомлений не «ползёт» вперёд с каждым опросом (иначе они выглядели бы новыми). */
const MOCK_NOW = Date.now();

function notificationsFor(roles: readonly MockRole[]): Notification[] {
  const now = MOCK_NOW;
  const seen = new Set<string>();
  return roles
    .flatMap((role) => notificationSeed(role.demo))
    .filter((n) => (seen.has(n.id) ? false : (seen.add(n.id), true)))
    .map(({ ago, ...n }) => ({
      ...n,
      created_at: new Date(now - ago).toISOString(),
      read: n.read || readIds.has(n.id) || readAllAt > 0 || isMockNotificationClosed(n),
    }))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/**
 * Строки «Моих задач» из всех источников с учётом недоступных (как `build_queue` BFF): одна функция для очереди и бейджа
 * «Мои задачи» — число в меню совпадает с числом строк (U1, D2-8).
 */
function ownQueue(view: readonly MockRole[]): QueueItem[] {
  // D17G-1: строки лидов из моков «Ждут ответа» (разобрать, переданный лид) вытесняют демо-строки тех же лидов
  const handOver = handOverQueueItems(view, sessionUserId());
  const handNumbers = new Set(handOver.map((i) => i.object.number));
  return [
    ...queueForView(view).filter(
      (i) => !(i.kind.endsWith("_lead") && handNumbers.has(i.object.number)),
    ),
    ...ticketQueueItems(view), // обращения живут в CRM, как и лиды
    ...inboundMailQueueItems(view), // W18A-P2: письма общего ящика ждут разбора (CRM)
    ...stockQueueItems(view), // просроченные заказы партнёрам (ERP, D2-2)
    ...supplyTaskQueueItems(view), // план 0.7: черновики заказов партнёрам (ERP `/stock/tasks/`)
    ...registeredQueueItems(view), // P8: входящие, зарегистрированные делопроизводителем
    ...letterTaskQueueItems(view), // P8b: поручения, переносы, ознакомления
    ...signingQueueItems(view), // СЦ-9: подпись договора, счёта, акта на мне
    ...erpWorkQueueItems(view), // D2-8: расчёт, счета и платёжки, договор и акт (ERP)
    ...edsDecisionQueueItems(view), // D26G-4, D26G-9: КП на моём шаге и служебка к оплате (EDS)
    ...contractTemplateQueueItems(view), // TEMPLATE-DOOR-1: шаблон ждёт утверждения (ERP)
    ...handOver, // D17G-1: разобрать лида, переданный лид
  ].filter((i) =>
    i.kind.endsWith("_lead") ||
    i.kind === "ticket" ||
    i.kind === "inbound_mail" ||
    i.kind === "inbound_mail_mine"
      ? !crmDown()
      : EDS_KINDS.includes(i.kind)
        ? !edsDown()
        : !erpDown(),
  );
}

/**
 * Моки Dashboard, уведомлений и поиска (PLT-14): данные зависят от роли сессии, чтобы сценарии и скриншоты не плавали.
 * Ответы совпадают по форме с BFF (`platform-bff.yaml`); недоступный источник тесты имитируют через `server.use`.
 */
function sessionUserId(): string | undefined {
  const session = readSession();
  return session ? sessionRoles(session)?.user.id : undefined;
}

export const feedHandlers = [
  http.get("*/queue/cards", ({ request }) => {
    const roles = viewRoles(new URL(request.url).searchParams.get("role"));
    if (!roles) return expired();
    const denied = noQueue(roles);
    if (denied) return denied;
    // Карточки счетов (D2-8) — перед «Проектами в работе», как в BFF; всего не больше четырёх
    // «КП на одобрение» — число строк «Одобрить КП» очереди (D26G-4)
    const quotes = quotesToApprove(roles.view) ?? 0;
    const base = [
      // ЕВ-З: сигнал «зона без ответственного» — держателям `company.settings`, пока такая зона есть; первой в наборе.
      ...unownedCards(roles.view),
      ...zoneCards(roles.view),
      ...cardsForView(roles.view).map((c) =>
        c.key === "quotes_to_approve" ? { ...c, count: quotes } : c,
      ),
      ...(crmDown() ? [] : inboundMailCards(roles.view)), // W18A-P2
    ];
    const at = base.findIndex((c) => c.key === "projects_in_work");
    const merged =
      at < 0
        ? [...base, ...erpWorkCards(roles.view)]
        : [...base.slice(0, at), ...erpWorkCards(roles.view), ...base.slice(at)];
    const cards = merged
      .slice(0, 4)
      .filter((c) => !erpDown() || c.path.startsWith("/crm"))
      .filter(
        (c) =>
          !edsDown() ||
          ![
            "/eds/inbox",
            "/eds/documents?box=internal",
            "/eds/documents?box=outgoing&kind=quote",
          ].includes(c.path),
      );
    return HttpResponse.json({ cards, sources: sources() });
  }),

  http.get("*/queue", ({ request }) => {
    const roles = viewRoles(new URL(request.url).searchParams.get("role"));
    if (!roles) return expired();
    const denied = noQueue(roles);
    if (denied) return denied;
    const own = ownQueue(roles.view);
    // Замещение (W15-H6): заместитель видит строки замещаемого с пометкой «за {имя}».
    const session = readSession();
    const userId = session ? sessionRoles(session)?.user.id : undefined;
    const answerRole = own.find((i) => i.kind === "answer_lead")?.role_id;
    const covered = userId && answerRole ? coveredQueueItems(userId, answerRole) : [];
    // «Доработать» (D1-6b): документы автора, возвращённые на доработку; источник — EDS, ни CRM, ни ERP на него не влияют
    const items = [...own, ...(edsDown() ? [] : reworkQueueItems(roles.view))].sort(
      (a, b) => DUE_RANK[a.due_label] - DUE_RANK[b.due_label],
    );
    return HttpResponse.json({
      items: [...items, ...covered].map(withQueueMeta),
      sources: sources(),
    });
  }),

  // ГЛ-1: «Вы ждёте других» и «Напомнить» (не чаще раза в час на объект)
  http.get("*/queue/waiting", () => {
    const roles = viewRoles(null);
    if (!roles) return expired();
    const denied = noQueue(roles);
    if (denied) return denied;
    return HttpResponse.json({
      items: edsDown() ? [] : waitingForView(roles.view),
      sources: sources(),
    });
  }),

  http.post("*/queue/waiting/:kind/:id/remind", ({ params }) => {
    const id = String(params.id);
    const last = remindedAt(id);
    if (last !== undefined && Date.now() - last < 3_600_000) {
      return HttpResponse.json(
        {
          code: "TOO_MANY_REQUESTS",
          message: "Уже напоминали.",
          source: "eds",
          details: { reason: "remind_rate_limited" },
        },
        { status: 429 },
      );
    }
    markReminded(id);
    return HttpResponse.json({ reminded_at: new Date().toISOString() });
  }),

  http.get("*/menu-counters", () => {
    const roles = viewRoles(null);
    if (!roles) return expired();
    const denied = noQueue(roles);
    if (denied) return denied;
    // Бейдж «Задачи» равен числу строк списка, включая «за {имя}» (замещение), как у BFF
    const userId = sessionUserId();
    const answerRole = ownQueue(roles.view).find((i) => i.kind === "answer_lead")?.role_id;
    const coveredCount = userId && answerRole ? coveredQueueItems(userId, answerRole).length : 0;
    const tickets = ticketQueueItems(roles.view).length;
    const stockOverdue = stockQueueItems(roles.view).length > 0 ? overdueOrdersCount() : 0;
    const holds = (key: string) => roles.view.some((r) => r.access[key] === "full");
    return HttpResponse.json({
      // ERP не отвечает: бейджи разделов ERP (EDS, ERP, «Все проекты») не показываются, остаются очередь и CRM
      items: [
        ...menuCountersFor(
          ownQueue(roles.view).length +
            (edsDown() ? 0 : reworkQueueItems(roles.view).length) +
            coveredCount,
          {
            triageOnly: holds("crm.leads.triage") && !holds("crm.leads"),
            projects: myProjectsCount(),
            letters: resolverOf(roles.view) ? awaitingResolutionCount() : 0,
          },
        )
          .filter((c) => !erpDown() || c.module === "crm" || c.section === "queue")
          .filter(
            (c) =>
              !edsDown() || !(c.module === "eds" && ["inbox", "approvals"].includes(c.section)),
          ),
        // «КП на одобрение» (D26G-4): из тех же строк, что очередь
        ...(edsDown() ? [] : quoteCounter(roles.view)),
        // «Мои расчёты» и «Счета и оплаты» (D2-8): из тех же строк, что очередь
        ...(erpDown() ? [] : erpWorkCounters(roles.view)),
        // «Расчёт · Склад»: просроченные заказы партнёрам (D2-2)
        ...(stockOverdue > 0 && !erpDown()
          ? [
              {
                module: "erp" as const,
                section: "purchases",
                count: stockOverdue,
                attention: true,
                view: "/erp/stock?view=orders&overdue=1",
              },
            ]
          : []),
        // «Документы · Входящая почта»: письма общего ящика ждут разбора (W18A-P2)
        ...(crmDown() ? [] : inboundMailCounters(roles.view)),
        // «Настройки · Обращения сотрудников»: число новых обращений (W15-H7)
        ...(tickets > 0
          ? [
              {
                module: "admin" as const,
                section: "tickets",
                count: tickets,
                attention: true,
              },
            ]
          : []),
      ],
      sources: sources(),
    });
  }),

  http.get("*/activity/today", () => {
    const roles = viewRoles(null);
    if (!roles) return expired();
    // Журнал ERP открыт администратору платформы: BFF отдаёт ему ту же ленту, без служебных записей входа (`sso.*`),
    // с человекочитаемыми строками (QA-P1-D-1).
    const items = erpDown() ? [] : activityToday();
    return HttpResponse.json({ items, sources: sources() });
  }),

  http.get("*/notifications", ({ request }) => {
    const roles = viewRoles(null);
    if (!roles) return expired();
    const denied = noSection(roles);
    if (denied) return denied;
    const params = new URL(request.url).searchParams;
    const tab = params.get("tab") ?? "all";
    const mine = erpDown() ? [] : notificationsFor(roles.view);
    // Лента CRM (W15-H7): ответы на обращения, привязка Telegram; не зависит от недоступности ERP.
    const session = readSession();
    const userId = session ? sessionRoles(session)?.user.id : undefined;
    const crm = userId
      ? [
          ...crmNotificationsOf(userId),
          ...letterNotificationsOf(userId),
          ...handOverNotificationsOf(userId),
          ...refusedNotes(),
        ]
      : [];
    const pushed = pushedNotes.map((n) => ({
      ...n,
      read: n.read || readIds.has(n.id) || readAllAt > 0 || isMockNotificationClosed(n),
    }));
    const all = [...mine, ...crm, ...pushed]
      .map((n) => ({ ...n, needs_action: n.needs_action ?? n.tab === "decisions" }))
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    const items = all.filter((n) => tab === "all" || n.tab === tab);
    return HttpResponse.json({
      items,
      next_cursor: null,
      unread_count: all.filter((n) => !n.read).length,
      sources: sources(),
    });
  }),

  http.post("*/notifications/read-all", () => {
    readAllAt = Date.now();
    const session = readSession();
    const user = session ? sessionRoles(session)?.user : undefined;
    if (user) {
      markCrmNoteRead(user.id, "all");
      markLetterNoteRead(user.id, "all");
    }
    return new HttpResponse(null, { status: 204 });
  }),

  http.post("*/notifications/:id/read", ({ params }) => {
    const id = String(params["id"]);
    if (id.startsWith("crm:")) {
      const session = readSession();
      const user = session ? sessionRoles(session)?.user : undefined;
      if (!user || !(markCrmNoteRead(user.id, id) || markLetterNoteRead(user.id, id))) {
        return HttpResponse.json(
          { code: "NOT_FOUND", message: "Не найдено.", source: "bff" },
          { status: 404 },
        );
      }
      return new HttpResponse(null, { status: 204 });
    }
    readIds.add(id);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get("*/search", ({ request }) => {
    const roles = viewRoles(null);
    if (!roles) return expired();
    const q = new URL(request.url).searchParams.get("q") ?? "";
    if (q.trim().length < 2) {
      return HttpResponse.json(
        { code: "VALIDATION_FAILED", message: "Слишком короткий запрос", source: "bff" },
        { status: 422 },
      );
    }
    const resources = new Set(Object.keys(computeAccess(roles.view).resources));
    const products = resources.has("erp.stock") ? productHits(q) : [];
    const groups = [
      ...searchIndex(q, resources, edsDown()),
      ...(products.length > 0 ? [{ module: "erp" as const, items: products }] : []),
    ].filter((g) => !erpDown() || g.module === "crm");
    return HttpResponse.json({ groups, sources: sources() });
  }),
];

/** Латиница → кириллица для мока FR-26 (в ERP — `catalog.fuzzy`, с опечатками через `pg_trgm`). */
const LATIN: [string, string][] = [
  ["sh", "ш"],
  ["ch", "ч"],
  ["zh", "ж"],
  ["ya", "я"],
  ["yu", "ю"],
  ["a", "а"],
  ["b", "б"],
  ["v", "в"],
  ["g", "г"],
  ["d", "д"],
  ["e", "е"],
  ["z", "з"],
  ["i", "и"],
  ["y", "ы"],
  ["k", "к"],
  ["l", "л"],
  ["m", "м"],
  ["n", "н"],
  ["o", "о"],
  ["p", "п"],
  ["r", "р"],
  ["s", "с"],
  ["t", "т"],
  ["u", "у"],
  ["f", "ф"],
  ["h", "х"],
  ["x", "х"],
  ["c", "ц"],
];

function cyrillic(text: string): string {
  let out = text;
  for (const [from, to] of LATIN) out = out.replaceAll(from, to);
  return out;
}

/** Товары каталога по названию или артикулу: слово совпадает началом (4 буквы) — грубая замена `pg_trgm` в моке. */
function productHits(query: string) {
  const words = cyrillic(query.trim().toLowerCase())
    .split(/\s+/)
    .filter((w) => w.length >= 4)
    .map((w) => w.slice(0, 4));
  if (words.length === 0) return [];
  return readErpCatalog()
    .items.filter((item) => {
      if (item.status === "ARCHIVED") return false; // архивная карточка в поиске не показывается
      const hay = `${item.name} ${item.sku}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    })
    .slice(0, 10)
    .map((item) => ({
      object: {
        kind: "product" as const,
        number: item.sku || item.id,
        title: item.name,
        path: `/erp/catalog?item=${item.id}`,
      },
      title: item.name,
      ...(item.sku ? { subtitle: item.sku } : {}),
    }));
}

/** Сбросить состояние «прочитано» между тестами. */
export function resetFeedMocks(): void {
  readIds.clear();
  resetClosedMockNotifications();
  readAllAt = 0;
  pushedNotes.length = 0;
}
