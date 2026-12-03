import type { TFunction } from "i18next";

import type { ImportView } from "../../../shared/api/generated/model";

export const VIEWS: readonly ImportView[] = ["all", "waiting", "mine", "partners", "unread"];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function viewOf(value: string | null): ImportView {
  return VIEWS.find((view) => view === value) ?? "all";
}

/** Импорт в окне проверки: идентификатор из `?review=` */
export function reviewIdOf(value: string | null): string | null {
  return value !== null && UUID.test(value) ? value : null;
}

/** Открытый в панели импорт: идентификатор из `?import=`; `new` — окно «Импорт», не идентификатор. */
export function importIdOf(value: string | null): string | null {
  return value !== null && UUID.test(value) ? value : null;
}

/**
 * Тип словами: название из словаря экрана; кода, которого в словаре нет, — он сам словами (`supplier_price` →
 * «Supplier price»): названия на трёх языках придут от справочника типов ERP (ADR-0034 §1), домысливать их не нужно.
 */
export function typeLabel(t: TFunction, code: string | null): string {
  if (!code) return "—";
  const words = code.replace(/_/g, " ");
  return t(`types.${code}`, { defaultValue: words.charAt(0).toUpperCase() + words.slice(1) });
}
