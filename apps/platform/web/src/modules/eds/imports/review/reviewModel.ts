import type { ImportReview, ImportReviewRow } from "../../../../shared/api/generated/model";

/**
 * Модель окна проверки (ИМП-2Б, ADR-0034 §3): какие столбцы у какого типа и какие ключи значения строки они правят.
 * Ключи значений — те же, что у ERP: у прайса заголовки шаблона загрузки, у заявки `name`, `quantity`, `unit`, `mpn`.
 * Новый тип — строка в `COLUMNS`, а не новый экран: шапка и отметки не зависят от типа.
 */
export const PRICE_LIST = "price_list";
export const REQUEST = "request";
export const DICTIONARY = "dictionary";

export type ColumnKey = "name" | "maker" | "quantity" | "unit" | "price";

export interface ReviewColumn {
  key: ColumnKey;
  /** Ключи значения строки, которые правит столбец, по порядку (первый — главный) */
  fields: readonly string[];
  /** Правится ли столбец числом, а не текстом */
  numeric?: boolean;
}

const PRICE_KEYS = {
  name: "Наименование",
  brand: "Бренд",
  mpn: "Артикул производителя",
  price: "Цена",
  currency: "Валюта",
  quantity: "Количество",
} as const;

export const COLUMNS: Record<string, readonly ReviewColumn[]> = {
  [PRICE_LIST]: [
    { key: "name", fields: [PRICE_KEYS.name] },
    { key: "maker", fields: [PRICE_KEYS.brand, PRICE_KEYS.mpn] },
    { key: "quantity", fields: [PRICE_KEYS.quantity], numeric: true },
    { key: "price", fields: [PRICE_KEYS.price], numeric: true },
  ],
  [REQUEST]: [
    { key: "name", fields: ["name"] },
    { key: "quantity", fields: ["quantity"], numeric: true },
    { key: "unit", fields: ["unit"] },
  ],
};

/** Первое значение строки для ключа как текст ("" — пусто) */
export function cellText(row: ImportReviewRow, field: string): string {
  const value = row.values[field];
  return value === undefined ? "" : String(value);
}

/** Ключ значения, в котором ошибка проверки (подсветка ячейки), по коду проверки кодом */
export function problemField(type: string | null, problem: string): string | null {
  if (type === PRICE_LIST) {
    if (problem === "name_missing") return PRICE_KEYS.name;
    if (problem === "price_invalid" || problem === "sum_mismatch") return PRICE_KEYS.price;
    if (problem === "quantity_invalid") return PRICE_KEYS.quantity;
  }
  if (type === REQUEST) {
    if (problem === "name_missing") return "name";
    if (problem === "quantity_invalid") return "quantity";
    if (problem === "unit_unknown") return "unit";
  }
  return null;
}

/** Результат, к которому ведёт главная кнопка: слова названы по результату (ADR-0034 §3) */
export function applyKind(type: string | null): "price_list" | "request" | null {
  return type === PRICE_LIST || type === REQUEST ? type : null;
}

/** Строка, которую код сохранит: не предложение модели, либо предложение принято */
export function isAccepted(row: ImportReviewRow): boolean {
  return row.origin !== "proposed" || row.accepted;
}

/** Строки с ключом первой правки новой строки: пустая строка добавляется с пустым названием */
export function newRowValues(type: string | null): Record<string, string> {
  const first = COLUMNS[type ?? ""]?.[0]?.fields[0];
  return first ? { [first]: "" } : {};
}

/** Закрыт ли импорт для правки: только «Ждёт проверки» правится */
export function isReadOnly(review: ImportReview): boolean {
  return !review.editable;
}

/** Как часто и сколько раз спрашивать реестр EDS, пока события применения в нём ещё нет */
export const LINKS_POLL_MS = 2000;
export const LINKS_POLL_LIMIT = 15;

/** Пауза до следующего опроса реестра; `false` — хватит: ссылки пришли или общий лимит попыток (удачных и сбойных) исчерпан */
export function nextLinksPoll(linkCount: number, attempts: number): number | false {
  return linkCount > 0 || attempts >= LINKS_POLL_LIMIT ? false : LINKS_POLL_MS;
}
