import type { LeadRow, LeadViewCounts } from "../../../shared/api/generated/model";

/**
 * Виды списка лидов (ЛИД-2, ЛИД-4): те же, что считает CRM `/leads/view-counts` — число у вида одно и то же везде.
 * «Команда» есть только у держателя зоны: у остальных число `null`, и вида в ряду нет (`visibleLeadViews`).
 */
export const LEAD_VIEWS = [
  "waiting",
  "mine",
  "unassigned",
  "overdue",
  "all",
  "closed",
  "team",
] as const satisfies readonly (keyof LeadViewCounts)[];
export type LeadViewKey = (typeof LEAD_VIEWS)[number];
/** Вид по умолчанию — то, что ждёт ответа сотрудника */
export const DEFAULT_LEAD_VIEW: LeadViewKey = "waiting";

/** Виды в ряду: «Команда» — только тому, у кого она есть (число пришло, не `null`). */
export function visibleLeadViews(counts: LeadViewCounts | undefined): LeadViewKey[] {
  return LEAD_VIEWS.filter((view) => view !== "team" || (counts?.team ?? null) !== null);
}

/** Вид из адреса; неизвестное значение и его отсутствие — «Ждут ответа». */
export function parseLeadView(value: string | null): LeadViewKey {
  return LEAD_VIEWS.find((view) => view === value) ?? DEFAULT_LEAD_VIEW;
}

/**
 * Старый адрес списка лидов → новый. Чистая функция: `undefined` — адрес уже действующий. Старые:
 * - `?scope=…` (два ряда вкладок, ЛИД-2): `scope=waiting` без лида — вид «Ждут ответа», остальные — `view=<scope>`;
 * - `?lead=…&chat=1` (диалог на весь экран, до ЛИД-3): карточка справа на вкладке «Переписка» (`panel=open&tab=dialog`);
 * - `?lead=…&tab=card` (карточка до ЛИД-3): вкладка «О лиде» (`tab=lead`); с формой (`create=1`, `new=1`) — `tab=dialog`.
 * Остальные параметры (`status`, `channel`, `q`, `lead`, `panel`…) сохраняются.
 */
export function legacyLeadsSearch(query: URLSearchParams): string | undefined {
  const scope = query.get("scope");
  const chat = query.get("chat");
  // Старая вкладка `card` (до ЛИД-3): карточка лида — «О лиде»; формы «Создать заявку» и «Новый лид» — первая вкладка окна
  const card =
    query.get("tab") === "card" && (query.get("lead") !== null || query.get("new") === "1");
  const form = query.get("create") === "1" || query.get("new") === "1";
  if (scope === null && chat === null && !card) return undefined;
  const next = new URLSearchParams(query);
  next.delete("scope");
  next.delete("chat");
  const dialog = chat === "1" || (scope === "waiting" && Boolean(next.get("lead")));
  if (!dialog && LEAD_VIEWS.some((view) => view === scope)) next.set("view", scope ?? "");
  if (dialog) {
    next.set("panel", "open");
    next.set("tab", "dialog");
  } else if (card) {
    next.set("tab", form ? "dialog" : "lead");
  }
  const text = next.toString();
  return text ? `?${text}` : "";
}

/** Минут, сколько лид ждёт ответа: с последнего сообщения клиента. `null` — лид не ждёт или времени нет. */
export function waitMinutes(row: LeadRow, view: LeadViewKey, now: number): number | null {
  if (view === "closed" || !row.last_message_at) return null;
  const waits = view === "waiting" || view === "overdue" || row.unread || row.handoff_open;
  if (!waits) return null;
  const at = Date.parse(row.last_message_at);
  return Number.isNaN(at) ? null : Math.max(0, Math.floor((now - at) / 60_000));
}
