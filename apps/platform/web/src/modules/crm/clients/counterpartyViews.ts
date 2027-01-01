import type { CounterpartyCounts, CounterpartyView } from "../../../shared/api/generated/model";

/**
 * Виды таблицы «Контрагенты» (КОНТР-1): первые пять считает сервер (`listCounterparties`), «Ждут решения» — очередь
 * заявок партнёров и смены реквизитов со своим счётчиком. Число у вида — то же, что `total` его таблицы.
 */
export const COUNTERPARTY_VIEWS = [
  "all",
  "clients",
  "partners",
  "do_not_work",
  "test",
  "waiting",
] as const satisfies readonly (keyof CounterpartyCounts)[];
export type CounterpartyViewKey = (typeof COUNTERPARTY_VIEWS)[number];
export type TableView = Extract<CounterpartyViewKey, CounterpartyView>;

/** Размер страницы таблицы; сервер отдаёт до 100 */
export const PAGE_SIZE = 50;

/** Вид, который пополняет новая заявка: только в нём пустой список предлагает «Новую заявку». */
export function fillsByRequest(view: TableView): boolean {
  return view === "all" || view === "clients";
}

/** Какие виды показывать: те, чей счётчик пришёл числом (нет раздела — `null`). */
export function shownViews(counts: CounterpartyCounts | undefined): CounterpartyViewKey[] {
  if (!counts) return [];
  return COUNTERPARTY_VIEWS.filter((key) => counts[key] !== null);
}

/** Вид из адреса: неизвестный или не положенный — первый из показываемых, до счётчиков — «Все». */
export function parseCounterpartyView(
  value: string | null,
  shown: readonly CounterpartyViewKey[],
): CounterpartyViewKey {
  const asked = COUNTERPARTY_VIEWS.find((key) => key === value);
  if (asked !== undefined && (shown.length === 0 || shown.includes(asked))) return asked;
  return shown[0] ?? "all";
}

/** Старые адреса раздела образцами для карты маршрутов (`legacyRedirects.ts`, поле `retired`). */
export const RETIRED_COUNTERPARTY_ADDRESSES: readonly string[] = ["/crm/clients?kind"];

/**
 * Старый адрес `?kind=…` (до КОНТР-1) → новый `?view=…`: две очереди стали одним видом «Ждут решения». Чистая функция:
 * `undefined` — адрес уже действующий; остальные параметры сохраняются.
 */
export function legacyKindSearch(query: URLSearchParams): string | undefined {
  const kind = query.get("kind");
  if (kind === null) return undefined;
  const next = new URLSearchParams(query);
  next.delete("kind");
  const view = kind === "applications" || kind === "bank_changes" ? "waiting" : kind;
  if (COUNTERPARTY_VIEWS.some((key) => key === view) && view !== "all") next.set("view", view);
  const text = next.toString();
  return text ? `?${text}` : "";
}
