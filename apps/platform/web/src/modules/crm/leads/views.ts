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
 * Старый адрес списка лидов → новый (`?scope=…`: два ряда вкладок, «Ждут ответа» отдельным экраном). Чистая функция:
 * `undefined` — адрес уже действующий. `scope=waiting&lead=…` открывал диалог — теперь это `chat=1`; без лида — вид
 * «Ждут ответа». Остальные параметры (`status`, `channel`, `q`, `lead`, `panel`…) сохраняются.
 */
export function legacyLeadsSearch(query: URLSearchParams): string | undefined {
  const scope = query.get("scope");
  if (scope === null) return undefined;
  const next = new URLSearchParams(query);
  next.delete("scope");
  if (scope === "waiting" && next.get("lead")) next.set("chat", "1");
  else if (LEAD_VIEWS.some((view) => view === scope)) next.set("view", scope);
  else if (scope === "all") next.set("view", "all");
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
